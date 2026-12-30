import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic_ai.exceptions import AgentRunError
from sqlalchemy import func, select, update

from app.api.deps import Session, ToegankelijkeKennisbank, weergavenaam
from app.auth import CurrentUser
from app.models import (
    Document,
    DocumentStatus,
    Inventarisatie,
    InventarisatieDocument,
    Vermelding,
)
from app.rag.inventarisatie import OnbruikbaarPlan, maak_plan, rijwaarden
from app.schemas import (
    InventarisatieDetail,
    InventarisatieDocumentOut,
    InventarisatieIn,
    InventarisatieOut,
    InventarisatieRij,
    VermeldingOut,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/kennisbanken/{kennisbank_id}/inventarisaties", tags=["Inventarisaties"])

NOG_NIET_VERWERKT = "Het document was nog niet verwerkt toen de inventarisatie begon."
NIET_LEESBAAR = "Het document kon bij het uploaden niet worden verwerkt."


async def _inventarisatie(
    inventarisatie_id: uuid.UUID, kb: ToegankelijkeKennisbank, session: Session
) -> Inventarisatie:
    inv = await session.scalar(
        select(Inventarisatie).where(
            Inventarisatie.id == inventarisatie_id, Inventarisatie.kennisbank_id == kb.id
        )
    )
    if inv is None:
        raise HTTPException(404, "Inventarisatie niet gevonden.")
    return inv


DezeInventarisatie = Annotated[Inventarisatie, Depends(_inventarisatie)]


async def _out(session, inventarisaties: list[Inventarisatie], sub: str) -> list[InventarisatieOut]:
    """Met de dekking erbij, geteld in de database."""
    d = InventarisatieDocument
    rows = await session.execute(
        select(
            d.inventarisatie_id,
            func.count().label("documenten_totaal"),
            func.count().filter(d.status == DocumentStatus.gereed).label("documenten_gelezen"),
            func.count().filter(d.status == DocumentStatus.fout).label("documenten_mislukt"),
        )
        .where(d.inventarisatie_id.in_([i.id for i in inventarisaties]))
        .group_by(d.inventarisatie_id)
    )
    dekking = {r.inventarisatie_id: r._asdict() for r in rows}
    return [
        InventarisatieOut.model_validate(i).model_copy(
            update={
                **{k: v for k, v in dekking.get(i.id, {}).items() if k != "inventarisatie_id"},
                "eigen": i.owner_sub == sub,
            }
        )
        for i in inventarisaties
    ]


@router.get("", response_model=list[InventarisatieOut])
async def lijst(kb: ToegankelijkeKennisbank, user: CurrentUser, session: Session):
    inventarisaties = await session.scalars(
        select(Inventarisatie)
        .where(Inventarisatie.kennisbank_id == kb.id)
        .order_by(Inventarisatie.created_at.desc())
    )
    return await _out(session, list(inventarisaties), user.sub)


@router.post("", response_model=InventarisatieOut, status_code=status.HTTP_202_ACCEPTED)
async def maak(
    body: InventarisatieIn,
    kb: ToegankelijkeKennisbank,
    user: CurrentUser,
    session: Session,
    request: Request,
    response: Response,
):
    """Start een volledige lijst uit alle documenten. Het taalmodel bepaalt eerst de kolommen;
    daarna leest de worker elk document helemaal. Volg de voortgang via GET.

    Alle documenten van dit moment tellen mee in de dekking, ook die niet te lezen zijn."""
    documenten = (
        await session.scalars(
            select(Document).where(Document.kennisbank_id == kb.id).order_by(Document.bestandsnaam)
        )
    ).all()
    if not any(d.status == DocumentStatus.gereed for d in documenten):
        raise HTTPException(409, "Er zijn nog geen verwerkte documenten in deze kennisbank.")

    vraag = body.vraag.strip()
    try:
        plan = await maak_plan(request.app.state.chatmodel, vraag)
    except OnbruikbaarPlan as e:
        raise HTTPException(422, str(e)) from e
    except AgentRunError as e:
        log.warning("Plan voor inventarisatie mislukt: %s", e)
        raise HTTPException(
            503, "Het taalmodel is nu niet bereikbaar of te druk. Probeer het zo opnieuw."
        ) from e

    inv = Inventarisatie(
        kennisbank_id=kb.id,
        owner_sub=user.sub,
        owner_naam=weergavenaam(user),
        vraag=vraag,
        titel=plan.titel,
        zoekopdracht=plan.zoekopdracht,
        kolommen=[k.model_dump() for k in plan.kolommen],
        status=DocumentStatus.verwerken,
    )
    session.add(inv)
    await session.flush()
    for d in documenten:
        leesbaar = d.status == DocumentStatus.gereed
        session.add(
            InventarisatieDocument(
                inventarisatie_id=inv.id,
                document_id=d.id,
                bestandsnaam=d.bestandsnaam,
                status=DocumentStatus.wachtrij if leesbaar else DocumentStatus.fout,
                foutmelding=None
                if leesbaar
                else NIET_LEESBAAR
                if d.status == DocumentStatus.fout
                else NOG_NIET_VERWERKT,
            )
        )
    await session.commit()
    await session.refresh(inv)
    response.headers["Location"] = f"/api/v1/kennisbanken/{kb.id}/inventarisaties/{inv.id}"
    return (await _out(session, [inv], user.sub))[0]


@router.get("/{inventarisatie_id}", response_model=InventarisatieDetail)
async def lees(inv: DezeInventarisatie, user: CurrentUser, session: Session):
    """De dekking per document en, als hij gereed is, de lijst: een rij per uniek item, met
    alle vermeldingen waar die op steunt."""
    documenten = (
        await session.scalars(
            select(InventarisatieDocument)
            .where(InventarisatieDocument.inventarisatie_id == inv.id)
            .order_by(InventarisatieDocument.bestandsnaam)
        )
    ).all()
    vermeldingen = (
        await session.execute(
            select(Vermelding, InventarisatieDocument.bestandsnaam)
            .join(InventarisatieDocument)
            .where(InventarisatieDocument.inventarisatie_id == inv.id)
            .order_by(Vermelding.groep, InventarisatieDocument.bestandsnaam, Vermelding.volgnummer)
        )
    ).all()

    aantal: dict[uuid.UUID, int] = {}
    groepen: dict[int, list[VermeldingOut]] = {}
    for v, bestandsnaam in vermeldingen:
        aantal[v.inventarisatie_document_id] = aantal.get(v.inventarisatie_document_id, 0) + 1
        if inv.status == DocumentStatus.gereed and v.groep is not None:
            groepen.setdefault(v.groep, []).append(
                VermeldingOut(
                    bestandsnaam=bestandsnaam,
                    pagina=v.pagina,
                    waarden=v.waarden,
                    citaat=v.citaat,
                    citaat_gevonden=v.citaat_gevonden,
                )
            )

    basis = (await _out(session, [inv], user.sub))[0]
    return InventarisatieDetail(
        **basis.model_dump(),
        documenten=[
            InventarisatieDocumentOut.model_validate(d).model_copy(
                update={"aantal_vermeldingen": aantal.get(d.id, 0)}
            )
            for d in documenten
        ],
        rijen=[
            InventarisatieRij(waarden=rijwaarden([v.waarden for v in g]), vermeldingen=g)
            for g in groepen.values()
        ],
    )


@router.post(
    "/{inventarisatie_id}/opnieuw",
    response_model=InventarisatieOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def lees_mislukte_opnieuw(inv: DezeInventarisatie, user: CurrentUser, session: Session):
    """Leest de mislukte documenten opnieuw. Wat al gelezen is, blijft staan."""
    if inv.status != DocumentStatus.gereed:
        raise HTTPException(409, "De inventarisatie loopt nog.")
    resultaat = await session.execute(
        update(InventarisatieDocument)
        .where(
            InventarisatieDocument.inventarisatie_id == inv.id,
            InventarisatieDocument.status == DocumentStatus.fout,
            InventarisatieDocument.document_id.in_(
                select(Document.id).where(Document.status == DocumentStatus.gereed)
            ),
        )
        .values(status=DocumentStatus.wachtrij, pogingen=0, foutmelding=None)
    )
    if not resultaat.rowcount:
        raise HTTPException(409, "Er zijn geen mislukte documenten die nu wel te lezen zijn.")
    inv.status = DocumentStatus.verwerken
    inv.pogingen = 0
    inv.foutmelding = None
    await session.commit()
    await session.refresh(inv)
    return (await _out(session, [inv], user.sub))[0]


@router.delete("/{inventarisatie_id}", status_code=status.HTTP_204_NO_CONTENT)
async def verwijder(
    inv: DezeInventarisatie, kb: ToegankelijkeKennisbank, user: CurrentUser, session: Session
):
    """Verwijdert de lijst; loopt hij nog, dan stopt het lezen. Alleen wie hem startte of de
    eigenaar van de kennisbank mag dit."""
    if user.sub not in (inv.owner_sub, kb.owner_sub):
        raise HTTPException(
            403, "Alleen wie de inventarisatie startte of de eigenaar van de kennisbank mag dit."
        )
    await session.delete(inv)
    await session.commit()
