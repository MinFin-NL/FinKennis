import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.models import DocumentStatus


class Schema(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class KennisbankIn(Schema):
    naam: str = Field(min_length=1, max_length=200)
    omschrijving: str = Field(default="", max_length=2000)


class KennisbankPatch(Schema):
    naam: str | None = Field(default=None, min_length=1, max_length=200)
    omschrijving: str | None = Field(default=None, max_length=2000)


class VolgordeIn(Schema):
    ids: list[uuid.UUID] = Field(max_length=1000, description="Kennisbanken, bovenste eerst")


class KennisbankOut(Schema):
    id: uuid.UUID
    naam: str
    omschrijving: str
    created_at: datetime
    aantal_documenten: int = 0
    eigen: bool = Field(default=True, description="De gebruiker is de eigenaar")
    owner_naam: str | None = Field(default=None, description="Naam van de eigenaar")
    aantal_leden: int = Field(default=0, description="Met hoeveel gebruikers hij gedeeld is")


class LidIn(Schema):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)


class LidOut(Schema):
    sub: str
    email: str | None
    naam: str | None
    eigenaar: bool = False
    zelf: bool = False


class DocumentOut(Schema):
    id: uuid.UUID
    bestandsnaam: str
    mime: str
    grootte: int
    status: DocumentStatus
    foutmelding: str | None
    aantal_chunks: int
    inzichten_status: DocumentStatus
    inzichten_foutmelding: str | None
    aantal_inzichten: int
    inzichten_secties_klaar: int
    inzichten_secties_totaal: int
    created_at: datetime


class UploadResultaat(Schema):
    toegevoegd: list[DocumentOut]
    overgeslagen: list[str] = Field(description="Bestanden die al in de kennisbank stonden")


class GesprekIn(Schema):
    titel: str | None = Field(default=None, max_length=200)
    inventarisatie_id: uuid.UUID | None = Field(
        default=None, description="Praat over de lijst van deze inventarisatie"
    )


class BerichtIn(Schema):
    inhoud: str = Field(min_length=1, max_length=4000)


class BerichtOut(Schema):
    id: uuid.UUID
    rol: str
    auteur_naam: str | None
    modus: str
    inhoud: str
    bronnen: list[dict]
    dekking: dict | None = Field(
        default=None,
        description="Welke documenten voor dit antwoord bekeken zijn en welke niet; in een gesprek "
        "over een inventarisatie hoeveel rijen",
    )
    created_at: datetime


class GesprekOut(Schema):
    id: uuid.UUID
    kennisbank_id: uuid.UUID
    inventarisatie_id: uuid.UUID | None = None
    titel: str
    created_at: datetime
    owner_naam: str | None = Field(default=None, description="Wie het gesprek begon")
    eigen: bool = Field(default=True, description="De gebruiker begon het gesprek")


class GesprekDetail(GesprekOut):
    berichten: list[BerichtOut]


class MijOut(Schema):
    sub: str
    naam: str | None
    email: str | None
    beheerder: bool


class GebruikerOut(Schema):
    id: str
    gebruikersnaam: str | None
    voornaam: str | None
    achternaam: str | None
    email: str | None
    actief: bool
    beheerder: bool
    zelf: bool
    aantal_kennisbanken: int


class GebruikerIn(Schema):
    voornaam: str = Field(min_length=1, max_length=100)
    achternaam: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    beheerder: bool = False


class GebruikerPatch(Schema):
    actief: bool | None = None
    beheerder: bool | None = None


class TijdelijkWachtwoord(Schema):
    id: str
    tijdelijk_wachtwoord: str


class InzichtBron(Schema):
    chunk_id: uuid.UUID
    pagina: int | None
    kopjes: list[str]
    fragment: str


class InzichtOut(Schema):
    id: uuid.UUID
    thema: str
    soort: str
    belang: int
    tekst: str
    bronnen: list[InzichtBron]


class InzichtenStatus(Schema):
    """Hoe ver de kennisbank is met inzichten. Een document telt als onderweg zolang het
    verwerkt is maar zijn inzichten nog niet klaar zijn."""

    aantal_inzichten: int
    documenten_klaar: int
    documenten_onderweg: int
    documenten_mislukt: int
    secties_klaar: int
    secties_totaal: int


class InventarisatieIn(Schema):
    vraag: str = Field(min_length=1, max_length=4000)


class KolomOut(Schema):
    naam: str
    uitleg: str


class InventarisatieOut(Schema):
    id: uuid.UUID
    titel: str
    vraag: str
    zoekopdracht: str = Field(description="Wat er volgens het taalmodel gezocht wordt")
    kolommen: list[KolomOut]
    status: DocumentStatus
    foutmelding: str | None
    created_at: datetime
    owner_naam: str | None = Field(default=None, description="Wie hem startte")
    eigen: bool = Field(default=True, description="De gebruiker startte hem")
    documenten_totaal: int = 0
    documenten_gelezen: int = Field(default=0, description="Helemaal gelezen")
    documenten_mislukt: int = 0


class InventarisatieDocumentOut(Schema):
    id: uuid.UUID
    bestandsnaam: str
    status: DocumentStatus
    foutmelding: str | None
    secties_klaar: int
    secties_totaal: int
    aantal_vermeldingen: int = 0


class VermeldingOut(Schema):
    bestandsnaam: str
    pagina: int | None
    waarden: list[str]
    citaat: str
    citaat_gevonden: bool = Field(description="Het citaat staat letterlijk in het document")


class InventarisatieRij(Schema):
    waarden: list[str] = Field(description="In de volgorde van de kolommen")
    vermeldingen: list[VermeldingOut]


class InventarisatieDetail(InventarisatieOut):
    documenten: list[InventarisatieDocumentOut]
    rijen: list[InventarisatieRij] = Field(description="Leeg zolang hij niet gereed is")
