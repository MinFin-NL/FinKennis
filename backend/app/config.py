from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    database_url: str = "postgresql+asyncpg://finkennis:finkennis@localhost:5433/finkennis"

    llm_provider: Literal["ollama", "azure_openai"] = "ollama"

    ollama_url: str = "http://localhost:11434"
    chat_model: str = "qwen3:8b"
    embed_model: str = "nomic-embed-text"
    embed_dim: int = 768
    embed_batch_size: int = 32

    # Alleen bij LLM_PROVIDER=azure_openai. Zelfde namen als in de invulhulp.
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_deployment: str = "gpt-5.3-chat"
    azure_openai_api_version: str = "2025-04-01-preview"
    azure_openai_embedding_endpoint: str = ""
    azure_openai_embedding_api_key: str = ""
    azure_openai_embedding_deployment: str = "text-embedding-3-large"
    azure_openai_embedding_api_version: str = "2024-02-01"

    upload_dir: Path = Path("uploads")
    max_upload_mb: int = 50
    ingest_concurrency: int = 1
    ingest_worker_enabled: bool = True

    chunk_max_tokens: int = 512
    retrieval_candidates: int = 20
    retrieval_top_k: int = 6
    history_messages: int = 6

    # Inzichten: elk document wordt na het verwerken een keer helemaal gelezen.
    inzichten_enabled: bool = True
    inzichten_sectie_tokens: int = 3000
    # Het chatmodel heeft een tokenlimiet per minuut die de chat ook gebruikt; met 4 tegelijk
    # liep het inzichten maken daar tegenaan (429).
    inzichten_gelijktijdig: int = 2
    inzichten_per_document: int = 20
    # Bij een vraag worden eerst de documenten gekozen die er het best bij passen. Uit zoveel
    # documenten gaan inzichten mee (breedte), en zoveel per document (diepte).
    inzichten_documenten: int = 20
    inzichten_per_document_in_antwoord: int = 2

    # Doorpraten: de bronnen waar eerdere antwoorden naar verwezen gaan mee, naast wat bij de
    # nieuwe vraag gevonden wordt; samen hooguit chat_max_fragmenten. Niet te veel: ze gaan voor
    # de nieuwe treffers, en met 8 kreeg een gesprek steeds hetzelfde lijstje terug.
    chat_eerdere_bronnen: int = 4
    # Daarnaast per document de beste fragmenten, uit de chat_documenten documenten die het best
    # bij de vraag passen, zodat documenten te vergelijken zijn. 0 zet dit uit.
    chat_documenten: int = 4
    chat_per_document: int = 2
    chat_max_fragmenten: int = 18

    # Brede vragen ('wat valt op over alle documenten?'): uit de documenten die er het meest toe
    # doen worden stukken gelezen (map), daarna komt één antwoord uit wat elk document erover
    # zegt (reduce); zie app.rag.alles. Documenten waar een gezochte term in staat gaan voor,
    # aangevuld met de best passende, samen hooguit alles_max_documenten. Dit kost ongeveer 1000
    # tokens per document; 0 zet het uit. Bewust niet hoger: de chat is er voor een snel
    # antwoord, een inventarisatie leest alles.
    alles_max_documenten: int = 40
    alles_fragmenten_per_document: int = 3
    alles_inzichten_per_document: int = 2
    alles_tekens_per_fragment: int = 1200
    # Zoveel tokens aan documenten in één leesaanroep, en zoveel aanroepen tegelijk. Het
    # chatmodel heeft een tokenlimiet per minuut die de chat en de inzichten ook gebruiken.
    alles_tokens_per_aanroep: int = 6000
    alles_gelijktijdig: int = 3

    # Inventarisaties: een volledige lijst uit alle documenten. Elk document wordt helemaal
    # gelezen, in secties van zoveel tokens; een grotere sectie is goedkoper, maar dan slaat het
    # model eerder iets over.
    inventarisatie_sectie_tokens: int = 3000
    # Praten over een inventarisatie (app.rag.inventarisatie_chat). Is de lijst groter dan
    # inventarisatie_chat_tokens, dan kiest het model eerst per deel van inventarisatie_deel_tokens
    # welke rijen bij de vraag passen; zo wordt elke rij bekeken.
    inventarisatie_chat_tokens: int = 16000
    inventarisatie_deel_tokens: int = 8000
    inventarisatie_chat_gelijktijdig: int = 3

    cors_origins: list[str] = ["http://localhost:5190"]

    auth_mode: Literal["none", "oidc"] = "none"
    oidc_issuer: str = "http://localhost:8180/realms/finkennis"
    oidc_audience: str = "finkennis-api"
    # Service account voor gebruikersbeheer via de Keycloak Admin REST API.
    oidc_admin_client_id: str = "finkennis-admin"
    oidc_admin_client_secret: str = "dev-admin-secret-change-me"


@lru_cache
def get_settings() -> Settings:
    return Settings()
