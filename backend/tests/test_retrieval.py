import hashlib
import uuid

from app.db import SessionLocal
from app.models import Chunk, Document, Inzicht, Kennisbank
from app.rag.retrieval import (
    BELANG_BONUS,
    per_document_bij_elkaar,
    rangschik_inzichten,
    rrf,
    spreid_over_documenten,
    zoek_inzichten,
)


def test_rrf_beloont_treffers_in_beide_lijsten():
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    scores = rrf([[a, b], [c, b]])
    assert max(scores, key=scores.get) == b
    assert scores[a] == scores[c]


def test_spreiden_geeft_elk_document_een_plek_en_groepeert_per_document():
    a, b = uuid.uuid4(), uuid.uuid4()
    a1, a2, a3, b1 = (uuid.uuid4() for _ in range(4))
    document_van = {a1: a, a2: a, a3: a, b1: b}
    # Document a staat bovenaan; zonder spreiding kwam b er niet in.
    gekozen = spreid_over_documenten([a1, a2, a3, b1], document_van, limiet=3, per_document=2)
    assert gekozen == [a1, a2, b1]
    # Per document bij elkaar, ook als de beste van b tussen die van a in staat.
    gekozen = spreid_over_documenten([a1, b1, a2], document_van, limiet=3, per_document=2)
    assert gekozen == [a1, a2, b1]


def test_spreiden_vult_open_plekken_als_er_weinig_documenten_zijn():
    a = uuid.uuid4()
    ids = [uuid.uuid4() for _ in range(4)]
    gekozen = spreid_over_documenten(ids, dict.fromkeys(ids, a), limiet=3, per_document=1)
    assert gekozen == ids[:3]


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
            gevonden = await zoek_inzichten(s, kb_id, vector, limiet=2, per_document=2)
        return [g.bron.bestandsnaam for g in gevonden]

    thuiswerken = await namen("hoe hoog is de thuiswerkvergoeding per dag")
    reiskosten = await namen("hoe hoog is de reiskostenvergoeding per kilometer")
    assert thuiswerken == ["thuiswerken.md", "thuiswerken.md"]
    assert reiskosten == ["reiskosten.md", "reiskosten.md"]
