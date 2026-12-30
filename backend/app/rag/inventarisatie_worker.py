"""Voert inventarisaties uit op de achtergrond (zie app.rag.inventarisatie).

De wachtrij is de tabel inventarisatie_document: een rij per document per inventarisatie. Zijn
alle documenten van een inventarisatie klaar of mislukt, dan worden de vermeldingen
samengevoegd en is hij gereed.
"""

import asyncio
import logging

from pydantic_ai.models import Model
from sqlalchemy import delete, exists, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import Settings
from app.models import (
    Chunk,
    Document,
    DocumentStatus,
    Inventarisatie,
    InventarisatieDocument,
    Vermelding,
)
from app.rag.inventarisatie import Kolom, groepeer, lees_document, naar_json, uit_json
from app.rag.inzichten import Fragment

log = logging.getLogger(__name__)
POLL_SECONDS = 2.0
MAX_POGINGEN = 5
# Bij een rate limit wacht de hele lus: andere documenten lopen er net zo goed tegenaan.
WACHTTIJDEN = (60, 120, 300, 600)

OPEN = (DocumentStatus.wachtrij, DocumentStatus.verwerken)
VERWIJDERD = "Het document is verwijderd voordat het gelezen was."


class Gestopt(Exception):
    """De inventarisatie is verwijderd terwijl een document gelezen werd."""


def _wachttijd(e: Exception, pogingen: int) -> float:
    """Alleen wachten bij een rate limit. Een andere fout ligt aan het document of de sectie;
    dan eerst de andere documenten."""
    if getattr(e, "status_code", None) != 429:
        return 0
    return WACHTTIJDEN[min(pogingen, len(WACHTTIJDEN)) - 1]


async def claim_next(sessionmaker: async_sessionmaker) -> InventarisatieDocument | None:
    async with sessionmaker() as session, session.begin():
        item = await session.scalar(
            select(InventarisatieDocument)
            .join(Inventarisatie, Inventarisatie.id == InventarisatieDocument.inventarisatie_id)
            .outerjoin(Document, Document.id == InventarisatieDocument.document_id)
            .where(InventarisatieDocument.status == DocumentStatus.wachtrij)
            # Wat eerder mislukte komt achteraan, zodat één lastig document de rest niet ophoudt.
            .order_by(
                Inventarisatie.created_at,
                InventarisatieDocument.pogingen,
                Document.aantal_chunks,
                InventarisatieDocument.id,
            )
            .limit(1)
            .with_for_update(skip_locked=True, of=InventarisatieDocument)
        )
        if item:
            item.status = DocumentStatus.verwerken
        return item


async def process(
    item: InventarisatieDocument,
    sessionmaker: async_sessionmaker,
    chatmodel: Model,
    settings: Settings,
) -> float:
    """Leest één document. Geeft hoeveel seconden de worker daarna moet wachten."""

    async def werk_bij(**waarden) -> None:
        async with sessionmaker() as session, session.begin():
            resultaat = await session.execute(
                update(InventarisatieDocument)
                .where(InventarisatieDocument.id == item.id)
                .values(**waarden)
            )
            if not resultaat.rowcount:
                raise Gestopt

    try:
        async with sessionmaker() as session:
            inv = await session.get(Inventarisatie, item.inventarisatie_id)
            chunks = (
                await session.scalars(
                    select(Chunk)
                    .where(Chunk.document_id == item.document_id)
                    .order_by(Chunk.volgnummer)
                )
            ).all()
        if inv is None:
            raise Gestopt
        if not chunks:
            await werk_bij(status=DocumentStatus.fout, foutmelding=VERWIJDERD)
            return 0

        # Een tussenstand telt alleen als hij met dezelfde sectiegrootte is gemaakt.
        sectie_tokens = settings.inventarisatie_sectie_tokens
        eerder = item.tussenstand or {}
        al_gelezen = (
            {int(i): uit_json(v) for i, v in eerder.get("secties", {}).items()}
            if eerder.get("sectie_tokens") == sectie_tokens
            else {}
        )

        async def voortgang(totaal: int, gelezen) -> None:
            await werk_bij(
                secties_totaal=totaal,
                secties_klaar=len(gelezen),
                tussenstand={
                    "sectie_tokens": sectie_tokens,
                    "secties": {str(i): naar_json(v) for i, v in gelezen.items()},
                },
            )

        vermeldingen = await lees_document(
            chatmodel,
            item.bestandsnaam,
            inv.zoekopdracht,
            [Kolom(**k) for k in inv.kolommen],
            [Fragment(c.id, c.tekst, c.kopjes or [], c.pagina) for c in chunks],
            sectie_tokens,
            al_gelezen,
            voortgang,
        )

        async with sessionmaker() as session, session.begin():
            await session.execute(
                delete(Vermelding).where(Vermelding.inventarisatie_document_id == item.id)
            )
            session.add_all(
                Vermelding(
                    inventarisatie_document_id=item.id,
                    volgnummer=n,
                    waarden=v.waarden,
                    citaat=v.citaat,
                    citaat_gevonden=v.citaat_gevonden,
                    pagina=v.pagina,
                )
                for n, v in enumerate(vermeldingen)
            )
            await session.execute(
                update(InventarisatieDocument)
                .where(InventarisatieDocument.id == item.id)
                .values(status=DocumentStatus.gereed, foutmelding=None, tussenstand=None)
            )
        return 0
    except Gestopt:
        log.info("Inventarisatie verwijderd; %s niet verder gelezen", item.bestandsnaam)
        return 0
    except Exception as e:
        log.exception("Inventariseren van %s mislukt", item.bestandsnaam)
        pogingen = item.pogingen + 1
        opnieuw = pogingen < MAX_POGINGEN
        try:
            await werk_bij(
                status=DocumentStatus.wachtrij if opnieuw else DocumentStatus.fout,
                pogingen=pogingen,
                foutmelding=str(e)[:1000],
            )
        except Gestopt:
            return 0
        return _wachttijd(e, pogingen)


async def rond_af(
    sessionmaker: async_sessionmaker, chatmodel: Model, settings: Settings
) -> float | None:
    """Voegt de vermeldingen samen van één inventarisatie waarvan alle documenten gelezen of
    mislukt zijn. Geeft None als er geen was, anders de wachttijd."""
    async with sessionmaker() as session:
        inv = await session.scalar(
            select(Inventarisatie)
            .where(
                Inventarisatie.status == DocumentStatus.verwerken,
                ~exists().where(
                    InventarisatieDocument.inventarisatie_id == Inventarisatie.id,
                    InventarisatieDocument.status.in_(OPEN),
                ),
            )
            .order_by(Inventarisatie.created_at)
            .limit(1)
        )
        if inv is None:
            return None
        rows = (
            await session.execute(
                select(Vermelding.id, Vermelding.waarden)
                .join(InventarisatieDocument)
                .where(InventarisatieDocument.inventarisatie_id == inv.id)
                .order_by(InventarisatieDocument.bestandsnaam, Vermelding.volgnummer)
            )
        ).all()
    namen = {r.id: r.waarden[0] for r in rows}

    foutmelding = None
    try:
        groepen = await groepeer(chatmodel, inv.zoekopdracht, namen)
    except Exception as e:
        log.exception("Samenvoegen van inventarisatie %s mislukt", inv.id)
        pogingen = inv.pogingen + 1
        if pogingen < MAX_POGINGEN:
            async with sessionmaker() as session, session.begin():
                await session.execute(
                    update(Inventarisatie)
                    .where(Inventarisatie.id == inv.id)
                    .values(pogingen=pogingen)
                )
            return _wachttijd(e, pogingen)
        # Liever een lijst met dubbelingen dan geen lijst.
        groepen = await groepeer(None, inv.zoekopdracht, namen)
        foutmelding = (
            "Verschillende schrijfwijzen van dezelfde naam konden niet worden samengevoegd; "
            "er kunnen dubbelingen in de lijst staan."
        )

    async with sessionmaker() as session, session.begin():
        if groepen:
            await session.execute(
                update(Vermelding), [{"id": vid, "groep": g} for vid, g in groepen.items()]
            )
        await session.execute(
            update(Inventarisatie)
            .where(Inventarisatie.id == inv.id)
            .values(status=DocumentStatus.gereed, foutmelding=foutmelding)
        )
    log.info("Inventarisatie %s klaar: %d vermeldingen", inv.id, len(namen))
    return 0


async def requeue_stuck(sessionmaker: async_sessionmaker) -> None:
    """Na een herstart verder met wat nog op 'verwerken' stond."""
    async with sessionmaker() as session, session.begin():
        await session.execute(
            update(InventarisatieDocument)
            .where(InventarisatieDocument.status == DocumentStatus.verwerken)
            .values(status=DocumentStatus.wachtrij)
        )


async def run_worker(
    sessionmaker: async_sessionmaker, chatmodel: Model, settings: Settings
) -> None:
    while True:
        try:
            # Eerst afronden, zodat een lijst niet wacht op een volgende inventarisatie.
            wacht = await rond_af(sessionmaker, chatmodel, settings)
            if wacht is None and (item := await claim_next(sessionmaker)):
                wacht = await process(item, sessionmaker, chatmodel, settings)
            if wacht is not None:
                if wacht:
                    log.warning("Inventarisatie: %d s pauze door een rate limit", wacht)
                    await asyncio.sleep(wacht)
                continue
        except Exception:
            log.exception("Wachtrij voor inventarisaties lezen mislukt")
        await asyncio.sleep(POLL_SECONDS)
