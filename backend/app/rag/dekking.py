"""De dekking van een antwoord in de chat: welke documenten bekeken zijn en welke niet.

Die wordt bij het antwoord bewaard. Vraagt iemand 'welke documenten heb je gebruikt?', dan
maakt de code het antwoord uit die gegevens. Het taalmodel kan dat niet: het krijgt bij elke
vraag nieuwe bronnen en weet niet meer hoe een eerder antwoord tot stand kwam. Het noemde dan
de bronnen van de nieuwe vraag.
"""

import re
import uuid

from app.models import Document, DocumentStatus

BRONNUMMER = re.compile(r"\[(\d+)\]")


def maak_dekking(
    documenten: list[Document],
    bekeken: set[uuid.UUID],
    mislukt: set[uuid.UUID],
    alle_documenten: bool,
) -> dict:
    """Verdeelt alle documenten van de kennisbank; elk document staat in precies één lijst.

    bekeken: het taalmodel zag er stukken uit. mislukt: dat had gemoeten, maar lukte niet."""
    dekking: dict = {
        "alleDocumenten": alle_documenten,
        "bekeken": [],
        "mislukt": [],
        "overgeslagen": [],
        "nietVerwerkt": [],
    }
    for d in sorted(documenten, key=lambda d: d.bestandsnaam.lower()):
        if d.id in mislukt:
            soort = "mislukt"
        elif d.id in bekeken:
            soort = "bekeken"
        elif d.status == DocumentStatus.gereed:
            soort = "overgeslagen"
        else:
            soort = "nietVerwerkt"
        dekking[soort].append(d.bestandsnaam)
    return dekking


def _documenten(aantal: int) -> str:
    return "1 document" if aantal == 1 else f"{aantal} documenten"


def _lijst(kop: str, namen: list[str]) -> str:
    return "\n".join([f"**{kop}**", *(f"- {n}" for n in namen)])


def dekking_antwoord(vraag: str, inhoud: str, bronnen: list[dict], dekking: dict | None) -> str:
    """Het antwoord op 'welke documenten heb je gebruikt?', over het antwoord `inhoud` op
    `vraag`. Zonder dekking (een antwoord van voor die bewaard werd) alleen wat zeker is."""
    vraag = " ".join(vraag.split())
    kort = vraag[:120] + ("…" if len(vraag) > 120 else "")
    nummers = {int(n) for n in BRONNUMMER.findall(inhoud)}
    # Op document, niet op naam: twee documenten kunnen hetzelfde heten.
    genoemd = {b["documentId"]: b["bestandsnaam"] for b in bronnen if b.get("nummer") in nummers}
    namen = sorted(genoemd.values(), key=str.lower)
    delen = [f"Dit gaat over mijn antwoord op je vraag “{kort}”."]

    if dekking is None:
        delen.append(
            "Bij dat antwoord is niet bewaard hoeveel documenten ik heb bekeken. "
            f"Ik verwijs erin naar {_documenten(len(namen))}."
        )
    else:
        bekeken, mislukt = dekking["bekeken"], dekking["mislukt"]
        overgeslagen, niet_verwerkt = dekking["overgeslagen"], dekking["nietVerwerkt"]
        totaal = len(bekeken) + len(mislukt) + len(overgeslagen) + len(niet_verwerkt)
        zinnen = [
            f"Ik heb {len(bekeken)} van de {_documenten(totaal)} in de kennisbank bekeken. "
            "Van elk document zag ik alleen de stukken die het best bij de vraag passen, niet de "
            "hele tekst.",
            f"In het antwoord verwijs ik naar {_documenten(len(namen))}.",
        ]
        if mislukt:
            zinnen.append(f"Het lezen van {_documenten(len(mislukt))} is mislukt.")
        if overgeslagen:
            zinnen.append(f"Niet bekeken: {_documenten(len(overgeslagen))}.")
        if niet_verwerkt:
            zinnen.append(
                f"Niet doorzoekbaar, omdat het verwerken niet klaar of mislukt was: "
                f"{_documenten(len(niet_verwerkt))}."
            )
        delen.append(" ".join(zinnen))

    if namen:
        delen.append(_lijst("Documenten waar het antwoord naar verwijst", namen))
    if dekking is not None:
        if dekking["mislukt"]:
            delen.append(_lijst("Lezen mislukt", dekking["mislukt"]))
        delen.append(
            "De volledige lijst, ook van wat ik niet heb bekeken, staat onder dat antwoord bij "
            "‘Welke documenten?’."
        )
    delen.append(
        "Wil je dat elk document helemaal gelezen wordt? Maak dan een inventarisatie, op het "
        "tabblad Inventarisaties."
    )
    return "\n\n".join(delen)
