import uuid
from typing import Annotated

from fastapi import Depends, HTTPException
from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser, User
from app.db import get_session
from app.models import Gesprek, Kennisbank, KennisbankLid

Session = Annotated[AsyncSession, Depends(get_session)]


def is_lid(sub: str):
    """Voorwaarde: de gebruiker is eigenaar of lid van de kennisbank."""
    return or_(
        Kennisbank.owner_sub == sub,
        exists().where(KennisbankLid.kennisbank_id == Kennisbank.id, KennisbankLid.sub == sub),
    )


async def kennisbank(kennisbank_id: uuid.UUID, user: CurrentUser, session: Session) -> Kennisbank:
    """Een kennisbank die de gebruiker mag zien: eigen of met hem gedeeld."""
    # Een kennisbank van een ander geeft 404, niet 403: we verraden niet dat hij bestaat.
    kb = await session.scalar(
        select(Kennisbank).where(Kennisbank.id == kennisbank_id, is_lid(user.sub))
    )
    if kb is None:
        raise HTTPException(404, "Kennisbank niet gevonden.")
    return kb


async def eigen_kennisbank(
    kb: Annotated[Kennisbank, Depends(kennisbank)], user: CurrentUser
) -> Kennisbank:
    """Alleen de eigenaar mag de kennisbank wijzigen, verwijderen en delen."""
    if kb.owner_sub != user.sub:
        raise HTTPException(403, "Alleen de eigenaar van de kennisbank mag dit.")
    return kb


async def gesprek(gesprek_id: uuid.UUID, user: CurrentUser, session: Session) -> Gesprek:
    """Een gesprek in een kennisbank die de gebruiker mag zien. In een gedeelde kennisbank
    zijn de gesprekken van iedereen."""
    g = await session.scalar(
        select(Gesprek)
        .join(Kennisbank, Kennisbank.id == Gesprek.kennisbank_id)
        .where(Gesprek.id == gesprek_id, is_lid(user.sub))
    )
    if g is None:
        raise HTTPException(404, "Gesprek niet gevonden.")
    return g


def weergavenaam(user: User) -> str | None:
    return user.naam or user.email


ToegankelijkeKennisbank = Annotated[Kennisbank, Depends(kennisbank)]
EigenKennisbank = Annotated[Kennisbank, Depends(eigen_kennisbank)]
ToegankelijkGesprek = Annotated[Gesprek, Depends(gesprek)]
