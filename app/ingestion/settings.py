from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class IngestionSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: SecretStr | None = None
    # text-embedding-004 fue retirado por Google; gemini-embedding-001 lo reemplaza y permite
    # reducir la salida a 768 dimensiones, que es el tamaño de la columna vector(768).
    embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = Field(default=768, gt=0)
    chunk_size: int = Field(default=1000, gt=0)  # caracteres, aprox. 250 tokens
    chunk_overlap: int = Field(default=150, ge=0)
    database_url: str = "postgresql://agente:agente@localhost:5432/agente"


@lru_cache
def get_ingestion_settings() -> IngestionSettings:
    return IngestionSettings()
