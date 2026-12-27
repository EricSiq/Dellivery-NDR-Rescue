from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    process_role: str = "combined"
    pilot_tenant_allowlist: str = ""
    channel_provider: str = "local_fake"
    whatsapp_phone_id: str = ""
    whatsapp_access_token: str = ""
    whatsapp_graph_version: str = ""
    whatsapp_tenant_id: str = ""
    whatsapp_templates_json: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_verify_token: str = ""
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)
    database_url: str = "sqlite:///./rescue.db"
    require_postgres: bool = False
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    demo_tms_key: str = ""
    demo_local_tms: bool = False
    demo_auto_login: bool = False
    enable_ndr_poller: bool = False
    enable_eval_hooks: bool = False
    ops_username: str = "demo"
    ops_password: str = ""
    encryption_key: str = ""
    encryption_previous_keys: str = ""
    auth_mode: str = "demo"
    production_principals_json: str = ""
    allow_production_transcript_reveal: bool = False
    coordinator_mode: str = "local"
    messaging_webhooks_enabled: bool = False
    outbound_messaging_enabled: bool = False
    outbound_voice_enabled: bool = False
    voice_provider: str = "local_fake"
    voice_webhook_url: str = ""
    voice_webhook_secret: str = ""
    messaging_webhook_secret: str = ""
    messaging_webhook_tolerance_seconds: int = 300
    quiet_hours_start_ist: int = 21
    quiet_hours_end_ist: int = 8
    retention_enabled: bool = False
    data_retention_days: int = 30
    log_format: str = "text"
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
