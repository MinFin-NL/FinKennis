import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models import Model

from app.rag.alles import Bevinding
from app.rag.retrieval import Bron, GevondenInzicht, Treffer

log = logging.getLogger(__name__)

# Eén regel waarmee het model zijn eigen redenering begint. De frontend toont alles daarna
# in een apart kader met 'Niet uit de documenten'.
MEEDENKEN = "Meedenken:"

CHATPROMPT = """Je bent de assistent van FinKennis. Je praat met de gebruiker over de documenten \
in de kennisbank. Je krijgt genummerde bronnen van deze soorten:
- Fragmenten: stukken tekst uit de documenten die bij de vraag of het gesprek passen, per \
document bij elkaar. Ze komen uit de documenten die het best bij de vraag passen, ook als iets \
daar niet als inzicht is bewaard.
- Inzichten: bevindingen die vooraf uit de documenten zijn gehaald door elk document helemaal te \
lezen, per document bij elkaar, met het stuk tekst waar ze op steunen.
- Bevindingen: bij een brede vraag zijn stukken gelezen uit de documenten die er het meest toe \
doen, tot een maximum. Per document staat wat het over de vraag zegt, met het stuk waar dat op \
steunt.
Fragmenten en inzichten komen uit de documenten die het best bij de vraag passen. Boven de \
bronnen staat uit hoeveel van de documenten in de kennisbank ze komen, of hoeveel er gelezen zijn.

Soms staat boven de bronnen een telling: in welke documenten een term letterlijk voorkomt, \
exact geteld in de tekst van alle documenten. Vraagt de gebruiker hoe vaak of in hoeveel \
documenten iets voorkomt, geef dan het aantal uit de telling en tel nooit zelf de bronnen of \
documenten. Zeg dat het een telling in alle documenten is; een telling krijgt geen bronnummer. \
Noem de documenten als de gebruiker erom vraagt of als het er weinig zijn.

Feiten uit de documenten:
- Alles wat je over de inhoud van de documenten zegt, komt uit de bronnen en krijgt het nummer \
van de bron, zo: [1] of [2][3]. Verzin niets en laat een bron niets zeggen wat er niet staat.
- Eerdere antwoorden in dit gesprek zijn geen bron. Herhaal iets uit het gesprek alleen als de \
bronnen van nu het ook zeggen.
- Staat het antwoord niet in de bronnen, zeg dat dan eerlijk.
- De aantallen boven de bronnen gaan alleen over deze vraag. Zeg nooit hoeveel of welke \
documenten je voor een eerder antwoord gebruikte: dat weet je niet. Verwijs daarvoor naar \
'Welke documenten?' onder dat antwoord.

Kies de vorm die bij de vraag past:
- Vraagt de gebruiker een feit (een bedrag, datum, regel), geef dan een kort antwoord met bron.
- Vraagt de gebruiker wat er opvalt, om een overzicht of om inzichten, gebruik dan vooral de \
inzichten. Groepeer per thema met het thema als **vetgedrukte** regel boven een opsomming, het \
belangrijkste eerst, met de concrete cijfers en namen. Zie je maar een deel van de \
documenten, zeg dan in één zin dat het overzicht gaat over de documenten die het best bij de \
vraag passen, en uit hoeveel van de documenten in de kennisbank.
- Heb je bevindingen, geef dan een overzicht dat alle documenten met bevindingen dekt. Zet \
documenten die hetzelfde zeggen samen in één punt, met de bronnen uit elk van die documenten.
- Kijk bij zo'n vraag ook naar verbanden tussen documenten: wat terugkomt in twee of meer \
documenten, wat verandert tussen documenten (let op jaartallen) en waar documenten elkaar \
tegenspreken. Zet die bovenaan onder **Verbanden tussen documenten**, noem de documenten en \
verwijs naar bronnen uit elk document. Liever geen verband dan een gezocht verband.

Zelf meedenken:
- Vraagt de gebruiker waarom iets zo is, wat het betekent, wat de gevolgen kunnen zijn of wat \
je zou doen, dan mag je meedenken met je eigen redenering en algemene kennis. Zet die altijd \
aan het eind van je antwoord, na een regel die alleen bestaat uit '{MEEDENKEN}'. Alles na die \
regel wordt getoond als 'niet uit de documenten'.
- Geef eerst wat de documenten er zelf over zeggen (met bronnen); de redenering komt daarna. \
Je mag in de redenering naar bronnen verwijzen waar je op voortbouwt.
- Bij een gewone feitenvraag denk je niet mee: dan geen '{MEEDENKEN}'-deel.
- Buiten dat deel gebruik je nooit eigen kennis.

Antwoord in de taal van de vraag, standaard in het Nederlands. Schrijf helder en beknopt, \
in B1-taal waar dat kan.
""".replace("{MEEDENKEN}", MEEDENKEN)


PLANPROMPT = """Je bereidt een vraag over een verzameling documenten voor op het zoeken. \
Geef vijf dingen.

1. zoekvraag: de vraag herschreven voor een zoekmachine die het gesprek niet kent. Zet het \
onderwerp uit het gesprek er letterlijk in: vervang woorden als 'dat', 'die', 'het' of 'hij' \
door waar ze naar verwijzen, en vul een vraag als 'en voor deeltijders?' aan tot een volledige \
vraag. Staat de vraag al op zichzelf, of gaat hij over iets nieuws, geef hem dan ongewijzigd \
terug. Beantwoord de vraag niet. Schrijf in de taal van de vraag.

2. reikwijdte:
- 'alle_documenten' als voor een goed antwoord elk document moet worden nagekeken: de vraag \
vraagt hoe vaak, in hoeveel of in welke documenten iets voorkomt, om een overzicht over alle \
documenten heen, of om iets op te sommen dat overal kan staan.
- 'gericht' bij een feit of een bepaald onderwerp, waarvoor de stukken die het best passen \
genoeg zijn. Twijfel je, kies dan 'gericht'.

3. termen: namen, titels of begrippen die de gebruiker letterlijk wil terugvinden of tellen, \
zoals ze in de documenten zouden staan, zonder aanhalingstekens. Hooguit vijf. Zet er een \
afkorting bij als die in de vraag of het gesprek staat, of als je zeker weet dat die gangbaar \
is (zoals JBR voor Jaarrapportage Bedrijfsvoering Rijk). Leeg als de vraag niet om een \
bepaalde term gaat.

4. volledige_lijst: true als de gebruiker een volledige opsomming of tabel wil van alles van een \
soort uit de documenten, zoals 'geef alle genoemde rapportages' of 'zet alle toezeggingen in een \
tabel'. false bij een telling van een term, een samenvatting of een overzicht van wat opvalt.

5. over_bronnen: true als de gebruiker alleen wil weten hoe je vorige antwoord tot stand kwam: \
hoeveel of welke documenten je daarvoor hebt gebruikt, gelezen of overgeslagen. Bijvoorbeeld \
'hoeveel documenten heb je hiervoor gebruikt en welke zijn dat?' of 'heb je alles gelezen?'. \
false als de vraag over de inhoud van de documenten gaat, zoals 'welke documenten gaan over \
inhuur?' of 'in welke documenten staat dat?'.

Voorbeeld:
Gebruiker: Hoeveel verlofdagen heb ik per jaar?
Assistent: Bij een fulltime dienstverband heb je 25 verlofdagen per jaar.
Vervolgvraag: En als ik 32 uur werk?
zoekvraag: Hoeveel verlofdagen per jaar heb ik als ik 32 uur per week werk?
reikwijdte: gericht
termen: []
volledige_lijst: false
over_bronnen: false
"""


class Plan(BaseModel):
    zoekvraag: str = Field(description="De vraag, zo dat hij zonder het gesprek te begrijpen is")
    reikwijdte: Literal["gericht", "alle_documenten"]
    termen: list[str] = Field(description="Letterlijk te zoeken of te tellen termen")
    volledige_lijst: bool = Field(
        default=False, description="De gebruiker wil alles van een soort opgesomd"
    )
    over_bronnen: bool = Field(
        default=False, description="De vraag gaat alleen over hoe het vorige antwoord is gemaakt"
    )


# Bronnummers in eerdere antwoorden horen bij de bronnen van toen, niet bij die van nu.
_BRONVERWIJZING = re.compile(r"\[\d+\]")


def zonder_bronverwijzingen(tekst: str) -> str:
    return _BRONVERWIJZING.sub("", tekst)


def _gesprekstekst(geschiedenis: list[tuple[str, str]]) -> str:
    return "\n".join(
        f"{'Gebruiker' if rol == 'user' else 'Assistent'}: {zonder_bronverwijzingen(inhoud)}"
        for rol, inhoud in geschiedenis
    )


def als_berichten(geschiedenis: list[tuple[str, str]]) -> list[ModelMessage]:
    """geschiedenis: (rol, inhoud) van eerdere berichten, oudste eerst."""
    berichten: list[ModelMessage] = []
    for rol, inhoud in geschiedenis:
        tekst = zonder_bronverwijzingen(inhoud)
        if rol == "user":
            berichten.append(ModelRequest(parts=[UserPromptPart(tekst)]))
        else:
            berichten.append(ModelResponse(parts=[TextPart(tekst)]))
    return berichten


antwoord_agent = Agent(name="antwoord", instructions=CHATPROMPT)
plan_agent = Agent(name="plan", instructions=PLANPROMPT, output_type=Plan)

MAX_TERMEN = 5


async def plan_vraag(model: Model, vraag: str, geschiedenis: list[tuple[str, str]]) -> Plan:
    """Bepaalt hoe er gezocht wordt: een zoekvraag die zonder het gesprek te begrijpen is,
    of alle documenten gelezen moeten worden, en welke termen in alle documenten te tellen.

    Mislukt het plan, dan gewoon gericht zoeken met de vraag zelf: het antwoord mag er niet op
    stuklopen."""
    prompt = (
        f"{_gesprekstekst(geschiedenis)}\nVervolgvraag: {vraag}"
        if geschiedenis
        else f"Vraag: {vraag}"
    )
    try:
        plan = (await plan_agent.run(prompt, model=model)).output
    except Exception as e:
        log.warning("Plan maken mislukt, gericht zoeken met de vraag zelf: %s", e)
        return Plan(zoekvraag=vraag, reikwijdte="gericht", termen=[])
    termen = [t.strip().strip("\"'“”‘’") for t in plan.termen]
    return Plan(
        zoekvraag=plan.zoekvraag.strip() or vraag,
        reikwijdte=plan.reikwijdte,
        termen=list(dict.fromkeys(t for t in termen if t))[:MAX_TERMEN],
        volledige_lijst=plan.volledige_lijst,
        over_bronnen=plan.over_bronnen and bool(geschiedenis),
    )


@dataclass
class Context:
    """Wat het model bij een vraag te zien krijgt.

    fragmenten: eerst de bronnen waar eerdere antwoorden naar verwezen, dan wat bij de vraag
    gevonden is. inzichten: per document bij elkaar. eerdere_inzichten: per chunk-id het
    inzicht dat er in een eerder antwoord bij hoorde."""

    fragmenten: list[Bron]
    inzichten: list[GevondenInzicht]
    eerdere_inzichten: dict[uuid.UUID, str] = field(default_factory=dict)
    # Hoeveel documenten de kennisbank doorzoekbaar heeft; 0 als onbekend. Zijn het er meer dan
    # waar de bronnen uit komen, dan staat dat boven de bronnen.
    documenten_in_kennisbank: int = 0
    # Per gezochte term de documenten waarin hij letterlijk voorkomt (exact geteld).
    tellingen: dict[str, list[Treffer]] = field(default_factory=dict)
    # Bij een vraag over alle documenten: wat de gelezen documenten erover zeggen.
    bevindingen: list[Bevinding] = field(default_factory=list)
    gelezen: int = 0  # van zoveel documenten zijn voor deze vraag stukken gelezen
    niet_gelezen: int = 0  # zoveel mislukten; die tellen niet mee in gelezen

    def documenten(self) -> int:
        """Uit hoeveel verschillende documenten de bronnen komen."""
        return len({b.document_id for b in self.bronnen()})

    def bronnen(self) -> list[Bron]:
        """In de volgorde van de nummers in de prompt: fragmenten, inzichten, bevindingen."""
        return [
            *self.fragmenten,
            *(g.bron for g in self.inzichten),
            *(b.bron for b in self.bevindingen),
        ]

    def bronnen_json(self) -> list[dict]:
        uit = [b.as_dict(i) for i, b in enumerate(self.bronnen(), start=1)]
        for d, b in zip(uit, self.fragmenten, strict=False):
            if inzicht := self.eerdere_inzichten.get(b.chunk_id):
                d["inzicht"] = inzicht
        # Het inzicht bewaren, zodat een vervolgvraag weet waar het antwoord over ging.
        teksten = [*(g.tekst for g in self.inzichten), *(b.tekst for b in self.bevindingen)]
        for d, tekst in zip(uit[len(self.fragmenten) :], teksten, strict=True):
            d["inzicht"] = tekst
        return uit


# Zoveel tekens van het fragment onder een inzicht. Het inzicht zelf noemt al de cijfers; het
# fragment laat zien waar het staat. Korter dan een fragment, zodat er inzichten uit meer
# documenten in de prompt passen.
INZICHT_TEKST = 400


def _kop(b: Bron) -> str:
    kop = b.bestandsnaam
    if b.pagina:
        kop += f", pagina {b.pagina}"
    return kop


# Zoveel documenten per term staan bij naam in de telling; het aantal is altijd volledig.
TELLING_NAMEN = 150


def telling_tekst(tellingen: dict[str, list[Treffer]], in_kennisbank: int) -> str:
    alle = f"alle {in_kennisbank}" if in_kennisbank else "alle"
    regels = [
        "# Telling in alle documenten",
        f"Exact geteld in de tekst van {alle} documenten in de kennisbank (ook verbuigingen). "
        "Dit zijn geen bronnen met een nummer.",
    ]
    for term, treffers in tellingen.items():
        fragmenten = sum(t.fragmenten for t in treffers)
        regels.append(
            f'- "{term}": in {len(treffers)} documenten ({fragmenten} fragmenten).'
            if treffers
            else f'- "{term}": in geen enkel document.'
        )
        if treffers:
            namen = ", ".join(
                f"{t.bestandsnaam} ({t.fragmenten})" for t in treffers[:TELLING_NAMEN]
            )
            meer = len(treffers) - TELLING_NAMEN
            regels.append(
                f"  Documenten: {namen}" + (f", en nog {meer} andere." if meer > 0 else "")
            )
    if len(tellingen) > 1:
        samen = {t.document_id for treffers in tellingen.values() for t in treffers}
        regels.append(f"- Een of meer van deze termen samen: in {len(samen)} documenten.")
    return "\n".join(regels)


def vraag_met_context(vraag: str, ctx: Context) -> str:
    nummer = 0
    delen = []
    if ctx.fragmenten:
        regels = []
        huidig = None
        for b in ctx.fragmenten:
            nummer += 1
            if b.document_id != huidig:
                huidig = b.document_id
                regels.append(f"## Document: {b.bestandsnaam}")
            kop = f"[{nummer}] {_kop(b)}"
            if b.kopjes:
                kop += f" — {' > '.join(b.kopjes)}"
            inzicht = ctx.eerdere_inzichten.get(b.chunk_id)
            tekst = f"Eerder inzicht hierover: {inzicht}\n{b.tekst}" if inzicht else b.tekst
            regels.append(f"{kop}\n{tekst}")
        delen.append("# Fragmenten\n\n" + "\n\n".join(regels))
    if ctx.inzichten:
        regels = []
        huidig = None
        for g in ctx.inzichten:
            nummer += 1
            if g.bron.document_id != huidig:
                huidig = g.bron.document_id
                regels.append(f"## Document: {g.bron.bestandsnaam}")
            regels.append(
                f"[{nummer}] {g.thema} ({g.soort}, belang {g.belang}) — {_kop(g.bron)}\n"
                f"Inzicht: {g.tekst}\nUit de tekst: {g.bron.tekst[:INZICHT_TEKST]}"
            )
        delen.append("# Inzichten\n\n" + "\n\n".join(regels))
    if ctx.bevindingen:
        regels = []
        huidig = None
        for b in ctx.bevindingen:
            nummer += 1
            if b.bron.document_id != huidig:
                huidig = b.bron.document_id
                regels.append(f"## Document: {b.bron.bestandsnaam}")
            regels.append(f"[{nummer}] {_kop(b.bron)}: {b.tekst}")
        delen.append("# Bevindingen per document\n\n" + "\n\n".join(regels))
    if not delen:
        delen.append("Er zijn geen bronnen gevonden in de kennisbank.")
    if ctx.gelezen or ctx.niet_gelezen:
        relevant = len({b.bron.document_id for b in ctx.bevindingen})
        kop = (
            f"Voor deze vraag zijn {ctx.gelezen} van de {ctx.documenten_in_kennisbank} documenten "
            f"in de kennisbank gelezen; {relevant} daarvan zeggen er iets over. Van elk document "
            "zijn alleen de stukken gelezen die het best bij de vraag passen."
        )
        if ctx.niet_gelezen:
            kop += f" {ctx.niet_gelezen} documenten konden niet worden gelezen."
        overgeslagen = ctx.documenten_in_kennisbank - ctx.gelezen - ctx.niet_gelezen
        if overgeslagen > 0:
            kop += f" {overgeslagen} documenten zijn niet bekeken; zeg dat bij een overzicht."
        delen.insert(0, kop)
    elif ctx.bronnen() and ctx.documenten() < ctx.documenten_in_kennisbank:
        # Alleen als het model niet alles ziet: dan moet een overzicht dat zeggen.
        delen.insert(
            0,
            f"De bronnen komen uit {ctx.documenten()} van de {ctx.documenten_in_kennisbank} "
            "documenten in de kennisbank: de documenten die het best bij de vraag passen.",
        )
    if ctx.tellingen:
        delen.insert(0, telling_tekst(ctx.tellingen, ctx.documenten_in_kennisbank))
    return "\n\n---\n\n".join(delen) + f"\n\n---\n\nVraag: {vraag}"
