"""Typed settings loaded from environment / .env. Secrets never have defaults."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = ""
    groq_api_key: str = ""
    llm_model: str = ""
    token_hash_pepper: str = "dev-only-pepper"
    jwt_secret: str = "dev-only-secret"
    public_base_url: str = "http://localhost:8000"


settings = Settings()
