import docx
import odfdo
import pytest
from lxml import etree

from app.rag import parsing
from app.rag.parsing import ParseError, parse


@pytest.mark.parametrize("plek", ["body", "alinea", "tekstdeel", "cel"])
@pytest.mark.parametrize(
    "knoop",
    [etree.Comment("door een generator"), etree.ProcessingInstruction("generator", "x")],
    ids=["commentaar", "instructie"],
)
def test_docx_met_verborgen_xml_knoop(tmp_path, plek, knoop):
    """docling 2.144 liep hierop vast, of sloeg zonder melding de tekst in een cel over."""
    d = docx.Document()
    alinea = d.add_paragraph("Eerste alinea")
    cel = d.add_table(1, 1).cell(0, 0)
    cel.text = "Tekst in een cel"
    d.add_paragraph("Laatste alinea")
    ouder = {
        "body": d.element.body,
        "alinea": alinea._p,
        "tekstdeel": alinea.runs[0]._r,
        "cel": cel._tc,
    }[plek]
    ouder.insert(1 if plek in ("body", "cel") else 0, knoop)
    pad = tmp_path / "annotatie.docx"
    d.save(pad)

    tekst = parse(pad, pad.name).export_to_markdown()

    for verwacht in ("Eerste alinea", "Tekst in een cel", "Laatste alinea"):
        assert verwacht in tekst


def test_odt_wordt_gelezen(tmp_path):
    d = odfdo.Document("text")
    d.body.clear()
    d.body.append(odfdo.Header(1, "Reiskosten"))
    d.body.append(odfdo.Paragraph("Vergoeding per kilometer"))
    tabel = odfdo.Table("Tarieven", width=1, height=1)
    tabel.set_value((0, 0), "Tekst in een cel")
    d.body.append(tabel)
    pad = tmp_path / "regeling.odt"
    d.save(pad)

    tekst = parse(pad, pad.name).export_to_markdown()

    for verwacht in ("# Reiskosten", "Vergoeding per kilometer", "Tekst in een cel"):
        assert verwacht in tekst


def test_foutmelding_noemt_de_onderliggende_oorzaak(tmp_path, monkeypatch):
    class KapotteConverter:
        def convert(self, *args, **kwargs):
            try:
                raise ValueError("Invalid input tag")
            except ValueError as e:
                raise RuntimeError("Pipeline SimplePipeline failed") from e

    monkeypatch.setattr(parsing, "_converter", KapotteConverter)

    with pytest.raises(ParseError) as fout:
        parse(tmp_path / "kapot.docx", "kapot.docx")

    assert "ValueError: Invalid input tag" in str(fout.value)
    assert "sla het opnieuw op" in str(fout.value)
    assert "SimplePipeline" not in str(fout.value)
