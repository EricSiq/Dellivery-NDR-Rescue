from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)
    database_url: str = "sqlite:///./rescue.db"
    require_postgres: bool = False
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    demo_tms_key: str = ""
    demo_local_tms: bool = False
    enable_ndr_poller: bool = False
    enable_eval_hooks: bool = False
    ops_username: str = "demo"
    ops_password: str = ""
    encryption_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    groq_model: str = "llama-3.3-70b-versatile"
    gemini_rpm: int = 12
    groq_rpm: int = 12
    gemini_tpm: int = 30000
    groq_tpm: int = 12000
    llm_concurrency: int = 4
    llm_timeout_seconds: float = 8
    llm_cooldown_seconds: int = 60
    memory_enabled: bool = True
    memory_retention_days: int = 7
    gemini_input_inr_per_million: float | None = None
    gemini_output_inr_per_million: float | None = None
    groq_input_inr_per_million: float | None = None
    groq_output_inr_per_million: float | None = None
    chat_message_cost_inr: float | None = None
    pilot_fixed_cost_inr: float | None = None
    frontend_origin: str = "http://localhost:5173"


@lru_cache
def get_settings() -> Settings:
    return Settings()
