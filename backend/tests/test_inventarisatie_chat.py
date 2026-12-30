"""Praten over de lijst van een inventarisatie."""

import re

import pytest
from pydantic_ai.exceptions import ModelHTTPError

from app.config import get_settings
from app.rag.inventarisatie_chat import Rij, tellingen
from tests.test_api import _sse_events
from tests.test_inventarisaties import KOLOMMEN, _kennisbank, _rapportages, _start, _voer_uit


@pytest.fixture(autouse=True)
def rapportages(fake_chat):
    fake_chat.kolommen = KOLOMMEN
    fake_chat.vermeldingen = _rapportages


async def _lijst(client, fake_ollama, fake_chat, aantal: int) -> tuple[str, str]:
    """Een inventarisatie met `aantal` rijen (r00, r01, …), om en om jaarlijks en wekelijks."""
    tekst = "\n\n".join(
        f"Rapport r{n:02} ({'wekelijks' if n % 2 else 'jaarlijks'})" for n in range(aantal)
    )
    url = await _kennisbank(
        client, fake_ollama, {"a.md": tekst.encode(), "b.md": b"Rapport r00 (x)"}
    )
    inv = await _start(client, url)
    await _voer_uit(fake_chat)
    assert len((await client.get(inv)).json()["rijen"]) == aantal
    return url, inv.rsplit("/", 1)[1]


async def _gesprek(client, url: str, inv_id: str) -> str:
    r = await client.post(f"{url}/gesprekken", json={"inventarisatieId": inv_id})
    assert r.status_code == 201, r.text
    return f"/api/v1/gesprekken/{r.json()['id']}"


async def _vraag(client, gesprek: str, vraag: str) -> list[tuple[str, object]]:
    r = await client.post(f"{gesprek}/berichten", json={"inhoud": vraag})
    assert r.status_code == 200, r.text
    return _sse_events(r.text)


def _wekelijks(prompt: str) -> list[int]:
    return [int(n) for n in re.findall(r"^\[(\d+)\].*wekelijks", prompt, re.M)]


@pytest.fixture
def kleine_delen(monkeypatch):
    monkeypatch.setattr(get_settings(), "inventarisatie_chat_tokens", 300)
    monkeypatch.setattr(get_settings(), "inventarisatie_deel_tokens", 150)


async def test_korte_lijst_gaat_in_een_keer_mee(client, fake_ollama, fake_chat):
    url, inv_id = await _lijst(client, fake_ollama, fake_chat, 4)
    gesprek = await _gesprek(client, url, inv_id)
    events = await _vraag(client, gesprek, "Welke zijn wekelijks?")

    assert [e for e, _ in events][:2] == ["bronnen", "dekking"]
    assert events[-1][0] == "klaar"
    assert fake_chat.kiesprompts == []
    prompt = fake_chat.laatste_berichten[-1]["content"]
    assert "De lijst heeft 4 rijen." in prompt
    assert "[2] NAAM: Rapport r01 | FREQUENTIE: wekelijks | 1 doc.: a.md" in prompt
    assert "FREQUENTIE: jaarlijks (2); wekelijks (2)" in prompt

    detail = (await client.get(gesprek)).json()
    assert detail["inventarisatieId"] == inv_id
    antwoord = detail["berichten"][1]
    # Alleen de rij waar het antwoord naar verwijst, met het nummer uit de tabel.
    [bron] = antwoord["bronnen"]
    assert (bron["nummer"], bron["naam"], bron["aantalDocumenten"]) == (1, "Rapport r00", 2)
    assert antwoord["dekking"]["rijenTotaal"] == 4


async def test_lange_lijst_elke_rij_wordt_bekeken(client, fake_ollama, fake_chat, kleine_delen):
    url, inv_id = await _lijst(client, fake_ollama, fake_chat, 40)
    fake_chat.kies = lambda p: [*_wekelijks(p), 999]
    events = await _vraag(client, await _gesprek(client, url, inv_id), "Welke zijn wekelijks?")

    langs = [int(n) for p in fake_chat.kiesprompts for n in re.findall(r"^\[(\d+)\]", p, re.M)]
    assert len(fake_chat.kiesprompts) > 1
    assert sorted(langs) == list(range(1, 41))
    voortgang = [d for e, d in events if e == "voortgang"]
    assert voortgang[0] == {"gelezen": 0, "totaal": 40}
    assert voortgang[-1] == {"gelezen": 40, "totaal": 40}

    # Het aantal klopt, ook als niet alle passende rijen in het antwoord passen.
    dekking = dict(events)["dekking"]
    assert (dekking["rijenPassend"], dekking["rijenNietBekeken"]) == (20, 0)
    assert 0 < dekking["rijenGetoond"] < 20
    prompt = fake_chat.laatste_berichten[-1]["content"]
    assert "20 rijen passen bij de vraag." in prompt
    assert "Zeg dat je niet alle passende rijen kunt noemen." in prompt
    assert "jaarlijks |" not in prompt.split("# Rijen")[1]


async def test_mislukt_deel_wordt_opnieuw_geprobeerd_en_anders_gemeld(
    client, fake_ollama, fake_chat, kleine_delen
):
    url, inv_id = await _lijst(client, fake_ollama, fake_chat, 40)
    gesprek = await _gesprek(client, url, inv_id)
    pogingen = 0

    def kapot(prompt: str) -> list[int]:
        nonlocal pogingen
        if "[1] " in prompt:
            pogingen += 1
            if pogingen < grens:
                raise ModelHTTPError(status_code=500, model_name="nep", body="kapot")
        return _wekelijks(prompt)

    fake_chat.kies = kapot
    grens = 2
    dekking = dict(await _vraag(client, gesprek, "Welke zijn wekelijks?"))["dekking"]
    assert (dekking["rijenPassend"], dekking["rijenNietBekeken"]) == (20, 0)

    pogingen, grens = 0, 99
    dekking = dict(await _vraag(client, gesprek, "Welke zijn wekelijks?"))["dekking"]
    assert pogingen == 2
    assert dekking["rijenNietBekeken"] > 0
    assert "konden niet worden bekeken" in fake_chat.laatste_berichten[-1]["content"]


async def test_alles_mislukt_geeft_een_fout(client, fake_ollama, fake_chat, kleine_delen):
    url, inv_id = await _lijst(client, fake_ollama, fake_chat, 40)

    def te_druk(prompt: str):
        raise ModelHTTPError(status_code=429, model_name="nep", body="te druk")

    fake_chat.kies = te_druk
    events = await _vraag(client, await _gesprek(client, url, inv_id), "Welke?")
    assert events[-1][0] == "fout"
    assert "te druk" in events[-1][1]["detail"]


async def test_vervolgvraag_kent_het_gesprek_en_de_genoemde_rijen(
    client, fake_ollama, fake_chat, kleine_delen
):
    url, inv_id = await _lijst(client, fake_ollama, fake_chat, 40)
    gesprek = await _gesprek(client, url, inv_id)
    fake_chat.kies = lambda p: [1] if "[1] " in p else []
    await _vraag(client, gesprek, "Wat is r00?")  # het antwoord noemt [1]

    fake_chat.herschreven = "Welke rapportages zijn wekelijks?"
    fake_chat.kiesprompts.clear()
    fake_chat.kies = _wekelijks
    await _vraag(client, gesprek, "En de wekelijkse?")
    assert "Wat is r00?" in fake_chat.herschrijfberichten[-1]["content"]
    assert all("Vraag: Welke rapportages zijn wekelijks?" in p for p in fake_chat.kiesprompts)
    prompt = fake_chat.laatste_berichten[-1]["content"]
    assert "kwamen in je vorige antwoord voor: [1]." in prompt
    assert prompt.endswith("Vraag: En de wekelijkse?")


async def test_brede_vraag_is_een_greep_en_geen_telling(
    client, fake_ollama, fake_chat, kleine_delen
):
    url, inv_id = await _lijst(client, fake_ollama, fake_chat, 40)
    fake_chat.breed = True
    fake_chat.kies = lambda p: [int(re.search(r"^\[(\d+)\]", p, re.M)[1])]
    events = await _vraag(client, await _gesprek(client, url, inv_id), "Vat samen")
    assert dict(events)["dekking"]["rijenPassend"] is None
    prompt = fake_chat.laatste_berichten[-1]["content"]
    assert "passen bij de vraag" not in prompt
    assert "# Telling in de hele lijst (40 rijen)" in prompt


async def test_gesprekken_staan_apart_en_verdwijnen_met_de_inventarisatie(
    client, fake_ollama, fake_chat
):
    url, inv_id = await _lijst(client, fake_ollama, fake_chat, 2)
    gewoon = (await client.post(f"{url}/gesprekken", json={})).json()["id"]
    gesprek = await _gesprek(client, url, inv_id)

    assert [g["id"] for g in (await client.get(f"{url}/gesprekken")).json()] == [gewoon]
    r = await client.get(f"{url}/gesprekken", params={"inventarisatieId": inv_id})
    assert [g["id"] for g in r.json()] == [gesprek.rsplit("/", 1)[1]]

    await client.delete(f"{url}/inventarisaties/{inv_id}")
    assert (await client.get(gesprek)).status_code == 404
    assert (await client.get(f"/api/v1/gesprekken/{gewoon}")).status_code == 200


async def test_niet_over_een_lopende_of_andere_inventarisatie(client, fake_ollama, fake_chat):
    url = await _kennisbank(client, fake_ollama, {"a.md": b"Rapport A (jaarlijks)"})
    inv_id = (await _start(client, url)).rsplit("/", 1)[1]
    gesprek = await _gesprek(client, url, inv_id)
    r = await client.post(f"{gesprek}/berichten", json={"inhoud": "Wat staat erin?"})
    assert r.status_code == 409
    assert (await client.get(gesprek)).json()["berichten"] == []

    ander = (await client.post("/api/v1/kennisbanken", json={"naam": "B"})).json()["id"]
    r = await client.post(
        f"/api/v1/kennisbanken/{ander}/gesprekken", json={"inventarisatieId": inv_id}
    )
    assert r.status_code == 404


def test_tellingen_slaan_kolommen_over_waar_elke_waarde_anders_is():
    rijen = [
        Rij(n, [f"naam {n}", w, f"uitleg {n}"], ["a.md"], "", True, "a.md", None)
        for n, w in enumerate(["Maand", "maand", "onbekend"], start=1)
    ]
    assert tellingen(rijen, ["NAAM", "FREQUENTIE", "UITLEG"]).splitlines() == [
        "- FREQUENTIE: Maand (2); onbekend (1)",
        "- Document: a.md (3)",
    ]
