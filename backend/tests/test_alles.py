"""Vragen over alle documenten: exact tellen en elk document lezen (map-reduce)."""

import uuid

import pytest
from pydantic_ai.exceptions import ModelHTTPError

from app.config import get_settings
from app.db import SessionLocal
from app.rag.alles import Lezer, Stuk, TeLezen, groepen
from app.rag.retrieval import Bron, tel_term
from tests.conftest import _elk_document_eerste_stuk
from tests.test_api import DOC, _sse_events, _verwerk_wachtrij

JBR_2024 = b"""# Jaarrapportage 2024

De Jaarrapportage Bedrijfsvoering Rijk 2024 laat zien dat de inhuur van externen stijgt.

## Inkoop

Zoals in eerdere jaarrapportages bedrijfsvoering rijk staat, groeit de inkoop via categorieen.
"""

AGENDA = b"""# Agenda ICBR

Punt 3: bespreking van de Jaarrapportage Bedrijfsvoering Rijk 2025.
"""

TERM = "Jaarrapportage Bedrijfsvoering Rijk"


async def _kennisbank(client, fake_ollama) -> tuple[dict, str]:
    kb = (await client.post("/api/v1/kennisbanken", json={"naam": "ICBR"})).json()
    await client.post(
        f"/api/v1/kennisbanken/{kb['id']}/documenten",
        files=[
            ("bestanden", ("jbr2024.md", JBR_2024, "text/markdown")),
            ("bestanden", ("agenda.md", AGENDA, "text/markdown")),
            ("bestanden", ("thuiswerken.md", DOC, "text/markdown")),
        ],
    )
    await _verwerk_wachtrij(fake_ollama)
    gesprek = (await client.post(f"/api/v1/kennisbanken/{kb['id']}/gesprekken", json={})).json()
    return kb, f"/api/v1/gesprekken/{gesprek['id']}/berichten"


async def test_telling_vindt_de_term_in_alle_documenten_ook_verbogen(client, fake_ollama):
    kb, _ = await _kennisbank(client, fake_ollama)
    await client.post(
        f"/api/v1/kennisbanken/{kb['id']}/documenten",
        files=[
            (
                "bestanden",
                ("meervoud.md", b"Over de jaarrapportages bedrijfsvoering rijk.", "text/markdown"),
            ),
            (
                "bestanden",
                ("rws.md", b"Jaarrapportage bedrijfsvoering Rijkswaterstaat.", "text/markdown"),
            ),
        ],
    )
    await _verwerk_wachtrij(fake_ollama)
    async with SessionLocal() as s:
        treffers = await tel_term(s, uuid.UUID(kb["id"]), TERM)
        niets = await tel_term(s, uuid.UUID(kb["id"]), "Rijksbegroting Defensie")

    # Ook het meervoud telt mee (de stemmer maakt daar een ander woord van), maar een langer
    # woord dat met een kort woord uit de term begint niet.
    assert sorted(t.bestandsnaam for t in treffers) == ["agenda.md", "jbr2024.md", "meervoud.md"]
    assert niets == []


async def test_vraag_over_alle_documenten_leest_elk_document(client, fake_ollama, fake_chat):
    _, url = await _kennisbank(client, fake_ollama)
    fake_chat.reikwijdte = "alle_documenten"
    fake_chat.termen = [f'"{TERM}"']  # aanhalingstekens gaan eraf

    r = await client.post(url, json={"inhoud": f"In hoeveel documenten komt de {TERM} terug?"})
    events = _sse_events(r.text)

    # Eerst de voortgang van het lezen, dan de bronnen en het antwoord.
    voortgang = [d for e, d in events if e == "voortgang"]
    assert voortgang[0] == {"gelezen": 0, "totaal": 3}
    assert voortgang[-1] == {"gelezen": 3, "totaal": 3}
    soorten = [e for e, _ in events]
    assert soorten.index("bronnen") > soorten.index("voortgang")
    assert soorten[-1] == "klaar"

    # Elk document is gelezen; de documenten met de term eerst.
    gelezen = "\n".join(fake_chat.leesgroepen)
    assert gelezen.index("jbr2024.md") < gelezen.index("thuiswerken.md")
    assert gelezen.index("agenda.md") < gelezen.index("thuiswerken.md")
    assert f"Vraag: In hoeveel documenten komt de {TERM} terug?" in gelezen

    prompt = fake_chat.laatste_berichten[-1]["content"]
    # De telling is exact, over alle documenten, en staat bovenaan.
    assert prompt.startswith("# Telling in alle documenten")
    assert f'"{TERM}": in 2 documenten' in prompt
    assert "Voor deze vraag zijn 3 van de 3 documenten in de kennisbank gelezen" in prompt
    assert "# Bevindingen per document" in prompt
    for naam in ("jbr2024.md", "agenda.md", "thuiswerken.md"):
        assert f"Gelezen in {naam}." in prompt

    # De bevindingen zijn de bronnen, met hun tekst erbij voor een vervolgvraag.
    bronnen = events[soorten.index("bronnen")][1]
    assert {b["bestandsnaam"] for b in bronnen} == {"jbr2024.md", "agenda.md", "thuiswerken.md"}
    assert all(b["inzicht"].startswith("Gelezen in") for b in bronnen)


async def test_alle_documenten_met_de_term_gaan_voor_tot_het_maximum(
    client, fake_ollama, fake_chat, monkeypatch
):
    monkeypatch.setattr(get_settings(), "alles_max_documenten", 2)
    _, url = await _kennisbank(client, fake_ollama)
    fake_chat.reikwijdte = "alle_documenten"
    fake_chat.termen = [TERM]

    r = await client.post(url, json={"inhoud": "Waar gaat het over de JBR?"})

    assert [d for e, d in _sse_events(r.text) if e == "voortgang"][-1]["totaal"] == 2
    gelezen = "\n".join(fake_chat.leesgroepen)
    assert "jbr2024.md" in gelezen and "agenda.md" in gelezen
    assert "thuiswerken.md" not in gelezen


async def test_gerichte_vraag_krijgt_de_telling_zonder_alles_te_lezen(
    client, fake_ollama, fake_chat
):
    _, url = await _kennisbank(client, fake_ollama)
    fake_chat.termen = [TERM]

    r = await client.post(url, json={"inhoud": f"Wat zegt de {TERM} over inhuur?"})

    assert "voortgang" not in [e for e, _ in _sse_events(r.text)]
    assert fake_chat.leesgroepen == []
    prompt = fake_chat.laatste_berichten[-1]["content"]
    assert f'"{TERM}": in 2 documenten' in prompt
    assert "# Fragmenten" in prompt


def _te_lezen(naam: str, stukken: int = 1, woorden: int = 10) -> TeLezen:
    doc = uuid.uuid4()
    bronnen = [
        Bron(uuid.uuid4(), doc, naam, n, [], "tekst " * woorden, 0.0) for n in range(stukken)
    ]
    return TeLezen(doc, naam, [Stuk(b.tekst, b) for b in bronnen])


def test_groepen_blijven_onder_het_budget_en_een_groot_document_gaat_alleen():
    klein = [_te_lezen(f"k{n}.md", woorden=30) for n in range(4)]  # ~39 tokens elk
    groot = _te_lezen("groot.md", woorden=300)

    uit = groepen([klein[0], klein[1], groot, klein[2], klein[3]], max_tokens=100)

    assert [[d.bestandsnaam for d in g] for g in uit] == [
        ["k0.md", "k1.md"],
        ["groot.md"],
        ["k2.md", "k3.md"],
    ]


async def test_mislukt_groepje_telt_als_niet_gelezen(fake_chat):
    def lezen(groep: str):
        if "kapot.md" in groep:
            raise ModelHTTPError(status_code=429, model_name="nep", body="te druk")
        return [
            {"document": 1, "relevant": True, "bevindingen": [{"tekst": "Ja.", "stukken": [1]}]}
        ]

    fake_chat.lezen = lezen
    goed, kapot = _te_lezen("goed.md"), _te_lezen("kapot.md")
    lezer = Lezer(fake_chat.model, "Vraag?", [goed, kapot], max_tokens=1, gelijktijdig=2)

    assert [n async for n in lezer.lees()][-1] == 2
    assert lezer.niet_gelezen == 1
    assert [b.bron.bestandsnaam for b in lezer.bevindingen] == ["goed.md"]


async def test_na_een_mislukt_groepje_wordt_elk_document_apart_gelezen(fake_chat):
    def lezen(groep: str):
        if "kapot.md" in groep:
            raise ModelHTTPError(status_code=400, model_name="nep", body="content_filter")
        return _elk_document_eerste_stuk(groep)

    fake_chat.lezen = lezen
    a, kapot, b = _te_lezen("a.md"), _te_lezen("kapot.md"), _te_lezen("b.md")
    apart = _te_lezen("groot.md", woorden=300)
    lezer = Lezer(fake_chat.model, "Vraag?", [a, kapot, b, apart], 100, gelijktijdig=1)
    assert len(lezer.groepen) == 2

    # Eerst telt alleen wat gelukt is; aan het eind is elk document afgehandeld.
    assert [n async for n in lezer.lees()] == [1, 2, 3, 4]
    assert lezer.mislukt == {kapot.document_id}
    assert [x.bron.bestandsnaam for x in lezer.bevindingen] == ["a.md", "b.md", "groot.md"]


async def test_alles_mislukt_geeft_de_fout_door(fake_chat):
    def lezen(groep: str):
        raise ModelHTTPError(status_code=429, model_name="nep", body="te druk")

    fake_chat.lezen = lezen
    lezer = Lezer(fake_chat.model, "Vraag?", [_te_lezen("a.md")], max_tokens=100, gelijktijdig=1)

    with pytest.raises(ModelHTTPError):
        async for _ in lezer.lees():
            pass


async def test_bevinding_zonder_geldig_stuk_of_van_een_onbekend_document_vervalt(fake_chat):
    fake_chat.lezen = lambda groep: [
        {"document": 1, "relevant": True, "bevindingen": [{"tekst": "Verzonnen.", "stukken": [9]}]},
        {
            "document": 5,
            "relevant": True,
            "bevindingen": [{"tekst": "Bestaat niet.", "stukken": [1]}],
        },
        {"document": 2, "relevant": False, "bevindingen": [{"tekst": "Niets.", "stukken": [1]}]},
    ]
    lezer = Lezer(fake_chat.model, "Vraag?", [_te_lezen("a.md"), _te_lezen("b.md")], 1000, 1)

    async for _ in lezer.lees():
        pass

    assert lezer.bevindingen == []
    assert lezer.niet_gelezen == 0
