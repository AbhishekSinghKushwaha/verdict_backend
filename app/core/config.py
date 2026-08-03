from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    api_base_url: str = "http://localhost:8000"

    supabase_url: str
    supabase_secret_key: str          # sb_secret_... loads from SUPABASE_SECRET_KEY
    supabase_publishable_key: str  # optional on the backend

    neo4j_uri: str
    neo4j_user: str
    neo4j_password: str

    redis_url: str

    nvidia_api_key: str    # loads from NVIDIA_API_KEY
    groq_api_key: str      # loads from GROQ_API_KEY
    openrouter_api_key: str  # loads from OPENROUTER_API_KEY

    cohere_api_key: str
    tavily_api_key: str

    slack_webhook_url: str

    # Constants
    max_file_size_mb: int = 50
    supported_types: tuple[str, ...] = ("application/pdf",)
    chunk_max_tokens: int = 512
    embedding_dim: int = 384


@lru_cache
def get_settings() -> Settings:
    return Settings()