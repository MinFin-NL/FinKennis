"""Tests draaien tegen een echte Postgres (met pgvector), in een aparte database finkennis_test.
Ollama wordt vervangen door een nepclient en het chatmodel door een Pydantic AI-FunctionModel,
zodat er geen model nodig is."""

import os

os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://finkennis:finkennis@localhost:5433/finkennis_test"
)
os.environ["INGEST_WORKER_ENABLED"] = "false"
os.environ["AUTH_MODE"] = "none"

import asyncio  # noqa: E402
import hashlib  # noqa: E402
import re  # noqa: E402

import asyncpg  # noqa: E402
import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from pydantic_ai.messages import (  # noqa: E402
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402


class FakeOllama:
    """Deterministische 'embeddings' op basis van woorden, zodat zoeken voorspelbaar is."""

    embed_model = "nep-embed"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        dim = get_settings().embed_dim
        vectoren = []
        for t in texts:
            v = [0.0] * dim
            for woord in t.lower().split():
                v[int(hashlib.md5(woord.encode()).hexdigest(), 16) % dim] += 1.0
            if not any(v):
                v[0] = 1.0
            vectoren.append(v)
        return vectoren

    async def health(self) -> bool:
        return True

    async def aclose(self) -> None:
        pass


def _als_tekst(messages: list[ModelMessage]) -> list[dict]:
    """Berichten als {role, content}, zodat tests er makkelijk op kunnen controleren."""
    uit = []
    for m in messages:
        if isinstance(m, ModelRequest) and m.instructions:
            uit.append({"role": "system", "content": m.instructions})
        for p in m.parts:
            if isinstance(p, UserPromptPart):
                uit.append({"role": "user", "content": p.content})
            elif isinstance(p, TextPart):
                uit.append({"role": "assistant", "content": p.content})
    return uit


def _geen_bevindingen(sectie: str) -> list[dict]:
    return []


def _alles_houden(lijst: str) -> list[dict]:
    """Samenvoegen dat elke bevinding als eigen inzicht teruggeeft."""
    return [
        {
            "thema": "Thema",
            "tekst": f"Inzicht {n}",
            "soort": "overig",
            "belang": 2,
            "bevindingen": [n],
        }
        for n in range(1, lijst.count("\n[") + 2)
    ]


def _elk_document_eerste_stuk(groep: str) -> list[dict]:
    """Lezen dat bij elk document één bevinding geeft, op het eerste stuk."""
    documenten = re.findall(r"^## Document (\d+): (.+)$", groep, flags=re.MULTILINE)
    return [
        {
            "document": int(n),
            "relevant": True,
            "bevindingen": [{"tekst": f"Gelezen in {naam}.", "stukken": [1]}],
        }
        for n, naam in documenten
    ]


class FakeChat:
    """Neemt op wat de agents naar het model sturen. Het antwoord loopt met streaming, de
    rest vraagt gestructureerde uitvoer (een output tool). Het plan (zoekvraag, reikwijdte,
    termen) bepalen `herschreven`, `reikwijdte` en `termen`; wat de inzichten-agents en het
    lezen van alle documenten terugkrijgen, bepalen `bevindingen`, `samenvoegen` en `lezen`."""

    def __init__(self):
        self.laatste_berichten: list[dict] | None = None
        self.herschrijfberichten: list[dict] | None = None
        self.herschreven = ""
        self.reikwijdte = "gericht"
        self.termen: list[str] = []
        self.secties: list[str] = []
        self.samenvoegprompt: str | None = None
        self.leesgroepen: list[str] = []
        self.bevindingen = _geen_bevindingen
        self.samenvoegen = _alles_houden
        self.lezen = _elk_document_eerste_stuk
        self.volledige_lijst = False
        self.over_bronnen = False
        self.kolommen = [{"naam": "NAAM", "uitleg": "De naam"}]
        self.inventarisecties: list[str] = []
        self.vermeldingen = _geen_bevindingen
        self.groepen = _geen_bevindingen
        self.breed = False
        self.kiesprompts: list[str] = []
        self.kies = lambda prompt: []
        self.model = FunctionModel(self._gestructureerd, stream_function=self._antwoord)

    def _gestructureerd(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        tool = info.output_tools[0]
        prompt = [b for b in _als_tekst(messages) if b["role"] == "user"][-1]["content"]
        velden = tool.parameters_json_schema.get("properties", {})
        if "reikwijdte" in velden:
            self.herschrijfberichten = _als_tekst(messages)
            vraag = prompt.rsplit("Vraag: ", 1)[-1]
            args = {
                "zoekvraag": self.herschreven or vraag,
                "reikwijdte": self.reikwijdte,
                "termen": self.termen,
                "volledige_lijst": self.volledige_lijst,
                "over_bronnen": self.over_bronnen,
            }
        elif "breed" in velden:
            self.herschrijfberichten = _als_tekst(messages)
            vraag = prompt.rsplit("raag: ", 1)[-1]
            args = {"vraag": self.herschreven or vraag, "breed": self.breed}
        elif "nummers" in velden:
            self.kiesprompts.append(prompt)
            args = {"nummers": self.kies(prompt)}
        elif "kolommen" in velden:
            args = {"titel": "Lijst", "zoekopdracht": "Alles", "kolommen": self.kolommen}
        elif "vermeldingen" in velden:
            self.inventarisecties.append(prompt)
            args = {"vermeldingen": self.vermeldingen(prompt)}
        elif "groepen" in velden:
            args = {"groepen": self.groepen(prompt)}
        elif "documenten" in velden:
            self.leesgroepen.append(prompt)
            args = {"documenten": self.lezen(prompt)}
        elif "bevindingen" in velden:
            self.secties.append(prompt)
            args = {"bevindingen": self.bevindingen(prompt)}
        else:
            self.samenvoegprompt = prompt
            args = {"inzichten": self.samenvoegen(prompt)}
        return ModelResponse(parts=[ToolCallPart(tool.name, args)])

    async def _antwoord(self, messages: list[ModelMessage], info: AgentInfo):
        self.laatste_berichten = _als_tekst(messages)
        for token in ["Het ", "antwoord ", "staat ", "in ", "[1]."]:
            yield token


async def _maak_testdatabase(url: str) -> None:
    dsn = url.replace("+asyncpg", "")
    naam = dsn.rsplit("/", 1)[1]
    admin = await asyncpg.connect(dsn.rsplit("/", 1)[0] + "/postgres")
    try:
        if not await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", naam):
            await admin.execute(f'CREATE DATABASE "{naam}"')
    finally:
        await admin.close()


@pytest.fixture(scope="session", autouse=True)
async def database():
    from alembic.config import Config

    from alembic import command

    await _maak_testdatabase(get_settings().database_url)
    cfg = Config("alembic.ini")
    await asyncio.to_thread(command.upgrade, cfg, "head")
    yield


@pytest.fixture(autouse=True)
async def schone_tabellen(database):
    from app.db import engine

    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE kennisbank CASCADE"))
    yield


@pytest.fixture
def fake_ollama() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def fake_chat() -> FakeChat:
    return FakeChat()


@pytest.fixture
async def app(fake_ollama, fake_chat, tmp_path):
    from app.main import app as fastapi_app

    settings = get_settings()
    settings.upload_dir = tmp_path / "uploads"
    fastapi_app.state.embedder = fake_ollama
    fastapi_app.state.chatmodel = fake_chat.model
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
async def client(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
