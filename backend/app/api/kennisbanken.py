from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import delete, func, select

from app.api.deps import (
    EigenKennisbank,
    Session,
    ToegankelijkeKennisbank,
    is_lid,
    weergavenaam,
)
from app.auth import CurrentUser, User
from app.models import Document, DocumentStatus, Kennisbank, KennisbankLid, KennisbankVolgorde
from app.schemas import (
    InzichtenStatus,
    KennisbankIn,
    KennisbankOut,
    KennisbankPatch,
    LidIn,
    LidOut,
    VolgordeIn,
)
from app.storage import verwijder_bestanden

router = APIRouter(prefix="/kennisbanken", tags=["Kennisbanken"])


def _aantal_documenten():
    return (
        select(func.count())
        .select_from(Document)
        .where(Document.kennisbank_id == Kennisbank.id)
        .scalar_subquery()
    )


def _aantal_leden():
    return (
        select(func.count())
        .select_from(KennisbankLid)
        .where(KennisbankLid.kennisbank_id == Kennisbank.id)
        .scalar_subquery()
    )


async def _lees_out(session: Session, kb: Kennisbank, user: User) -> KennisbankOut:
    documenten, leden = (
        await session.execute(
            select(_aantal_documenten(), _aantal_leden()).where(Kennisbank.id == kb.id)
        )
    ).one()
    return _out(kb, user, documenten, leden)


def _out(kb: Kennisbank, user: User, documenten: int, leden: int) -> KennisbankOut:
    return KennisbankOut.model_validate(kb).model_copy(
        update={
            "aantal_documenten": documenten,
            "aantal_leden": leden,
            "eigen": kb.owner_sub == user.sub,
        }
    )


@router.get("", response_model=list[KennisbankOut])
async def lijst(user: CurrentUser, session: Session):
    """De eigen kennisbanken en die met de gebruiker gedeeld zijn, in de volgorde die de
    gebruiker koos. Wat nog geen plek heeft (nieuw, of net gedeeld), staat bovenaan, nieuwste
    eerst."""
    rows = (
        await session.execute(
            select(Kennisbank, _aantal_documenten(), _aantal_leden())
            .outerjoin(
                KennisbankVolgorde,
                (KennisbankVolgorde.kennisbank_id == Kennisbank.id)
                & (KennisbankVolgorde.sub == user.sub),
            )
            .where(is_lid(user.sub))
            .order_by(KennisbankVolgorde.positie.asc().nulls_first(), Kennisbank.created_at.desc())
        )
    ).all()
    return [_out(kb, user, d, n) for kb, d, n in rows]


@router.put("/volgorde", status_code=status.HTTP_204_NO_CONTENT)
async def zet_volgorde(body: VolgordeIn, user: CurrentUser, session: Session):
    """Legt de volgorde van de kennisbanken in de zijbalk vast, alleen voor deze gebruiker.
    Kennisbanken die de gebruiker niet (meer) ziet, worden overgeslagen."""
    zichtbaar = set(await session.scalars(select(Kennisbank.id).where(is_lid(user.sub))))
    ids = [i for i in dict.fromkeys(body.ids) if i in zichtbaar]
    await session.execute(delete(KennisbankVolgorde).where(KennisbankVolgorde.sub == user.sub))
    session.add_all(
        KennisbankVolgorde(sub=user.sub, kennisbank_id=i, positie=n) for n, i in enumerate(ids)
    )
    await session.commit()


@router.post("", response_model=KennisbankOut, status_code=status.HTTP_201_CREATED)
async def maak(body: KennisbankIn, user: CurrentUser, session: Session, response: Response):
    kb = Kennisbank(
        owner_sub=user.sub,
        owner_naam=weergavenaam(user),
        naam=body.naam,
        omschrijving=body.omschrijving,
    )
    session.add(kb)
    await session.commit()
    await session.refresh(kb)
    response.headers["Location"] = f"/api/v1/kennisbanken/{kb.id}"
    return _out(kb, user, 0, 0)


@router.get("/{kennisbank_id}", response_model=KennisbankOut)
async def lees(kb: ToegankelijkeKennisbank, user: CurrentUser, session: Session):
    return await _lees_out(session, kb, user)


@router.get("/{kennisbank_id}/inzichtenstatus", response_model=InzichtenStatus)
async def inzichtenstatus(kb: ToegankelijkeKennisbank, session: Session):
    """Hoe ver de inzichten van deze kennisbank zijn, zodat de chat kan zeggen of de modus
    Inzichten al iets oplevert."""
    docs = (
        await session.execute(
            select(
                Document.inzichten_status,
                Document.aantal_inzichten,
                Document.inzichten_secties_klaar,
                Document.inzichten_secties_totaal,
            ).where(Document.kennisbank_id == kb.id, Document.status == DocumentStatus.gereed)
        )
    ).all()
    onderweg = [d for d in docs if d[0] in (DocumentStatus.wachtrij, DocumentStatus.verwerken)]
    return InzichtenStatus(
        aantal_inzichten=sum(d[1] for d in docs),
        documenten_klaar=sum(d[0] == DocumentStatus.gereed for d in docs),
        documenten_onderweg=len(onderweg),
        documenten_mislukt=sum(d[0] == DocumentStatus.fout for d in docs),
        secties_klaar=sum(d[2] for d in onderweg),
        secties_totaal=sum(d[3] for d in onderweg),
    )


@router.patch("/{kennisbank_id}", response_model=KennisbankOut)
async def wijzig(body: KennisbankPatch, kb: EigenKennisbank, user: CurrentUser, session: Session):
    for veld, waarde in body.model_dump(exclude_unset=True).items():
        if waarde is not None:
            setattr(kb, veld, waarde)
    await session.commit()
    await session.refresh(kb)
    return await _lees_out(session, kb, user)


@router.delete("/{kennisbank_id}", status_code=status.HTTP_204_NO_CONTENT)
async def verwijder(kb: EigenKennisbank, session: Session):
    paden = (
        await session.scalars(select(Document.pad).where(Document.kennisbank_id == kb.id))
    ).all()
    await session.delete(kb)
    await session.commit()
    verwijder_bestanden(paden)


# --- Delen ---------------------------------------------------------------------------------


@router.get("/{kennisbank_id}/leden", response_model=list[LidOut], tags=["Delen"])
async def leden(kb: ToegankelijkeKennisbank, user: CurrentUser, session: Session):
    """Wie de kennisbank ziet: de eigenaar eerst, dan de leden. Leden zien dit ook, zodat ze
    weten met wie ze documenten en gesprekken delen."""
    eigenaar = LidOut(
        sub=kb.owner_sub,
        email=None,
        naam=kb.owner_naam,
        eigenaar=True,
        zelf=kb.owner_sub == user.sub,
    )
    rijen = (
        await session.scalars(
            select(KennisbankLid)
            .where(KennisbankLid.kennisbank_id == kb.id)
            .order_by(KennisbankLid.created_at)
        )
    ).all()
    return [
        eigenaar,
        *(LidOut.model_validate(r).model_copy(update={"zelf": r.sub == user.sub}) for r in rijen),
    ]


@router.post(
    "/{kennisbank_id}/leden",
    response_model=LidOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Delen"],
)
async def deel(
    body: LidIn, kb: EigenKennisbank, user: CurrentUser, session: Session, request: Request
):
    """Deelt de kennisbank met een gebruiker van FinKennis, op e-mailadres. Die ziet daarna
    alle documenten en alle gesprekken, voegt documenten toe en stelt vragen."""
    kc = getattr(request.app.state, "keycloak", None)
    if kc is None:
        raise HTTPException(503, "Delen werkt alleen met AUTH_MODE=oidc.")
    email = body.email.strip().lower()
    gevonden = await kc.zoek_op_email(email)
    if gevonden is None:
        raise HTTPException(404, f"Er is geen gebruiker van FinKennis met het e-mailadres {email}.")
    if gevonden["id"] == kb.owner_sub:
        raise HTTPException(400, "Je bent zelf al eigenaar van deze kennisbank.")
    if await session.get(KennisbankLid, (kb.id, gevonden["id"])):
        raise HTTPException(409, f"De kennisbank is al gedeeld met {email}.")

    naam = " ".join(filter(None, [gevonden.get("firstName"), gevonden.get("lastName")])) or None
    lid = KennisbankLid(kennisbank_id=kb.id, sub=gevonden["id"], email=email, naam=naam)
    session.add(lid)
    # Leden zien 'Gedeeld door ...'; de naam van de eigenaar kan sinds het aanmaken veranderd zijn.
    kb.owner_naam = weergavenaam(user) or kb.owner_naam
    await session.commit()
    await session.refresh(lid)
    return LidOut.model_validate(lid)


@router.delete(
    "/{kennisbank_id}/leden/{sub}", status_code=status.HTTP_204_NO_CONTENT, tags=["Delen"]
)
async def verwijder_lid(sub: str, kb: ToegankelijkeKennisbank, user: CurrentUser, session: Session):
    """De eigenaar haalt een lid weg; een lid kan zichzelf weghalen (de kennisbank verlaten).
    De gesprekken die het lid begon, blijven in de kennisbank staan."""
    if kb.owner_sub != user.sub and sub != user.sub:
        raise HTTPException(403, "Alleen de eigenaar van de kennisbank mag dit.")
    lid = await session.get(KennisbankLid, (kb.id, sub))
    if lid is None:
        raise HTTPException(404, "Lid niet gevonden.")
    await session.delete(lid)
    # Wie de kennisbank niet meer ziet, heeft er ook geen plek meer voor in zijn zijbalk.
    await session.execute(
        delete(KennisbankVolgorde).where(
            KennisbankVolgorde.kennisbank_id == kb.id, KennisbankVolgorde.sub == sub
        )
    )
    await session.commit()
