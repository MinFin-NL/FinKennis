"""Inventarisaties: een volledige lijst uit alle documenten."""

import re
import uuid

import pytest
from pydantic_ai.exceptions import ModelHTTPError
from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal
from app.models import InventarisatieDocument, Vermelding
from app.rag import inventarisatie_worker as worker
from app.rag.inventarisatie import groepeer, rijwaarden, staat_in
from tests.test_api import _sse_events, _verwerk_wachtrij

KOLOMMEN = [
    {"naam": "NAAM", "uitleg": "Naam van de rapportage"},
    {"naam": "FREQUENTIE", "uitleg": "Hoe vaak"},
]


def _rapportages(sectie: str) -> list[dict]:
    """Vindt 'Rapport X (frequentie)' in een sectie, met het nummer van het fragment."""
    uit = []
    for nummer, tekst in re.findall(r"^\[(\d+)\][^\n]*\n(.*?)(?=^\[\d+\]|\Z)", sectie, re.M | re.S):
        for naam, frequentie in re.findall(r"(Rapport \w+) \((\w+)\)", tekst):
            uit.append(
                {
                    "kolom_1": naam,
                    "kolom_2": frequentie,
                    "citaat": f"{naam} ({frequentie})",
                    "fragment": int(nummer),
                }
            )
    return uit


async def _kennisbank(client, fake_ollama, documenten: dict[str, bytes]) -> str:
    kb = (await client.post("/api/v1/kennisbanken", json={"naam": "ICBR"})).json()
    url = f"/api/v1/kennisbanken/{kb['id']}"
    await client.post(
        f"{url}/documenten",
        files=[("bestanden", (n, t, "text/markdown")) for n, t in documenten.items()],
    )
    await _verwerk_wachtrij(fake_ollama)
    return url


async def _voer_uit(fake_chat) -> list[float]:
    """Wat run_worker doet, tot er niets meer te doen is; geeft de gevraagde wachttijden."""
    settings = get_settings()
    wachttijden = []
    while True:
        wacht = await worker.rond_af(SessionLocal, fake_chat.model, settings)
        if wacht is None:
            item = await worker.claim_next(SessionLocal)
            if item is None:
                return wachttijden
            wacht = await worker.process(item, SessionLocal, fake_chat.model, settings)
        wachttijden.append(wacht)


async def _start(client, url: str) -> str:
    r = await client.post(f"{url}/inventarisaties", json={"vraag": "Alle rapportages"})
    assert r.status_code == 202, r.text
    return f"{url}/inventarisaties/{r.json()['id']}"


@pytest.fixture(autouse=True)
def rapportages(fake_chat):
    fake_chat.kolommen = KOLOMMEN
    fake_chat.vermeldingen = _rapportages


async def test_leest_elk_document_helemaal_zonder_maximum(
    client, fake_ollama, fake_chat, monkeypatch
):
    # Meer documenten dan de chat er leest, en een document met meer vermeldingen dan er
    # fragmenten of bevindingen in de chat zouden passen, over meer secties.
    monkeypatch.setattr(get_settings(), "alles_max_documenten", 2)
    monkeypatch.setattr(get_settings(), "inventarisatie_sectie_tokens", 200)
    veel = "\n\n".join(
        f"## Deel {n}\n\nRapport nr{n} (jaarlijks) hoort hierbij. " + "vulling " * 60
        for n in range(25)
    )
    documenten = {f"d{n}.md": f"Rapport klein{n} (maandelijks)".encode() for n in range(6)}
    url = await _kennisbank(client, fake_ollama, {"veel.md": veel.encode(), **documenten})

    inv = await _start(client, url)
    onderweg = (await client.get(inv)).json()
    assert onderweg["status"] == "verwerken"
    assert (onderweg["documentenTotaal"], onderweg["documentenGelezen"]) == (7, 0)
    assert onderweg["rijen"] == []

    await _voer_uit(fake_chat)
    klaar = (await client.get(inv)).json()

    assert klaar["status"] == "gereed"
    assert (klaar["documentenGelezen"], klaar["documentenMislukt"]) == (7, 0)
    assert len(klaar["rijen"]) == 25 + 6
    per_doc = {d["bestandsnaam"]: d for d in klaar["documenten"]}
    assert per_doc["veel.md"]["aantalVermeldingen"] == 25
    assert per_doc["veel.md"]["sectiesTotaal"] > 1
    assert all(v["citaatGevonden"] for r in klaar["rijen"] for v in r["vermeldingen"])


async def test_dubbele_vermeldingen_worden_een_rij_met_alle_bronnen(client, fake_ollama, fake_chat):
    url = await _kennisbank(
        client,
        fake_ollama,
        {
            "a.md": b"Rapport Bedrijfsvoering (onbekend)",
            "b.md": b"Zie Rapport Bedrijfsvoering (jaarlijks)",
            "c.md": b"Zie ook Rapport JBR (jaarlijks)",
            "d.md": b"Rapport Anders (wekelijks)",
        },
    )

    def groepen(prompt: str) -> list[dict]:
        nummers = {n: int(i) for i, n in re.findall(r"\[(\d+)\] (.+)", prompt)}
        return [{"nummers": [nummers["Rapport Bedrijfsvoering"], nummers["Rapport JBR"], 99]}]

    fake_chat.groepen = groepen
    inv = await _start(client, url)
    await _voer_uit(fake_chat)
    rijen = (await client.get(inv)).json()["rijen"]

    assert [r["waarden"] for r in rijen] == [
        ["Rapport Anders", "wekelijks"],
        ["Rapport Bedrijfsvoering", "jaarlijks"],
    ]
    assert [v["bestandsnaam"] for v in rijen[1]["vermeldingen"]] == ["a.md", "b.md", "c.md"]


async def test_verzonnen_citaat_blijft_staan_met_een_markering(client, fake_ollama, fake_chat):
    url = await _kennisbank(client, fake_ollama, {"a.md": b"Hier staat iets anders."})
    fake_chat.vermeldingen = lambda sectie: [
        {"kolom_1": "Rapport X", "kolom_2": "", "citaat": "Rapport X verschijnt", "fragment": 9}
    ]
    inv = await _start(client, url)
    await _voer_uit(fake_chat)

    [rij] = (await client.get(inv)).json()["rijen"]
    assert rij["waarden"] == ["Rapport X", "onbekend"]
    assert rij["vermeldingen"][0]["citaatGevonden"] is False


async def test_mislukt_document_telt_niet_als_gelezen_en_kan_opnieuw(
    client, fake_ollama, fake_chat
):
    url = await _kennisbank(
        client, fake_ollama, {"goed.md": b"Rapport A (jaarlijks)", "lastig.md": b"Rapport B (elk)"}
    )

    def kapot(sectie: str):
        if "lastig.md" in sectie:
            raise ModelHTTPError(status_code=400, model_name="nep", body="content_filter")
        return _rapportages(sectie)

    fake_chat.vermeldingen = kapot
    inv = await _start(client, url)
    # Een fout die aan het document ligt, houdt de andere documenten niet op.
    assert not any(await _voer_uit(fake_chat))

    data = (await client.get(inv)).json()
    assert data["status"] == "gereed"
    assert (data["documentenGelezen"], data["documentenMislukt"]) == (1, 1)
    assert [r["waarden"][0] for r in data["rijen"]] == ["Rapport A"]

    fake_chat.vermeldingen = _rapportages
    fake_chat.inventarisecties.clear()
    r = await client.post(f"{inv}/opnieuw")
    assert r.json()["status"] == "verwerken"
    await _voer_uit(fake_chat)

    data = (await client.get(inv)).json()
    assert data["documentenGelezen"] == 2
    assert [r["waarden"][0] for r in data["rijen"]] == ["Rapport A", "Rapport B"]
    assert len(fake_chat.inventarisecties) == 1  # alleen het mislukte document
    assert (await client.post(f"{inv}/opnieuw")).status_code == 409


async def test_rate_limit_wacht_en_gaat_verder_waar_hij_was(
    client, fake_ollama, fake_chat, monkeypatch
):
    monkeypatch.setattr(get_settings(), "inventarisatie_sectie_tokens", 100)
    tekst = "\n\n".join(
        f"## Deel {n}\n\nRapport nr{n} (jaarlijks) " + "vulling " * 60 for n in range(4)
    )
    url = await _kennisbank(client, fake_ollama, {"a.md": tekst.encode()})
    beurt = 0

    def soms_te_druk(sectie: str):
        nonlocal beurt
        beurt += 1
        if beurt == 3:
            raise ModelHTTPError(status_code=429, model_name="nep", body="te druk")
        return _rapportages(sectie)

    fake_chat.vermeldingen = soms_te_druk
    inv = await _start(client, url)
    wachttijden = await _voer_uit(fake_chat)

    assert worker.WACHTTIJDEN[0] in wachttijden
    data = (await client.get(inv)).json()
    assert len(data["rijen"]) == 4
    assert beurt == data["documenten"][0]["sectiesTotaal"] + 1  # alleen de mislukte sectie dubbel


async def test_samenvoegen_mislukt_geeft_toch_een_lijst(client, fake_ollama, fake_chat):
    url = await _kennisbank(client, fake_ollama, {"a.md": b"Rapport A (elk), Rapport B (elk)"})

    def kapot(prompt: str):
        raise ModelHTTPError(status_code=500, model_name="nep", body="kapot")

    fake_chat.groepen = kapot
    inv = await _start(client, url)
    await _voer_uit(fake_chat)
    data = (await client.get(inv)).json()
    assert data["status"] == "gereed"
    assert "dubbelingen" in data["foutmelding"]
    assert len(data["rijen"]) == 2


async def test_onleesbaar_en_verwijderd_document_staan_in_de_dekking(
    client, fake_ollama, fake_chat
):
    url = await _kennisbank(
        client, fake_ollama, {"a.md": b"Rapport A (jaarlijks)", "weg.md": b"Rapport Weg (elk)"}
    )
    kapot = ("bestanden", ("kapot.pdf", b"geen pdf", "application/pdf"))
    await client.post(f"{url}/documenten", files=[kapot])
    await _verwerk_wachtrij(fake_ollama)
    inv = await _start(client, url)
    documenten = (await client.get(f"{url}/documenten")).json()
    weg = next(d["id"] for d in documenten if d["bestandsnaam"] == "weg.md")
    await client.delete(f"{url}/documenten/{weg}")

    await _voer_uit(fake_chat)
    data = (await client.get(inv)).json()
    assert data["status"] == "gereed"
    assert (data["documentenTotaal"], data["documentenGelezen"], data["documentenMislukt"]) == (
        3,
        1,
        2,
    )
    fouten = {d["bestandsnaam"]: d["foutmelding"] for d in data["documenten"]}
    assert fouten["a.md"] is None
    assert fouten["kapot.pdf"] and fouten["weg.md"] == worker.VERWIJDERD


async def test_verwijderen_stopt_het_lezen(client, fake_ollama, fake_chat):
    url = await _kennisbank(client, fake_ollama, {"a.md": b"Rapport A (jaarlijks)"})
    inv = await _start(client, url)
    item = await worker.claim_next(SessionLocal)
    assert (await client.delete(inv)).status_code == 204

    assert await worker.process(item, SessionLocal, fake_chat.model, get_settings()) == 0
    assert fake_chat.inventarisecties == []
    async with SessionLocal() as s:
        assert await s.scalar(select(func.count()).select_from(InventarisatieDocument)) == 0
        assert await s.scalar(select(func.count()).select_from(Vermelding)) == 0
    assert (await client.get(inv)).status_code == 404


async def test_na_een_herstart_gaat_hij_verder(client, fake_ollama, fake_chat):
    url = await _kennisbank(client, fake_ollama, {"a.md": b"Rapport A (jaarlijks)"})
    inv = await _start(client, url)
    assert await worker.claim_next(SessionLocal)
    assert await worker.claim_next(SessionLocal) is None
    await worker.requeue_stuck(SessionLocal)
    await _voer_uit(fake_chat)
    assert (await client.get(inv)).json()["documentenGelezen"] == 1


async def test_inventarisatie_van_een_andere_kennisbank_is_niet_te_zien(
    client, fake_ollama, fake_chat
):
    url = await _kennisbank(client, fake_ollama, {"a.md": b"Rapport A (jaarlijks)"})
    inv = await _start(client, url)
    ander = (await client.post("/api/v1/kennisbanken", json={"naam": "B"})).json()["id"]
    andere_url = f"/api/v1/kennisbanken/{ander}/inventarisaties"
    assert (await client.get(f"{andere_url}/{inv.rsplit('/', 1)[1]}")).status_code == 404
    # Zonder verwerkte documenten valt er niets te lezen.
    assert (await client.post(andere_url, json={"vraag": "Alles"})).status_code == 409


async def test_chat_stelt_een_inventarisatie_voor_bij_een_volledige_lijst(
    client, fake_ollama, fake_chat
):
    url = await _kennisbank(client, fake_ollama, {"a.md": b"Rapport A (jaarlijks)"})
    gesprek = (await client.post(f"{url}/gesprekken", json={})).json()
    berichten = f"/api/v1/gesprekken/{gesprek['id']}/berichten"
    fake_chat.herschreven = "rapportages"

    r = await client.post(berichten, json={"inhoud": "Wat is A?"})
    assert "inventarisatie" not in [e for e, _ in _sse_events(r.text)]

    fake_chat.volledige_lijst = True
    fake_chat.reikwijdte = "alle_documenten"
    nieuw = (await client.post(f"{url}/gesprekken", json={})).json()
    vraag = "Geef alle rapportages: NAAM | FREQUENTIE"
    r = await client.post(f"/api/v1/gesprekken/{nieuw['id']}/berichten", json={"inhoud": vraag})
    events = _sse_events(r.text)
    assert events[0] == ("inventarisatie", {"vraag": vraag})
    # Dan geen dure leesronde: een snel antwoord uit de beste bronnen.
    assert fake_chat.leesgroepen == []
    assert dict(events)["dekking"]["alleDocumenten"] is False
    assert events[-1][0] == "klaar"


@pytest.mark.parametrize(
    ("citaat", "gevonden"),
    [
        ("de Jaarrapportage Bedrijfsvoering Rijk verschijnt", True),
        ("De  jaarrapportage “Bedrijfsvoering Rijk”", True),  # opmaak maakt niet uit
        ("jaarrapportage … elk jaar in mei", True),
        ("in mei … jaarrapportage", False),  # verkeerde volgorde
        ("de Jaarrapportage Bedrijfsvoering verschijnt", False),  # woord weggelaten
        ("rapportage Bedrijfsvoering", False),  # half woord
        ("", False),
        ("…", False),
    ],
)
def test_citaat_moet_letterlijk_in_de_tekst_staan(citaat, gevonden):
    tekst = "Dat de Jaarrapportage\nBedrijfsvoering Rijk verschijnt, is elk jaar in mei."
    assert staat_in(citaat, tekst) is gevonden


async def test_onbekende_namen_worden_niet_samengevoegd():
    a, b, c, d = (uuid.uuid4() for _ in range(4))
    groepen = await groepeer(None, "x", {a: "onbekend", b: "Onbekend", c: "Zorg", d: "zorg."})
    assert groepen[c] == groepen[d] == 1
    assert groepen[a] != groepen[b]


def test_rijwaarden_kiest_het_vaakst_genoemde_en_liefst_iets_bekends():
    assert rijwaarden([["A", "onbekend", "x"], ["A", "Maand", "y"], ["a", "onbekend", "y"]]) == [
        "A",
        "Maand",
        "y",
    ]
