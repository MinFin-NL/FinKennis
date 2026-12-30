import json
import logging
import uuid
from typing import Annotated

import openai
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.models import Model
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import Session, ToegankelijkeKennisbank, ToegankelijkGesprek, weergavenaam
from app.auth import CurrentUser, User
from app.config import Settings, get_settings
from app.db import SessionLocal
from app.llm import EmbedClient, EmbedError
from app.models import (
    Bericht,
    Document,
    DocumentStatus,
    Gesprek,
    Inventarisatie,
    Kennisbank,
)
from app.rag.alles import Lezer, verzamel
from app.rag.dekking import BRONNUMMER, dekking_antwoord, maak_dekking
from app.rag.embedding import embed_query
from app.rag.generation import (
    Context,
    als_berichten,
    antwoord_agent,
    plan_vraag,
    vraag_met_context,
)
from app.rag.inventarisatie_chat import Lijstvraag, eerder_genoemd, laad_rijen
from app.rag.inventarisatie_chat import antwoord_agent as lijst_agent
from app.rag.retrieval import (
    Bron,
    aantal_documenten,
    bronnen_bij,
    kies_documenten,
    per_document_bij_elkaar,
    tel_term,
    zoek,
    zoek_inzichten,
    zoek_per_document,
)
from app.schemas import BerichtIn, GesprekDetail, GesprekIn, GesprekOut

log = logging.getLogger(__name__)

kb_router = APIRouter(prefix="/kennisbanken/{kennisbank_id}/gesprekken", tags=["Gesprekken"])
router = APIRouter(prefix="/gesprekken", tags=["Gesprekken"])

NIEUW_GESPREK = "Nieuw gesprek"


def _out(gesprek: Gesprek, user: User, schema=GesprekOut):
    return schema.model_validate(gesprek).model_copy(
        update={"eigen": gesprek.owner_sub == user.sub}
    )


@kb_router.get("", response_model=list[GesprekOut])
async def lijst(
    kb: ToegankelijkeKennisbank,
    user: CurrentUser,
    session: Session,
    inventarisatie_id: Annotated[uuid.UUID | None, Query(alias="inventarisatieId")] = None,
):
    """Alle gesprekken over de documenten in de kennisbank, of met `inventarisatieId` die over
    die inventarisatie. In een gedeelde kennisbank zijn dat ook de gesprekken van de andere
    leden."""
    gesprekken = await session.scalars(
        select(Gesprek)
        .where(
            Gesprek.kennisbank_id == kb.id,
            # Zonder id wordt dit IS NULL: alleen gesprekken over de documenten.
            Gesprek.inventarisatie_id == inventarisatie_id,
        )
        .order_by(Gesprek.created_at.desc())
    )
    return [_out(g, user) for g in gesprekken]


@kb_router.post("", response_model=GesprekOut, status_code=status.HTTP_201_CREATED)
async def maak(
    body: GesprekIn,
    kb: ToegankelijkeKennisbank,
    user: CurrentUser,
    session: Session,
    response: Response,
):
    if body.inventarisatie_id:
        inv = await session.get(Inventarisatie, body.inventarisatie_id)
        if inv is None or inv.kennisbank_id != kb.id:
            raise HTTPException(404, "Inventarisatie niet gevonden.")
    gesprek = Gesprek(
        kennisbank_id=kb.id,
        inventarisatie_id=body.inventarisatie_id,
        owner_sub=user.sub,
        owner_naam=weergavenaam(user),
        titel=body.titel or NIEUW_GESPREK,
    )
    session.add(gesprek)
    await session.commit()
    await session.refresh(gesprek)
    response.headers["Location"] = f"/api/v1/gesprekken/{gesprek.id}"
    return _out(gesprek, user)


@router.get("/{gesprek_id}", response_model=GesprekDetail)
async def lees(gesprek: ToegankelijkGesprek, user: CurrentUser, session: Session):
    detail = await session.scalar(
        select(Gesprek).where(Gesprek.id == gesprek.id).options(selectinload(Gesprek.berichten))
    )
    return _out(detail, user, GesprekDetail)


@router.delete("/{gesprek_id}", status_code=status.HTTP_204_NO_CONTENT)
async def verwijder(gesprek: ToegankelijkGesprek, user: CurrentUser, session: Session):
    """Wie het gesprek begon of de eigenaar van de kennisbank mag het verwijderen."""
    if gesprek.owner_sub != user.sub:
        eigenaar = await session.scalar(
            select(Kennisbank.owner_sub).where(Kennisbank.id == gesprek.kennisbank_id)
        )
        if eigenaar != user.sub:
            raise HTTPException(
                403, "Alleen wie het gesprek begon of de eigenaar van de kennisbank mag dit."
            )
    await session.delete(gesprek)
    await session.commit()


def _eerdere_bronnen(eerdere: list[Bericht], maximum: int) -> tuple[list[uuid.UUID], dict]:
    """De fragmenten waar eerdere antwoorden naar verwezen, nieuwste antwoord eerst, en per
    fragment het inzicht dat er toen bij hoorde. Alleen geciteerde bronnen: daar ging het
    antwoord over."""
    ids: list[uuid.UUID] = []
    inzichten: dict[uuid.UUID, str] = {}
    for b in eerdere:  # nieuwste eerst
        if b.rol != "assistant":
            continue
        geciteerd = {int(n) for n in BRONNUMMER.findall(b.inhoud)}
        for bron in b.bronnen or []:
            if bron.get("nummer") not in geciteerd:
                continue
            cid = uuid.UUID(bron["chunkId"])
            if cid not in ids:
                ids.append(cid)
            if bron.get("inzicht"):
                inzichten.setdefault(cid, bron["inzicht"])
    return ids[:maximum], inzichten


# Een antwoord over de bronnen van een eerder antwoord; het heeft zelf geen dekking.
MODUS_DEKKING = "dekking"


async def _antwoord_over_bronnen(gesprek_id: uuid.UUID, vraag_id: uuid.UUID) -> str | None:
    """Welke documenten het laatste inhoudelijke antwoord gebruikte, uit wat daarbij bewaard is.
    None als er nog geen antwoord is."""
    async with SessionLocal() as s:
        berichten = (
            await s.scalars(
                select(Bericht)
                .where(Bericht.gesprek_id == gesprek_id, Bericht.id != vraag_id)
                .order_by(Bericht.created_at)
            )
        ).all()
    vraag, laatste = "", None
    for b in berichten:
        if b.rol == "user":
            vraag = b.inhoud
        elif b.modus != MODUS_DEKKING:
            laatste = (vraag, b)
    if laatste is None:
        return None
    vraag, b = laatste
    return dekking_antwoord(vraag, b.inhoud, b.bronnen or [], b.dekking)


def _samen(eerder: list[Bron], nieuw: list[Bron], maximum: int) -> list[Bron]:
    gezien: set[uuid.UUID] = set()
    uit = []
    for b in [*eerder, *nieuw]:
        if b.chunk_id not in gezien:
            gezien.add(b.chunk_id)
            uit.append(b)
    return uit[:maximum]


async def _gerichte_context(
    s: AsyncSession,
    kennisbank_id: uuid.UUID,
    zoekvraag: str,
    vector: list[float],
    eerdere_ids: list[uuid.UUID],
) -> Context:
    """Bronnen voor een gerichte vraag: de beste treffers, per document de best passende tekst
    en inzichten uit de documenten die het best bij de vraag passen."""
    settings = get_settings()
    documenten = await kies_documenten(
        s, kennisbank_id, vector, max(settings.chat_documenten, settings.inzichten_documenten)
    )
    gevonden = await zoek(
        s,
        kennisbank_id,
        zoekvraag,
        vector,
        settings.retrieval_candidates,
        settings.retrieval_top_k,
    )
    per_document = await zoek_per_document(
        s, documenten[: settings.chat_documenten], vector, settings.chat_per_document
    )
    # Eerst wat het vorige antwoord gebruikte, dan de beste treffers, dan de rest per
    # document; daarna per document bij elkaar, zodat ze te vergelijken zijn.
    fragmenten = per_document_bij_elkaar(
        _samen(
            await bronnen_bij(s, eerdere_ids),
            [*gevonden, *per_document],
            settings.chat_max_fragmenten,
        ),
        lambda b: b.document_id,
    )
    inzichten = await zoek_inzichten(
        s,
        documenten[: settings.inzichten_documenten],
        vector,
        settings.inzichten_per_document_in_antwoord,
    )
    return Context(fragmenten, inzichten)


TE_DRUK = (
    "Het taalmodel is op dit moment te druk (te veel vragen tegelijk). "
    "Probeer het over een minuut opnieuw."
)


def _te_druk(e: Exception) -> bool:
    """Een rate limit (429), van het chatmodel of van de embeddings. De SDK heeft dan al een
    paar keer opnieuw geprobeerd."""
    if getattr(e, "status_code", None) == 429:  # ModelHTTPError / ModelRateLimitError
        return True
    return isinstance(e.__cause__, openai.RateLimitError)  # EmbedError


def _foutmelding(e: Exception) -> str:
    return TE_DRUK if _te_druk(e) else f"Het taalmodel gaf een fout: {e}"


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# Een vraag of antwoord over de lijst van een inventarisatie; een bron is dan een rij.
MODUS_INVENTARISATIE = "inventarisatie"


async def _antwoord_over_lijst(
    chatmodel: Model,
    settings: Settings,
    inventarisatie_id: uuid.UUID,
    gesprek_id: uuid.UUID,
    vraag: str,
    eerdere: list[Bericht],
):
    """De events van een antwoord uit de rijen van een inventarisatie (app.rag.inventarisatie_chat).
    `voortgang` telt hier rijen, en `dekking` ook."""
    geschiedenis = [(b.rol, b.inhoud) for b in reversed(eerdere)]
    vorige = next((b for b in eerdere if b.rol == "assistant"), None)
    antwoord: list[str] = []
    try:
        async with SessionLocal() as s:
            inv = await s.get(Inventarisatie, inventarisatie_id)
            rijen = await laad_rijen(s, inventarisatie_id)
        lijstvraag = Lijstvraag(
            model=chatmodel,
            titel=inv.titel,
            zoekopdracht=inv.zoekopdracht,
            kolommen=[k["naam"] for k in inv.kolommen],
            rijen=rijen,
            vraag=vraag,
            geschiedenis=geschiedenis,
            eerder=eerder_genoemd(vorige.bronnen, vorige.inhoud, rijen) if vorige else [],
            max_tokens=settings.inventarisatie_chat_tokens,
            deel_tokens=settings.inventarisatie_deel_tokens,
            gelijktijdig=settings.inventarisatie_chat_gelijktijdig,
        )
        async for bekeken in lijstvraag.kies():
            yield _sse("voortgang", {"gelezen": bekeken, "totaal": len(rijen)})
        bronnen = [r.als_bron() for r in lijstvraag.getoond]
        dekking = lijstvraag.dekking()
        yield _sse("bronnen", bronnen)
        yield _sse("dekking", dekking)
        async with lijst_agent.run_stream(
            lijstvraag.prompt(), message_history=als_berichten(geschiedenis), model=chatmodel
        ) as resultaat:
            async for token in resultaat.stream_text(delta=True, debounce_by=None):
                antwoord.append(token)
                yield _sse("token", token)
    except AgentRunError as e:
        log.warning("Fout van het taalmodel: %s", e)
        yield _sse("fout", {"detail": _foutmelding(e)})
        return
    except Exception:
        log.exception("Antwoord over een inventarisatie mislukt")
        yield _sse("fout", {"detail": "Er ging iets mis bij het maken van het antwoord."})
        return

    inhoud = "".join(antwoord)
    # Alleen de genoemde rijen bewaren: anders gaat bij elk antwoord de halve lijst mee.
    genoemd = {int(n) for n in BRONNUMMER.findall(inhoud)}
    async with SessionLocal() as s:
        bericht = Bericht(
            gesprek_id=gesprek_id,
            rol="assistant",
            modus=MODUS_INVENTARISATIE,
            inhoud=inhoud,
            bronnen=[b for b in bronnen if b["nummer"] in genoemd],
            dekking=dekking,
        )
        s.add(bericht)
        await s.commit()
        yield _sse("klaar", {"berichtId": str(bericht.id)})


@router.post(
    "/{gesprek_id}/berichten",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def stel_vraag(
    body: BerichtIn,
    gesprek: ToegankelijkGesprek,
    user: CurrentUser,
    session: Session,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
):
    """Stelt een vraag en streamt het antwoord als server-sent events:
    `bronnen` (de gevonden fragmenten), dan `token` per stukje tekst, en tot slot `klaar`
    of `fout`. Bij een vraag over alle documenten komt daarvoor `voortgang` (gelezen, totaal)
    na elk groepje gelezen documenten. Vraagt iemand om een volledige lijst, dan komt eerst
    `inventarisatie` (vraag): die lijst kan beter als inventarisatie (zie app.rag.inventarisatie).
    Na `bronnen` komt `dekking`: welke documenten bekeken zijn en welke niet. Vraagt iemand welke
    documenten het vorige antwoord gebruikte, dan komt het antwoord uit die bewaarde dekking.

    Er is één manier van vragen. De assistent krijgt steeds drie dingen: de bronnen waar
    eerdere antwoorden naar verwezen (zodat je kunt doorpraten), de fragmenten die bij de vraag
    gevonden worden, en de inzichten die vooraf uit de hele documenten zijn gehaald (voor wat
    er opvalt, ook over documenten heen). Fragmenten per document en inzichten komen uit de
    documenten die het best bij de vraag passen (kies_documenten). Feiten krijgen een bron;
    meedenken staat apart.

    Vraagt iemand in hoeveel documenten iets staat of om een overzicht over alles, dan leest de
    assistent eerst stukken uit meer documenten, tot een maximum (map-reduce, zie
    app.rag.alles), en komt een telling van de gezochte termen in alle documenten mee.

    Hoort het gesprek bij een inventarisatie, dan komt het antwoord uit de rijen van die lijst en
    niet uit de documenten (zie app.rag.inventarisatie_chat)."""
    embedder: EmbedClient = request.app.state.embedder
    chatmodel: Model = request.app.state.chatmodel
    vraag = body.inhoud.strip()
    inventarisatie_id = gesprek.inventarisatie_id
    if inventarisatie_id:
        inv = await session.get(Inventarisatie, inventarisatie_id)
        if inv.status != DocumentStatus.gereed:
            raise HTTPException(409, "De inventarisatie loopt nog. Stel je vraag als hij klaar is.")

    eerdere = (
        await session.scalars(
            select(Bericht)
            .where(Bericht.gesprek_id == gesprek.id)
            .order_by(Bericht.created_at.desc())
            .limit(settings.history_messages)
        )
    ).all()
    geschiedenis = [(b.rol, b.inhoud) for b in reversed(eerdere)]

    modus = MODUS_INVENTARISATIE if inventarisatie_id else "chat"
    vraagbericht = Bericht(
        gesprek_id=gesprek.id,
        rol="user",
        auteur_naam=weergavenaam(user),
        modus=modus,
        inhoud=vraag,
        bronnen=[],
    )
    session.add(vraagbericht)
    if gesprek.titel == NIEUW_GESPREK:
        gesprek.titel = vraag[:80] + ("…" if len(vraag) > 80 else "")
    await session.commit()

    gesprek_id, kennisbank_id, vraag_id = gesprek.id, gesprek.kennisbank_id, vraagbericht.id

    async def stream():
        antwoord: list[str] = []
        bronnen_json: list[dict] = []
        dekking: dict | None = None
        try:
            # Een vervolgvraag ('en voor deeltijders?') vindt zelf weinig; zoek daarom met een
            # versie die het onderwerp uit het gesprek meeneemt. Het plan zegt ook of alle
            # documenten gelezen moeten worden, en welke termen in alle documenten te tellen.
            plan = await plan_vraag(chatmodel, vraag, geschiedenis)
            if plan.over_bronnen and (tekst := await _antwoord_over_bronnen(gesprek_id, vraag_id)):
                yield _sse("token", tekst)
                async with SessionLocal() as s:
                    bericht = Bericht(
                        gesprek_id=gesprek_id, rol="assistant", modus=MODUS_DEKKING, inhoud=tekst
                    )
                    s.add(bericht)
                    await s.commit()
                yield _sse("klaar", {"berichtId": str(bericht.id)})
                return
            if plan.volledige_lijst:
                # De chat ziet per document maar een paar stukken; zo'n lijst is nooit volledig.
                # Liefst de vraag zelf: daar staan de gewenste kolommen letterlijk in.
                yield _sse("inventarisatie", {"vraag": plan.zoekvraag if geschiedenis else vraag})
            vector = await embed_query(embedder, plan.zoekvraag)
            ids, eerdere_inzichten = _eerdere_bronnen(eerdere, settings.chat_eerdere_bronnen)
            # Een volledige lijst hoort bij een inventarisatie (hierboven voorgesteld); dan is een
            # snel antwoord uit de beste bronnen genoeg.
            alles = (
                plan.reikwijdte == "alle_documenten"
                and not plan.volledige_lijst
                and settings.alles_max_documenten > 0
            )
            async with SessionLocal() as s:
                in_kennisbank = await aantal_documenten(s, kennisbank_id)
                documenten = (
                    await s.scalars(select(Document).where(Document.kennisbank_id == kennisbank_id))
                ).all()
                tellingen = {t: await tel_term(s, kennisbank_id, t) for t in plan.termen}
                if alles:
                    te_lezen = await verzamel(
                        s,
                        kennisbank_id,
                        vector,
                        [t.document_id for treffers in tellingen.values() for t in treffers],
                        plan.termen,
                        settings.alles_max_documenten,
                        settings.alles_fragmenten_per_document,
                        settings.alles_inzichten_per_document,
                        settings.alles_tekens_per_fragment,
                    )
                    eerder = await bronnen_bij(s, ids)
                else:
                    ctx = await _gerichte_context(s, kennisbank_id, plan.zoekvraag, vector, ids)
                    ctx.eerdere_inzichten = eerdere_inzichten
                    ctx.documenten_in_kennisbank = in_kennisbank
                    bekeken, mislukt = set(), set()

            if alles:
                # Map: elk document lezen. Dat duurt even; de voortgang gaat mee naar de gebruiker.
                lezer = Lezer(
                    chatmodel,
                    plan.zoekvraag,
                    te_lezen,
                    settings.alles_tokens_per_aanroep,
                    settings.alles_gelijktijdig,
                )
                yield _sse("voortgang", {"gelezen": 0, "totaal": len(te_lezen)})
                async for gelezen in lezer.lees():
                    yield _sse("voortgang", {"gelezen": gelezen, "totaal": len(te_lezen)})
                ctx = Context(
                    eerder,
                    [],
                    eerdere_inzichten,
                    in_kennisbank,
                    bevindingen=lezer.bevindingen,
                    gelezen=len(te_lezen) - lezer.niet_gelezen,
                    niet_gelezen=lezer.niet_gelezen,
                )
                bekeken, mislukt = {d.document_id for d in te_lezen}, lezer.mislukt
            ctx.tellingen = tellingen
            bronnen_json = ctx.bronnen_json()
            yield _sse("bronnen", bronnen_json)
            bekeken = bekeken | {b.document_id for b in ctx.bronnen()}
            dekking = maak_dekking(documenten, bekeken, mislukt, alles)
            yield _sse("dekking", dekking)

            async with antwoord_agent.run_stream(
                vraag_met_context(vraag, ctx),
                message_history=als_berichten(geschiedenis),
                model=chatmodel,
            ) as resultaat:
                async for token in resultaat.stream_text(delta=True, debounce_by=None):
                    antwoord.append(token)
                    yield _sse("token", token)
        except (AgentRunError, EmbedError) as e:
            log.warning("Fout van het taalmodel: %s", e)
            yield _sse("fout", {"detail": _foutmelding(e)})
            return
        except Exception:
            log.exception("Antwoord genereren mislukt")
            yield _sse("fout", {"detail": "Er ging iets mis bij het maken van het antwoord."})
            return

        async with SessionLocal() as s:
            bericht = Bericht(
                gesprek_id=gesprek_id,
                rol="assistant",
                modus=modus,
                inhoud="".join(antwoord),
                bronnen=bronnen_json,
                dekking=dekking,
            )
            s.add(bericht)
            await s.commit()
            yield _sse("klaar", {"berichtId": str(bericht.id)})

    return StreamingResponse(
        _antwoord_over_lijst(chatmodel, settings, inventarisatie_id, gesprek_id, vraag, eerdere)
        if inventarisatie_id
        else stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
