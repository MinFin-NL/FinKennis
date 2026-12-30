"""De dekking van een antwoord, en vragen daarover ('welke documenten heb je gebruikt?')."""

import uuid

from pydantic_ai.exceptions import ModelHTTPError
from sqlalchemy import update

from app.config import get_settings
from app.db import SessionLocal
from app.models import Bericht
from app.rag.dekking import dekking_antwoord
from tests.conftest import _elk_document_eerste_stuk
from tests.test_api import _sse_events, _verwerk_wachtrij

VRAAG = "Hoeveel documenten heb je hiervoor gebruikt en welke zijn dat?"


async def _gesprek(client, fake_ollama, aantal: int) -> tuple[str, str]:
    kb = (await client.post("/api/v1/kennisbanken", json={"naam": "ICBR"})).json()
    url = f"/api/v1/kennisbanken/{kb['id']}"
    await client.post(
        f"{url}/documenten",
        files=[
            ("bestanden", (f"d{n}.md", f"Rapport {n} over inkoop.".encode(), "text/markdown"))
            for n in range(aantal)
        ],
    )
    await _verwerk_wachtrij(fake_ollama)
    gesprek = (await client.post(f"{url}/gesprekken", json={})).json()
    return url, f"/api/v1/gesprekken/{gesprek['id']}"


async def _vraag(client, gesprek: str, inhoud: str) -> list[tuple[str, object]]:
    return _sse_events((await client.post(f"{gesprek}/berichten", json={"inhoud": inhoud})).text)


def _tekst(events) -> str:
    return "".join(d for e, d in events if e == "token")


async def test_dekking_telt_mislukt_en_overgeslagen_niet_als_bekeken(
    client, fake_ollama, fake_chat, monkeypatch
):
    monkeypatch.setattr(get_settings(), "alles_max_documenten", 4)
    monkeypatch.setattr(get_settings(), "alles_tokens_per_aanroep", 1)
    url, gesprek = await _gesprek(client, fake_ollama, 6)
    kapot = ("bestanden", ("kapot.pdf", b"geen pdf", "application/pdf"))
    await client.post(f"{url}/documenten", files=[kapot])
    await _verwerk_wachtrij(fake_ollama)

    slecht: list[str] = []

    def lezen(groep: str):
        naam = groep.split("## Document 1: ")[1].splitlines()[0]
        if not slecht or naam in slecht:
            slecht[:] = [naam]
            raise ModelHTTPError(status_code=400, model_name="nep", body="content_filter")
        return _elk_document_eerste_stuk(groep)

    fake_chat.lezen = lezen
    fake_chat.reikwijdte = "alle_documenten"
    events = await _vraag(client, gesprek, "Geef een overzicht")

    dekking = dict(events)["dekking"]
    assert dekking["alleDocumenten"] is True
    assert len(dekking["bekeken"]) == 3
    assert dekking["mislukt"] == slecht
    assert len(dekking["overgeslagen"]) == 2
    assert dekking["nietVerwerkt"] == ["kapot.pdf"]
    # Het taalmodel krijgt dezelfde aantallen.
    prompt = fake_chat.laatste_berichten[-1]["content"]
    assert "zijn 3 van de 6 documenten in de kennisbank gelezen" in prompt
    assert "1 documenten konden niet worden gelezen. 2 documenten zijn niet bekeken" in prompt
    # En hij wordt bewaard.
    detail = (await client.get(gesprek)).json()
    assert detail["berichten"][-1]["dekking"] == dekking
    assert detail["berichten"][0]["dekking"] is None


async def test_vraag_over_de_bronnen_gaat_over_het_vorige_antwoord(
    client, fake_ollama, fake_chat, monkeypatch
):
    monkeypatch.setattr(get_settings(), "alles_max_documenten", 4)
    _, gesprek = await _gesprek(client, fake_ollama, 6)
    fake_chat.reikwijdte = "alle_documenten"
    eerste = dict(await _vraag(client, gesprek, "Geef alle rapporten"))
    fake_chat.laatste_berichten = None

    # Ook als het plan zoeken voorstelt: het antwoord komt uit wat bewaard is.
    fake_chat.over_bronnen = True
    fake_chat.reikwijdte = "gericht"
    events = await _vraag(client, gesprek, VRAAG)

    assert [e for e, _ in events] == ["token", "klaar"]
    assert fake_chat.laatste_berichten is None  # het taalmodel schrijft dit antwoord niet
    tekst = _tekst(events)
    assert "“Geef alle rapporten”" in tekst
    assert "4 van de 6 documenten in de kennisbank bekeken" in tekst
    assert "Niet bekeken: 2 documenten" in tekst
    assert "Maak dan een inventarisatie" in tekst
    # Het antwoord verwijst alleen naar [1].
    assert "verwijs ik naar 1 document." in tekst
    assert f"- {eerste['bronnen'][0]['bestandsnaam']}" in tekst

    # Nog een keer vragen gaat over hetzelfde antwoord, niet over het antwoord hierboven.
    assert _tekst(await _vraag(client, gesprek, "Welke waren dat?")) == tekst
    laatste = (await client.get(gesprek)).json()["berichten"][-1]
    assert (laatste["modus"], laatste["dekking"], laatste["bronnen"]) == ("dekking", None, [])


async def test_vraag_over_de_bronnen_zonder_eerder_antwoord_is_een_gewone_vraag(
    client, fake_ollama, fake_chat
):
    _, gesprek = await _gesprek(client, fake_ollama, 1)
    fake_chat.over_bronnen = True
    events = await _vraag(client, gesprek, VRAAG)
    assert "bronnen" in dict(events)


async def test_oud_antwoord_zonder_dekking_verzint_geen_aantallen(client, fake_ollama, fake_chat):
    _, gesprek = await _gesprek(client, fake_ollama, 2)
    await _vraag(client, gesprek, "Wat zegt rapport 1?")
    async with SessionLocal() as s, s.begin():
        await s.execute(update(Bericht).values(dekking=None))
    fake_chat.over_bronnen = True
    tekst = _tekst(await _vraag(client, gesprek, VRAAG))
    assert "niet bewaard hoeveel documenten" in tekst
    assert "Ik verwijs erin naar 1 document." in tekst
    assert "Welke documenten?" not in tekst


def test_documenten_met_dezelfde_naam_tellen_apart():
    bronnen = [
        {"nummer": n, "documentId": str(uuid.uuid4()), "bestandsnaam": "agenda.pdf"}
        for n in (1, 2, 3)
    ]
    tekst = dekking_antwoord("Vraag", "Zie [1][2].", bronnen, None)
    assert "naar 2 documenten" in tekst
    assert tekst.count("- agenda.pdf") == 2
