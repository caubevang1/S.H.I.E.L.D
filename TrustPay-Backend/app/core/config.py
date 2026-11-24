from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded strictly from environment or secret mount."""

    model_config = SettingsConfigDict(
        env_prefix="TRUSTPAY_",
        case_sensitive=False,
        extra="ignore",
    )

    environment: str = Field(default="local")
    database_url: str = Field(
        default="postgresql+psycopg://trustpay_runtime:trustpay_dev@127.0.0.1:5432/trustpay_local"
    )
    allowed_origins_raw: str = Field(default="http://localhost:3000,https://localhost")
    cookie_secure: bool = Field(default=True)
    session_ttl_seconds: int = Field(default=7200)
    demo_pin: str = Field(default="246810")
    mandate_key_id: str = Field(default="demo-key-1")
    mandate_hmac_key: str = Field(default="dev-only-change-in-prod-32bytes!!")
    expose_openapi: bool = Field(default=False)
    enable_internal_readyz: bool = Field(default=False)
    expected_alembic_revision: str = Field(default="0001_m1_foundations")
    provider_mode: str = Field(default="mock")
    session_rate_limit_max: int = Field(default=10)
    session_rate_limit_window_seconds: int = Field(default=600)
    db_pool_size: int = Field(default=5)
    db_max_overflow: int = Field(default=2)
    db_pool_timeout_seconds: float = Field(default=2.0)

    @property
    def allowed_origins(self) -> frozenset[str]:
        return frozenset(
            item.strip() for item in self.allowed_origins_raw.split(",") if item.strip()
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
