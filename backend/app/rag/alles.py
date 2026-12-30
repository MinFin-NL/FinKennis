"""Vragen over alle documenten: map-reduce.

Gewoon zoeken geeft het model de stukken uit een handvol documenten. Vraagt iemand in hoeveel
documenten iets voorkomt, of om een overzicht over alles, dan telt of vat het model alleen
samen wat het toevallig te zien kreeg. Daarom bij zo'n vraag:

1. Verzamelen: elk document dat ertoe kan doen (waar een gezochte term in staat, en verder de
   documenten die het best bij de vraag passen, tot een maximum), met per document de stukken
   die het best bij de vraag passen en zijn belangrijkste inzichten.
2. Lezen (map): in groepjes van documenten vraagt het model per document wat het over de vraag
   zegt, met de nummers van de stukken waar dat op steunt. Een document dat er niets over zegt,
   valt af.
3. Antwoorden (reduce): het antwoord wordt gemaakt uit de bevindingen van alle gelezen
   documenten (zie app.rag.generation).

Een bevinding zonder geldig stuk vervalt: wat niet te herleiden is, gebruiken we niet.
"""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.models import Model
from sqlalchemy.ext.asyncio import AsyncSession

from app.rag.chunking import BenaderdeTokenizer
from app.rag.retrieval import (
    Bron,
    kies_documenten,
    term_fragmenten,
    zoek_inzichten,
    zoek_per_document,
)

log = logging.getLogger(__name__)

LEESPROMPT = """Je krijgt een vraag en een aantal documenten. Per document staan genummerde \
stukken: tekst uit het document die het best bij de vraag past, en inzichten die eerder uit het \
hele document zijn gehaald. Geef voor elk document wat het over de vraag zegt.

Regels:
- relevant is false als het document niets over de vraag zegt; geef dan geen bevindingen. Komt \
een gezochte term alleen voor zonder dat er iets over gezegd wordt (bijvoorbeeld in een \
agenda of verwijzing), dan is het document wel relevant: zeg dan precies dat.
- Anders een tot drie bevindingen, elk in een of twee zinnen, concreet, met de cijfers, namen en \
jaartallen uit de tekst, en de nummers van de stukken waar ze op steunen.
- Gebruik alleen wat in de stukken staat. Verzin niets.
- Beantwoord de vraag niet als geheel; dat gebeurt later, met de bevindingen uit alle \
documenten.
- Schrijf in de taal van de vraag.
"""


class LeesBevinding(BaseModel):
    tekst: str = Field(description="Wat het document over de vraag zegt, in een of twee zinnen")
    stukken: list[int] = Field(description="Nummers van de stukken waar dit op steunt")


class DocumentUitkomst(BaseModel):
    document: int = Field(description="Het nummer van het document")
    relevant: bool
    bevindingen: list[LeesBevinding]


class Uitkomsten(BaseModel):
    documenten: list[DocumentUitkomst]


lees_agent = Agent(name="lezen", instructions=LEESPROMPT, output_type=Uitkomsten)


@dataclass
class Stuk:
    tekst: str  # wat het model te zien krijgt
    bron: Bron  # waar het naar verwijst


@dataclass
class TeLezen:
    document_id: uuid.UUID
    bestandsnaam: str
    stukken: list[Stuk] = field(default_factory=list)


@dataclass
class Bevinding:
    tekst: str
    bron: Bron  # het eerste stuk waar de bevinding op steunt


async def verzamel(
    session: AsyncSession,
    kennisbank_id: uuid.UUID,
    vraag_vector: list[float],
    term_documenten: list[uuid.UUID],
    termen: list[str],
    maximum: int,
    fragmenten_per_document: int,
    inzichten_per_document: int,
    tekens_per_fragment: int,
) -> list[TeLezen]:
    """De documenten om te lezen, met hun stukken. Eerst de documenten waar een term in staat
    (die moeten allemaal mee, anders klopt een overzicht niet), dan die het best bij de vraag
    passen, samen hooguit `maximum`."""
    passend = await kies_documenten(session, kennisbank_id, vraag_vector, maximum)
    documenten = list(dict.fromkeys([*term_documenten, *passend]))[:maximum]
    if not documenten:
        return []

    # Per document eerst de stukken waar de term in staat, dan wat het best bij de vraag past.
    fragmenten = [
        *await term_fragmenten(session, documenten, termen, fragmenten_per_document),
        *await zoek_per_document(session, documenten, vraag_vector, fragmenten_per_document),
    ]
    inzichten = await zoek_inzichten(session, documenten, vraag_vector, inzichten_per_document)

    per_document: dict[uuid.UUID, TeLezen] = {}
    gezien: dict[uuid.UUID, set[uuid.UUID]] = {}
    for b in fragmenten:
        doc = per_document.setdefault(b.document_id, TeLezen(b.document_id, b.bestandsnaam))
        ids = gezien.setdefault(b.document_id, set())
        if b.chunk_id in ids or len(ids) >= fragmenten_per_document:
            continue
        ids.add(b.chunk_id)
        doc.stukken.append(Stuk(_fragmenttekst(b, tekens_per_fragment), b))
    for g in inzichten:
        doc = per_document.setdefault(
            g.bron.document_id, TeLezen(g.bron.document_id, g.bron.bestandsnaam)
        )
        doc.stukken.append(Stuk(f"Inzicht uit het hele document ({g.thema}): {g.tekst}", g.bron))
    return [per_document[d] for d in documenten if d in per_document]


def _fragmenttekst(b: Bron, tekens: int) -> str:
    kop = f"pagina {b.pagina}" if b.pagina else ""
    if b.kopjes:
        kop += (" — " if kop else "") + " > ".join(b.kopjes)
    tekst = b.tekst if len(b.tekst) <= tekens else b.tekst[:tekens] + "…"
    return f"({kop}) {tekst}" if kop else tekst


_tokenizer = BenaderdeTokenizer()


def groepen(documenten: list[TeLezen], max_tokens: int) -> list[list[TeLezen]]:
    """Documenten op volgorde in groepjes van hooguit max_tokens (een te groot document gaat
    alleen), zodat één leesaanroep niet te groot wordt."""
    uit: list[list[TeLezen]] = []
    huidig: list[TeLezen] = []
    tokens = 0
    for d in documenten:
        n = sum(_tokenizer.count_tokens(s.tekst) for s in d.stukken)
        if huidig and tokens + n > max_tokens:
            uit.append(huidig)
            huidig, tokens = [], 0
        huidig.append(d)
        tokens += n
    if huidig:
        uit.append(huidig)
    return uit


def _groepstekst(vraag: str, groep: list[TeLezen]) -> str:
    delen = [f"Vraag: {vraag}"]
    for i, d in enumerate(groep, start=1):
        regels = [f"## Document {i}: {d.bestandsnaam}"]
        regels += [f"[{n}] {s.tekst}" for n, s in enumerate(d.stukken, start=1)]
        delen.append("\n\n".join(regels))
    return "\n\n".join(delen)


def _bevindingen(groep: list[TeLezen], uitkomsten: Uitkomsten) -> dict[uuid.UUID, list[Bevinding]]:
    uit: dict[uuid.UUID, list[Bevinding]] = {}
    for u in uitkomsten.documenten:
        if not u.relevant or not 1 <= u.document <= len(groep):
            continue
        doc = groep[u.document - 1]
        for b in u.bevindingen[:3]:
            stukken = [doc.stukken[n - 1] for n in b.stukken if 1 <= n <= len(doc.stukken)]
            if stukken and b.tekst.strip():
                uit.setdefault(doc.document_id, []).append(
                    Bevinding(b.tekst.strip(), stukken[0].bron)
                )
    return uit


class Lezer:
    """Leest alle documenten, een paar groepjes tegelijk. `lees()` geeft na elk groepje door
    hoeveel documenten er gelezen zijn; daarna staan de bevindingen in `bevindingen`, per
    document in de volgorde van de documenten.

    Mislukt een groepje, dan gaat de rest door en worden de documenten daaruit aan het eind nog
    een keer gelezen, elk apart: zo houdt één lastig document de andere niet tegen. Wat dan nog
    mislukt, staat in `mislukt` en telt niet als gelezen. Mislukt meteen alles, dan ligt het niet
    aan de documenten en gaat de laatste fout door."""

    def __init__(
        self,
        model: Model,
        vraag: str,
        documenten: list[TeLezen],
        max_tokens: int,
        gelijktijdig: int,
    ):
        self.model = model
        self.vraag = vraag
        self.documenten = documenten
        self.groepen = groepen(documenten, max_tokens)
        self.gelijktijdig = gelijktijdig
        self.mislukt: set[uuid.UUID] = set()
        self._gevonden: dict[uuid.UUID, list[Bevinding]] = {}
        self._fout: Exception | None = None

    @property
    def niet_gelezen(self) -> int:
        return len(self.mislukt)

    @property
    def bevindingen(self) -> list[Bevinding]:
        return [b for d in self.documenten for b in self._gevonden.get(d.document_id, [])]

    @property
    def relevante_documenten(self) -> int:
        return len(self._gevonden)

    async def _lees(self, groep: list[TeLezen], slot: asyncio.Semaphore) -> tuple[int, bool]:
        """Leest een groepje; geeft hoeveel documenten het had en of het gelukt is."""
        ids = {d.document_id for d in groep}
        try:
            async with slot:
                resultaat = await lees_agent.run(_groepstekst(self.vraag, groep), model=self.model)
            self._gevonden.update(_bevindingen(groep, resultaat.output))
            self.mislukt -= ids
            return len(groep), True
        except Exception as e:
            log.warning("Lezen van %d documenten mislukt: %s", len(groep), e)
            self.mislukt |= ids
            self._fout = e
            return len(groep), False

    async def lees(self) -> AsyncIterator[int]:
        gelezen = 0
        async for aantal, gelukt in self._ronde(self.groepen):
            if gelukt:  # wat mislukte, komt in de tweede ronde nog een keer
                gelezen += aantal
                yield gelezen
        if not self.mislukt:
            return
        if len(self.mislukt) == len(self.documenten) and self._fout:
            raise self._fout
        opnieuw = [[d] for d in self.documenten if d.document_id in self.mislukt]
        async for aantal, _ in self._ronde(opnieuw):
            gelezen += aantal
            yield gelezen

    async def _ronde(self, groepen: list[list[TeLezen]]) -> AsyncIterator[tuple[int, bool]]:
        slot = asyncio.Semaphore(self.gelijktijdig)
        taken = [asyncio.create_task(self._lees(g, slot)) for g in groepen]
        try:
            for klaar in asyncio.as_completed(taken):
                yield await klaar
        finally:
            # Breekt de gebruiker af, dan hoeven de andere groepjes niet meer.
            for t in taken:
                t.cancel()
