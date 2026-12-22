"""Typed settings loaded from environment / .env. Secrets never have defaults."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = ""
    groq_api_key: str = ""
    llm_model: str = "openai/gpt-oss-120b"
    llm_fallback_model: str = "openai/gpt-oss-20b"
    # estimated $ per 1M tokens, used only for cost reporting (verify against Groq pricing)
    llm_price_in_per_m: float = 0.15
    llm_price_out_per_m: float = 0.60
    token_hash_pepper: str = "dev-only-pepper"
    jwt_secret: str = "dev-only-secret"
    db_schema: str = ""
    sim_seconds_per_min: float = 10.0
    confirmation_ttl_seconds: int = 300
    # one chat turn makes about 3-4 LLM calls (~$0.001 each): the site cap is roughly $2 a day
    llm_daily_calls: int = 2000
    llm_daily_calls_per_ip: int = 600
    public_base_url: str = "http://localhost:8000"


settings = Settings()
