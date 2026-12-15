import hashlib
import uuid

from app.db import SessionLocal
from app.models import Chunk, Document, Inzicht, Kennisbank
from app.rag.generation import Context, vraag_met_context
from app.rag.retrieval import (
    BELANG_BONUS,
    Bron,
    beste_per_document,
    kies_documenten,
    per_document_bij_elkaar,
    rangschik_inzichten,
    rrf,
    zoek_inzichten,
)


def test_rrf_beloont_treffers_in_beide_lijsten():
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    scores = rrf([[a, b], [c, b]])
    assert max(scores, key=scores.get) == b
    assert scores[a] == scores[c]


def test_beste_per_document_geeft_elk_document_een_plek_in_de_volgorde_van_de_documenten():
    a, b = uuid.uuid4(), uuid.uuid4()
    a1, a2, a3, b1 = (uuid.uuid4() for _ in range(4))
    document_van = {a1: a, a2: a, a3: a, b1: b}
    # Document a heeft de beste inzichten, maar vult niet alles.
    assert beste_per_document([a1, a2, a3, b1], document_van, [a, b], 2) == [a1, a2, b1]
    # De volgorde van de documenten telt, niet die van de inzichten.
    assert beste_per_document([a1, a2, b1], document_van, [b, a], 1) == [b1, a1]


def test_per_document_bij_elkaar_houdt_de_volgorde_binnen_een_document():
    items = [("a", 1), ("b", 1), ("a", 2), ("c", 1), ("b", 2)]
    doc = {k: uuid.uuid4() for k in "abc"}
    assert per_document_bij_elkaar(items, lambda i: doc[i[0]]) == [
        ("a", 1),
        ("a", 2),
        ("b", 1),
        ("b", 2),
        ("c", 1),
    ]


def test_rangschikken_gaat_op_gelijkenis_met_een_kleine_voorsprong_voor_belang():
    dichtbij, iets_verder, ver = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    # Een belangrijk inzicht dat niet bij de vraag past, komt niet naar voren.
    assert rangschik_inzichten([(ver, 0.9, 3), (dichtbij, 0.3, 1)]) == [dichtbij, ver]
    # Passen ze ongeveer even goed, dan beslist het belang.
    bijna_even_ver = 0.3 + BELANG_BONUS / 2
    gerangschikt = rangschik_inzichten([(dichtbij, 0.3, 1), (iets_verder, bijna_even_ver, 2)])
    assert gerangschikt == [iets_verder, dichtbij]


async def _kennisbank_met_inzichten(embedder, documenten: dict[str, list[tuple[str, int]]]):
    """documenten: bestandsnaam -> [(tekst van een inzicht, belang)]. Elk inzicht krijgt een
    eigen fragment met dezelfde tekst."""
    async with SessionLocal() as s:
        kb = Kennisbank(owner_sub="test", naam="Veel documenten")
        s.add(kb)
        await s.flush()
        for naam, inzichten in documenten.items():
            doc = Document(
                kennisbank_id=kb.id,
                bestandsnaam=naam,
                sha256=hashlib.sha256(naam.encode()).hexdigest(),
                grootte=1,
                pad=naam,
            )
            s.add(doc)
            await s.flush()
            vectoren = await embedder.embed([t for t, _ in inzichten])
            for n, ((tekst, belang), vector) in enumerate(zip(inzichten, vectoren, strict=True)):
                chunk = Chunk(
                    document_id=doc.id,
                    kennisbank_id=kb.id,
                    volgnummer=n,
                    tekst=tekst,
                    embedding=vector,
                )
                s.add(chunk)
                await s.flush()
                s.add(
                    Inzicht(
                        document_id=doc.id,
                        kennisbank_id=kb.id,
                        volgnummer=n,
                        thema="Thema",
                        soort="overig",
                        belang=belang,
                        tekst=tekst,
                        chunk_ids=[chunk.id],
                        embedding=vector,
                    )
                )
        await s.commit()
        return kb.id


async def test_inzichten_hangen_af_van_de_vraag_niet_steeds_hetzelfde_lijstje(fake_ollama):
    # Veel documenten met een belangrijk inzicht over iets anders. Toen belang even zwaar telde
    # als gelijkenis, kregen die bij elke vraag de bovenste plekken.
    documenten = {
        f"jaarverslag{n}.md": [(f"colofon inhoudsopgave jaarverslag{n} uitgave", 3)]
        for n in range(10)
    }
    documenten["thuiswerken.md"] = [
        ("thuiswerkvergoeding is 2,40 euro per dag", 2),
        ("thuiswerkvergoeding geldt per gewerkte dag thuis", 2),
    ]
    documenten["reiskosten.md"] = [
        ("reiskostenvergoeding is 0,23 euro per kilometer", 2),
        ("reiskostenvergoeding geldt per kilometer woon-werk", 2),
    ]
    kb_id = await _kennisbank_met_inzichten(fake_ollama, documenten)

    async def namen(vraag: str) -> list[str]:
        [vector] = await fake_ollama.embed([vraag])
        async with SessionLocal() as s:
            documenten = await kies_documenten(s, kb_id, vector, 1)
            gevonden = await zoek_inzichten(s, documenten, vector, per_document=2)
        return [g.bron.bestandsnaam for g in gevonden]

    thuiswerken = await namen("hoe hoog is de thuiswerkvergoeding per dag")
    reiskosten = await namen("hoe hoog is de reiskostenvergoeding per kilometer")
    assert thuiswerken == ["thuiswerken.md", "thuiswerken.md"]
    assert reiskosten == ["reiskosten.md", "reiskosten.md"]


async def test_documenten_eerst_geeft_inzichten_uit_elk_passend_document(fake_ollama):
    # Eén document met veel passende inzichten en vier met elk één: elk passend document krijgt
    # een plek, het grote document vult ze niet.
    documenten = {
        "groot.md": [(f"subsidie regeling groot onderdeel{n}", 3) for n in range(6)],
        **{f"klein{n}.md": [(f"subsidie regeling klein{n}", 2)] for n in range(4)},
        "anders.md": [("colofon inhoudsopgave uitgave", 3)],
    }
    kb_id = await _kennisbank_met_inzichten(fake_ollama, documenten)
    [vector] = await fake_ollama.embed(["welke subsidie regeling"])

    async with SessionLocal() as s:
        gekozen = await kies_documenten(s, kb_id, vector, 5)
        gevonden = await zoek_inzichten(s, gekozen, vector, per_document=1)

    namen = [g.bron.bestandsnaam for g in gevonden]
    assert sorted(namen) == ["groot.md", "klein0.md", "klein1.md", "klein2.md", "klein3.md"]


def _bron(document_id: uuid.UUID, naam: str) -> Bron:
    return Bron(uuid.uuid4(), document_id, naam, None, [], "tekst", 0.0)


def test_prompt_zegt_uit_hoeveel_documenten_de_bronnen_komen():
    a, b = uuid.uuid4(), uuid.uuid4()
    ctx = Context([_bron(a, "a.md"), _bron(a, "a.md"), _bron(b, "b.md")], [], {}, 400)
    assert "uit 2 van de 400 documenten" in vraag_met_context("Wat valt op?", ctx)
    # Geen telling zonder bronnen, als alle documenten meedoen of als het aantal onbekend is.
    assert "van de 400" not in vraag_met_context("x", Context([], [], {}, 400))
    assert " van de " not in vraag_met_context("x", Context([_bron(a, "a.md")], [], {}, 1))
    assert " van de " not in vraag_met_context("x", Context([_bron(a, "a.md")], []))
