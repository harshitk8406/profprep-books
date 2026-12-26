from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    turso_database_url: str = "file:./local_dev.db"
    turso_auth_token: str = ""

    llm_provider: str = "groq"
    groq_api_key: str = ""
    groq_chat_model: str = "openai/gpt-oss-120b"

    gemini_api_key: str = ""
    gemini_chat_model: str = "gemini-3.8-flash"
    embed_provider: str = "fastembed"
    fastembed_model: str = "BAAI/bge-small-en-v1.5"
    fastembed_threads: int = 1
    gemini_embed_model: str = "gemini-embedding-001"
    embedding_dimensions: int = 384

    allowed_origins: str = "http://localhost:3000"
    top_k_chunks: int = 6
    books_pdf_dir: str = ""
    book_pdf_urls: str = ""  # Optional JSON mapping book title -> external PDF URL

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origins(self) -> list[str]:
        origins = [o.strip() for o in self.allowed_origins.split(",") if o.strip()]
        return origins or ["*"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
