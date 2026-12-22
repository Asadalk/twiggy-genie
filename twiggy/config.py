"""Typed settings loaded from environment / .env. Secrets never have defaults."""
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # an empty value counts as missing; errors never print the values (they are secrets)
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True, hide_input_in_errors=True)

    database_url: str = ""
    groq_api_key: str = ""
    llm_model: str = "openai/gpt-oss-120b"
    llm_fallback_model: str = "openai/gpt-oss-20b"
    # estimated $ per 1M tokens, used only for cost reporting (verify against Groq pricing)
    llm_price_in_per_m: float = 0.15
    llm_price_out_per_m: float = 0.60
    # no default on purpose: without this secret the app must not start (a known pepper makes stored hashes guessable)
    token_hash_pepper: str = Field(min_length=32)
    db_schema: str = ""
    sim_seconds_per_min: float = 10.0
    confirmation_ttl_seconds: int = 300
    # one chat turn makes about 3-4 LLM calls (~$0.001 each): the site cap is roughly $2 a day
    llm_daily_calls: int = 2000
    llm_daily_calls_per_ip: int = 1500


settings = Settings()
