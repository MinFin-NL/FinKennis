"""Hybride zoeken: semantisch (pgvector) en op trefwoorden (Postgres full-text, Nederlands),
samengevoegd met Reciprocal Rank Fusion. Een derde ranglijst komt via de inzichten: een vaag
geformuleerde vraag lijkt vaak meer op een inzicht dan op de letterlijke tekst, en dan tellen
de fragmenten waar dat inzicht op steunt mee.

Daarnaast eerst documenten kiezen (kies_documenten) en daaruit per document fragmenten en
inzichten, zodat het antwoord op meer documenten steunt dan alleen die met de beste treffers."""

import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from pgvector.sqlalchemy import Vector
from sqlalchemy import Text, cast, func, select, text, type_coerce
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EMBED_DIM, Chunk, Document, DocumentStatus, Inzicht

RRF_K = 60

T = TypeVar("T")


@dataclass
class Bron:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    bestandsnaam: str
    pagina: int | None
    kopjes: list[str]
    tekst: str
    score: float

    def as_dict(self, nummer: int) -> dict:
        return {
            "nummer": nummer,
            "chunkId": str(self.chunk_id),
            "documentId": str(self.document_id),
            "bestandsnaam": self.bestandsnaam,
            "pagina": self.pagina,
            "kopjes": self.kopjes,
            "fragment": self.tekst[:400],
        }


def rrf(rankings: list[list[uuid.UUID]], k: int = RRF_K) -> dict[uuid.UUID, float]:
    scores: dict[uuid.UUID, float] = {}
    for ranking in rankings:
        for rang, cid in enumerate(ranking):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rang + 1)
    return scores


async def zoek(
    session: AsyncSession,
    kennisbank_id: uuid.UUID,
    vraag: str,
    vraag_vector: list[float],
    kandidaten: int = 20,
    top_k: int = 6,
) -> list[Bron]:
    # Met een filter op kennisbank kan HNSW te weinig treffers opleveren; pgvector >= 0.8 zoekt
    # dan verder in de index in plaats van een te korte lijst terug te geven.
    await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    semantisch = (
        await session.scalars(
            select(Chunk.id)
            .where(Chunk.kennisbank_id == kennisbank_id)
            .order_by(Chunk.embedding.cosine_distance(vraag_vector))
            .limit(kandidaten)
        )
    ).all()

    tsquery = func.websearch_to_tsquery("dutch", vraag)
    trefwoord = (
        await session.scalars(
            select(Chunk.id)
            .where(Chunk.kennisbank_id == kennisbank_id, Chunk.tsv.op("@@")(tsquery))
            .order_by(func.ts_rank_cd(Chunk.tsv, tsquery).desc())
            .limit(kandidaten)
        )
    ).all()

    via_inzichten = (
        await session.scalars(
            select(Inzicht.chunk_ids)
            .where(Inzicht.kennisbank_id == kennisbank_id)
            .order_by(Inzicht.embedding.cosine_distance(vraag_vector))
            .limit(kandidaten)
        )
    ).all()
    inzichtfragmenten = list(dict.fromkeys(ids[0] for ids in via_inzichten if ids))

    scores = rrf([list(semantisch), list(trefwoord), inzichtfragmenten])
    beste = sorted(scores, key=scores.__getitem__, reverse=True)[:top_k]
    return await _bronnen(session, beste, scores)


async def kies_documenten(
    session: AsyncSession, kennisbank_id: uuid.UUID, vraag_vector: list[float], aantal: int
) -> list[uuid.UUID]:
    """De `aantal` documenten die het best bij de vraag passen, beste eerst. Eerst documenten
    kiezen en dan pas fragmenten en inzichten, zodat bij een kennisbank met honderden
    documenten de vraag bepaalt welke documenten meedoen.

    Drie ranglijsten van alle documenten, samengevoegd met RRF:
    - het beste fragment: een document waarvan één stuk over de vraag gaat;
    - het beste inzicht;
    - het gemiddelde van de inzichten: waar het document als geheel over gaat.
    Dit zoekt exact (zonder HNSW-index), over alle fragmenten en inzichten van de kennisbank.
    Een document zonder inzichten (nog bezig) doet alleen mee via zijn fragmenten."""
    if aantal <= 0:
        return []
    fragment_afstand = func.min(Chunk.embedding.cosine_distance(vraag_vector))
    op_fragment = (
        await session.scalars(
            select(Chunk.document_id)
            .where(Chunk.kennisbank_id == kennisbank_id)
            .group_by(Chunk.document_id)
            .order_by(fragment_afstand)
        )
    ).all()
    inzicht_afstand = func.min(Inzicht.embedding.cosine_distance(vraag_vector))
    op_inzicht = (
        await session.scalars(
            select(Inzicht.document_id)
            .where(Inzicht.kennisbank_id == kennisbank_id)
            .group_by(Inzicht.document_id)
            .order_by(inzicht_afstand)
        )
    ).all()
    gemiddelde = type_coerce(func.avg(Inzicht.embedding), Vector(EMBED_DIM))
    op_geheel = (
        await session.scalars(
            select(Inzicht.document_id)
            .where(Inzicht.kennisbank_id == kennisbank_id)
            .group_by(Inzicht.document_id)
            .order_by(gemiddelde.cosine_distance(vraag_vector))
        )
    ).all()
    scores = rrf([list(op_fragment), list(op_inzicht), list(op_geheel)])
    return sorted(scores, key=scores.__getitem__, reverse=True)[:aantal]


async def aantal_documenten(session: AsyncSession, kennisbank_id: uuid.UUID) -> int:
    """Hoeveel documenten in de kennisbank doorzoekbaar zijn."""
    return await session.scalar(
        select(func.count())
        .select_from(Document)
        .where(Document.kennisbank_id == kennisbank_id, Document.status == DocumentStatus.gereed)
    )


async def zoek_per_document(
    session: AsyncSession,
    documenten: list[uuid.UUID],
    vraag_vector: list[float],
    per_document: int = 2,
) -> list[Bron]:
    """De beste `per_document` fragmenten uit elk van deze documenten (uit kies_documenten),
    per document bij elkaar en in de volgorde van `documenten`.

    Gewoon zoeken geeft de beste fragmenten van de hele kennisbank, en die komen vaak uit één
    document. Om documenten te vergelijken is per document de tekst over het onderwerp nodig."""
    if not documenten or per_document <= 0:
        return []
    afstand = Chunk.embedding.cosine_distance(vraag_vector)
    gerangschikt = (
        select(
            Chunk.id,
            Chunk.document_id,
            afstand.label("afstand"),
            func.row_number().over(partition_by=Chunk.document_id, order_by=afstand).label("rang"),
        )
        .where(Chunk.document_id.in_(documenten))
        .subquery()
    )
    rows = (
        await session.execute(
            select(gerangschikt.c.id, gerangschikt.c.document_id)
            .where(gerangschikt.c.rang <= per_document)
            .order_by(gerangschikt.c.afstand)
        )
    ).all()
    volgorde = {d: n for n, d in enumerate(documenten)}
    gekozen = sorted(rows, key=lambda r: volgorde[r.document_id])
    return await _bronnen(session, [r.id for r in gekozen], {})


async def bronnen_bij(session: AsyncSession, chunk_ids: list[uuid.UUID]) -> list[Bron]:
    """De fragmenten met deze ids, in deze volgorde. Wat niet meer bestaat (document
    verwijderd), valt weg."""
    return await _bronnen(session, chunk_ids, {})


async def _bronnen(
    session: AsyncSession, beste: list[uuid.UUID], scores: dict[uuid.UUID, float]
) -> list[Bron]:
    if not beste:
        return []
    rows = (
        await session.execute(
            select(Chunk, Document.bestandsnaam)
            .join(Document, Document.id == Chunk.document_id)
            .where(Chunk.id.in_(beste))
        )
    ).all()
    per_id = {c.id: (c, naam) for c, naam in rows}
    return [
        Bron(
            chunk_id=cid,
            document_id=per_id[cid][0].document_id,
            bestandsnaam=per_id[cid][1],
            pagina=per_id[cid][0].pagina,
            kopjes=per_id[cid][0].kopjes or [],
            tekst=per_id[cid][0].tekst,
            score=scores.get(cid, 0.0),
        )
        for cid in beste
        if cid in per_id
    ]


@dataclass
class GevondenInzicht:
    thema: str
    soort: str
    belang: int
    tekst: str
    bron: Bron  # het eerste fragment waar het inzicht op steunt


def per_document_bij_elkaar(items: list[T], document: Callable[[T], uuid.UUID]) -> list[T]:
    """Zet items van hetzelfde document bij elkaar, in de volgorde waarin elk document voor
    het eerst voorkomt; binnen een document blijft de volgorde gelijk."""
    rang = {doc: n for n, doc in enumerate(dict.fromkeys(document(i) for i in items))}
    return sorted(items, key=lambda i: rang[document(i)])


# Zoveel telt een stap in belang (1 t/m 3) als kortere cosinusafstand. Licht: het belang beslist
# tussen inzichten die ongeveer even goed bij de vraag passen, maar haalt geen inzicht naar voren
# dat er niet bij past.
BELANG_BONUS = 0.02


def rangschik_inzichten(kandidaten: list[tuple[uuid.UUID, float, int]]) -> list[uuid.UUID]:
    """kandidaten: (id, cosinusafstand tot de vraag, belang). Beste eerst: dichtbij de vraag,
    met een kleine voorsprong voor belangrijke inzichten.

    Eerder telde een ranglijst op alleen belang even zwaar als de gelijkenis. Die lijst hangt
    niet van de vraag af: bij honderden documenten stonden daar steeds dezelfde inzichten
    bovenaan (belang 3, volgnummer 0, en verder de volgorde van hun id), zodat elk antwoord
    voor de helft hetzelfde lijstje kreeg."""
    return [iid for iid, _, _ in sorted(kandidaten, key=lambda k: k[1] - BELANG_BONUS * k[2])]


def beste_per_document(
    geordend: list[uuid.UUID],
    document_van: dict[uuid.UUID, uuid.UUID],
    documenten: list[uuid.UUID],
    per_document: int,
) -> list[uuid.UUID]:
    """Uit `geordend` (beste eerst) de beste `per_document` van elk document, per document bij
    elkaar in de volgorde van `documenten`. Zo krijgt elk gekozen document een plek en vult
    één document met veel inzichten niet alles."""
    telling: Counter[uuid.UUID] = Counter()
    gekozen = []
    for iid in geordend:
        doc = document_van[iid]
        if telling[doc] < per_document:
            gekozen.append(iid)
            telling[doc] += 1
    volgorde = {d: n for n, d in enumerate(documenten)}
    return sorted(gekozen, key=lambda i: volgorde[document_van[i]])


async def zoek_inzichten(
    session: AsyncSession,
    documenten: list[uuid.UUID],
    vraag_vector: list[float],
    per_document: int = 2,
) -> list[GevondenInzicht]:
    """De inzichten die het best bij de vraag passen uit elk van deze documenten (uit
    kies_documenten), zie rangschik_inzichten. Per document bij elkaar, in de volgorde van
    `documenten`, zodat het model verbanden tussen documenten kan zien."""
    if not documenten or per_document <= 0:
        return []
    rows = (
        await session.execute(
            select(
                Inzicht.id,
                Inzicht.document_id,
                Inzicht.embedding.cosine_distance(vraag_vector).label("afstand"),
                Inzicht.belang,
            ).where(Inzicht.document_id.in_(documenten))
        )
    ).all()
    beste = beste_per_document(
        rangschik_inzichten([(r.id, r.afstand, r.belang) for r in rows]),
        {r.id: r.document_id for r in rows},
        documenten,
        per_document,
    )
    if not beste:
        return []

    inzichten = {
        i.id: i for i in await session.scalars(select(Inzicht).where(Inzicht.id.in_(beste)))
    }
    eerste = {iid: inzichten[iid].chunk_ids[0] for iid in beste if inzichten[iid].chunk_ids}
    bronnen = {b.chunk_id: b for b in await _bronnen(session, list(set(eerste.values())), {})}
    return [
        GevondenInzicht(
            thema=inzichten[iid].thema,
            soort=inzichten[iid].soort,
            belang=inzichten[iid].belang,
            tekst=inzichten[iid].tekst,
            bron=bronnen[cid],
        )
        for iid, cid in eerste.items()
        if cid in bronnen
    ]


@dataclass
class Treffer:
    document_id: uuid.UUID
    bestandsnaam: str
    fragmenten: int  # in zoveel fragmenten van het document komt de term voor


def _als_woordgroep(term: str):
    """De term als woordgroep, met de Nederlandse stemming. Woorden van vijf letters of meer
    passen ook als begin van een woord: de stemmer maakt van 'jaarrapportage' 'jaarrapportag',
    maar laat 'jaarrapportages' staan. Korte woorden ('rijk', 'JBR') blijven exact, anders
    telt 'rijk' ook 'Rijkswaterstaat'."""
    woordgroep = cast(func.phraseto_tsquery("dutch", term), Text)
    return cast(func.regexp_replace(woordgroep, "'([^']{5,})'", "'\\1':*", "g"), TSQUERY)


def _term_query(termen: list[str]):
    """Eén tsquery die past als een van de termen (elk als woordgroep) in de tekst staat."""
    queries = [_als_woordgroep(t) for t in termen]
    query = queries[0]
    for q in queries[1:]:
        query = query.op("||")(q)
    return query


async def tel_term(session: AsyncSession, kennisbank_id: uuid.UUID, term: str) -> list[Treffer]:
    """In welke documenten de term voorkomt, en in hoeveel fragmenten: exact, over de tekst
    van alle documenten, met de Nederlandse stemming (dus ook meervoud en verbuigingen).

    Zoeken geeft het model maar een paar documenten; wie dan vraagt in hoeveel documenten iets
    staat, krijgt een telling van wat toevallig gevonden is. Dit telt in de database."""
    aantal = func.count().label("aantal")
    rows = (
        await session.execute(
            select(Chunk.document_id, Document.bestandsnaam, aantal)
            .join(Document, Document.id == Chunk.document_id)
            .where(Chunk.kennisbank_id == kennisbank_id, Chunk.tsv.op("@@")(_term_query([term])))
            .group_by(Chunk.document_id, Document.bestandsnaam)
            .order_by(aantal.desc(), Document.bestandsnaam)
        )
    ).all()
    return [Treffer(r.document_id, r.bestandsnaam, r.aantal) for r in rows]


async def term_fragmenten(
    session: AsyncSession, documenten: list[uuid.UUID], termen: list[str], per_document: int
) -> list[Bron]:
    """De `per_document` fragmenten per document waarin de termen het sterkst voorkomen."""
    if not documenten or not termen or per_document <= 0:
        return []
    query = _term_query(termen)
    rang = func.row_number().over(
        partition_by=Chunk.document_id, order_by=func.ts_rank_cd(Chunk.tsv, query).desc()
    )
    gerangschikt = (
        select(Chunk.id, rang.label("rang"))
        .where(Chunk.document_id.in_(documenten), Chunk.tsv.op("@@")(query))
        .subquery()
    )
    ids = (
        await session.scalars(
            select(gerangschikt.c.id)
            .where(gerangschikt.c.rang <= per_document)
            .order_by(gerangschikt.c.rang)
        )
    ).all()
    return await _bronnen(session, list(ids), {})
