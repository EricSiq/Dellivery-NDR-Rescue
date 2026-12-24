from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "sqlite:///./rescue.db"
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    demo_tms_key: str = ""
    enable_eval_hooks: bool = False
    ops_username: str = "demo"
    ops_password: str = ""
    encryption_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    groq_model: str = ""
    frontend_origin: str = "http://localhost:5173"


@lru_cache
def get_settings() -> Settings:
    return Settings()
