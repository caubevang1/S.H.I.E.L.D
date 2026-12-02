from __future__ import annotations

import os
import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

DEFAULT_DEV_MANDATE_HMAC_KEY = "dev-only-change-in-prod-32bytes!!"
SECRET_FILE_MAP: dict[str, str] = {
    "database_url": "runtime_db_dsn",
    "mandate_hmac_key": "mandate_hmac_key",
    "demo_pin": "demo_pin",
    "gemini_api_key": "gemini_api_key",
    "openai_api_key": "openai_api_key",
    "azure_speech_key": "azure_speech_key",
}
_GEMINI_MODEL_RE = re.compile(r"^gemini-[a-z0-9][a-z0-9.-]{0,79}$")
_OPENAI_MODEL_RE = re.compile(r"^gpt-[a-z0-9][a-z0-9.-]{0,79}$")
_OPENAI_REASONING_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high"})
_AZURE_REGION_RE = re.compile(r"^[a-z0-9]{2,32}$")


class ShieldSecretFilesSource(PydanticBaseSettingsSource):
    """Reads Docker Compose mounted secret files mapped in SECRET_FILE_MAP."""

    def __init__(self, settings_cls: type[BaseSettings], secrets_dir: str) -> None:
        super().__init__(settings_cls)
        self._secrets_dir = secrets_dir

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        if not self._secrets_dir:
            return {}
        root = Path(self._secrets_dir)
        if not root.is_dir():
            return {}
        loaded: dict[str, Any] = {}
        for field_name, file_name in SECRET_FILE_MAP.items():
            secret_path = root / file_name
            if not secret_path.is_file():
                continue
            value = secret_path.read_text(encoding="utf-8").strip()
            if value:
                loaded[field_name] = value
        return loaded


_REPO_ROOT_DOTENV = Path(__file__).resolve().parents[3] / ".env"


def resolve_dotenv_file() -> Path | None:
    """Local-dev convenience: the repo-root ``.env`` (or ``SHIELD_DOTENV_FILE``).

    Precedence stays: process env > .env > Docker secret files. Never used when
    ``SHIELD_ENVIRONMENT=demo`` (EC2 reads only env + /run/secrets) or when
    ``SHIELD_DISABLE_DOTENV`` is truthy (tests set this so a developer's real keys never leak in).
    """
    if os.environ.get("SHIELD_DISABLE_DOTENV", "").strip().lower() in {"1", "true", "yes"}:
        return None
    if os.environ.get("SHIELD_ENVIRONMENT", "").strip().lower() == "demo":
        return None
    explicit = os.environ.get("SHIELD_DOTENV_FILE", "").strip()
    candidate = Path(explicit) if explicit else _REPO_ROOT_DOTENV
    return candidate if candidate.is_file() else None


def resolve_migration_url(
    env: Mapping[str, str] | None = None,
    *,
    default_dsn_file: str = "/run/secrets/migration_db_dsn",
    fallback_url: str = "",
) -> str:
    """Resolve Alembic migration DSN from env vars, mounted secret file, or fallback."""
    source_env = os.environ if env is None else env
    direct = source_env.get("MIGRATION_DATABASE_URL") or source_env.get(
        "SHIELD_MIGRATION_DATABASE_URL"
    )
    if direct and direct.strip():
        return direct.strip()

    dsn_file = source_env.get("SHIELD_MIGRATION_DSN_FILE", default_dsn_file)
    if dsn_file:
        path = Path(dsn_file)
        if path.is_file():
            file_value = path.read_text(encoding="utf-8").strip()
            if file_value:
                return file_value

    return fallback_url


class Settings(BaseSettings):
    """Runtime settings loaded strictly from environment or secret mount."""

    model_config = SettingsConfigDict(
        env_prefix="SHIELD_",
        case_sensitive=False,
        extra="ignore",
    )

    environment: str = Field(default="local")
    secrets_dir: str = Field(default="/run/secrets")
    database_url: str = Field(
        default="postgresql+psycopg://shield_runtime:shield_dev@127.0.0.1:5432/shield_local"
    )
    allowed_origins_raw: str = Field(default="http://localhost:3000,https://localhost")
    cookie_secure: bool = Field(default=True)
    session_ttl_seconds: int = Field(default=7200)
    auth_session_ttl_seconds: int = Field(default=604_800)
    demo_pin: str = Field(default="246810")
    mandate_key_id: str = Field(default="demo-key-1")
    mandate_hmac_key: str = Field(default=DEFAULT_DEV_MANDATE_HMAC_KEY)
    expose_openapi: bool = Field(default=False)
    enable_internal_readyz: bool = Field(default=False)
    expected_alembic_revision: str = Field(default="0006_standing_mandates")
    public_confirm_enabled: bool = Field(default=True)
    seed_profile: Literal["STEWARD_3M2", "STANDARD_10M"] = Field(default="STEWARD_3M2")
    # Create the shared judge account (user@gmail.com) at startup; on in compose.demo.yml.
    trial_account_enabled: bool = Field(default=False)
    provider_mode: str = Field(default="mock")
    # LLM + STT vendor in live mode (SOW decision 10, 02/12/2026). TTS stays on Azure.
    ai_provider: Literal["openai", "gemini"] = Field(
        default="openai",
        validation_alias=AliasChoices("ai_provider", "SHIELD_AI_PROVIDER", "AI_PROVIDER"),
    )
    openai_api_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "openai_api_key", "SHIELD_OPENAI_API_KEY", "OPENAI_API_KEY"
        ),
    )
    openai_llm_model: str = Field(
        default="gpt-6-luna",
        validation_alias=AliasChoices(
            "openai_llm_model", "SHIELD_OPENAI_LLM_MODEL", "OPENAI_LLM_MODEL"
        ),
    )
    openai_stt_model: str = Field(
        default="gpt-4o-mini-transcribe",
        validation_alias=AliasChoices(
            "openai_stt_model", "SHIELD_OPENAI_STT_MODEL", "OPENAI_STT_MODEL"
        ),
    )
    # "none": default effort spends the output budget on reasoning and truncates the
    # analysis FINISH step (finish_reason=length), see work/Upgrade/EVAL-GPT6-LUNA.md.
    openai_reasoning_effort: str = Field(
        default="none",
        validation_alias=AliasChoices(
            "openai_reasoning_effort",
            "SHIELD_OPENAI_REASONING_EFFORT",
            "OPENAI_REASONING_EFFORT",
        ),
    )
    gemini_api_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "gemini_api_key", "SHIELD_GEMINI_API_KEY", "GEMINI_API_KEY"
        ),
    )
    gemini_llm_model: str = Field(
        default="gemini-3.5-flash-lite",
        validation_alias=AliasChoices(
            "gemini_llm_model", "SHIELD_GEMINI_LLM_MODEL", "GEMINI_LLM_MODEL"
        ),
    )
    gemini_stt_model: str = Field(
        default="gemini-4-hydrogen",
        validation_alias=AliasChoices(
            "gemini_stt_model", "SHIELD_GEMINI_STT_MODEL", "GEMINI_STT_MODEL"
        ),
    )
    gemini_thinking_level: str = Field(
        default="",
        validation_alias=AliasChoices(
            "gemini_thinking_level", "SHIELD_GEMINI_THINKING_LEVEL", "GEMINI_THINKING_LEVEL"
        ),
    )
    gemini_llm_thinking_level: str = Field(
        default="minimal",
        validation_alias=AliasChoices(
            "gemini_llm_thinking_level",
            "SHIELD_GEMINI_LLM_THINKING_LEVEL",
            "GEMINI_LLM_THINKING_LEVEL",
        ),
    )
    gemini_stt_thinking_level: str = Field(
        default="0",
        validation_alias=AliasChoices(
            "gemini_stt_thinking_level",
            "SHIELD_GEMINI_STT_THINKING_LEVEL",
            "GEMINI_STT_THINKING_LEVEL",
        ),
    )
    azure_speech_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "azure_speech_key", "SHIELD_AZURE_SPEECH_KEY", "AZURE_SPEECH_KEY"
        ),
    )
    azure_speech_region: str = Field(
        default="japaneast",
        validation_alias=AliasChoices(
            "azure_speech_region", "SHIELD_AZURE_SPEECH_REGION", "AZURE_SPEECH_REGION"
        ),
    )
    azure_tts_voice: str = Field(
        default="vi-VN-HoaiMyNeural",
        validation_alias=AliasChoices(
            "azure_tts_voice", "SHIELD_AZURE_TTS_VOICE", "AZURE_TTS_VOICE"
        ),
    )
    tts_rate_limit_max: int = Field(
        default=6,
        validation_alias=AliasChoices(
            "tts_rate_limit_max", "SHIELD_TTS_RATE_LIMIT_MAX", "TTS_RATE_LIMIT_MAX"
        ),
    )
    provider_concurrency_limit: int = Field(
        default=2,
        validation_alias=AliasChoices(
            "provider_concurrency_limit",
            "SHIELD_PROVIDER_CONCURRENCY_LIMIT",
            "PROVIDER_CONCURRENCY_LIMIT",
        ),
    )
    stt_timeout_seconds: float = Field(default=12.0)
    tts_timeout_seconds: float = Field(default=10.0)
    session_rate_limit_max: int = Field(default=10)
    session_rate_limit_window_seconds: int = Field(default=600)
    db_pool_size: int = Field(default=5)
    db_max_overflow: int = Field(default=2)
    db_pool_timeout_seconds: float = Field(default=2.0)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        init_kwargs = getattr(init_settings, "init_kwargs", {}) or {}
        raw_dir = init_kwargs.get("secrets_dir")
        if raw_dir is None:
            raw_dir = os.environ.get("SHIELD_SECRETS_DIR", "/run/secrets")
        resolved_dir = str(raw_dir) if raw_dir is not None else ""
        sources: list[PydanticBaseSettingsSource] = [init_settings, env_settings]
        dotenv_file = resolve_dotenv_file()
        if dotenv_file is not None:
            sources.append(
                DotEnvSettingsSource(settings_cls, env_file=dotenv_file, env_file_encoding="utf-8")
            )
        sources.append(ShieldSecretFilesSource(settings_cls, resolved_dir))
        return tuple(sources)

    @field_validator("openai_reasoning_effort", mode="before")
    @classmethod
    def _normalize_reasoning_effort(cls, value: object) -> object:
        # A blank value (e.g. an empty env var) must NOT fall back to the provider default effort:
        # that spends the output budget on reasoning and truncates analysis steps.
        if isinstance(value, str):
            return value.strip().lower() or "none"
        return value

    @model_validator(mode="after")
    def _validate_demo_secrets(self) -> Settings:
        if self.environment.lower() == "demo":
            if (
                self.mandate_hmac_key == DEFAULT_DEV_MANDATE_HMAC_KEY
                or len(self.mandate_hmac_key) < 32
            ):
                raise ValueError(
                    "Demo environment requires a non-default mandate_hmac_key (>= 32 chars)."
                )
            if not self.database_url.strip():
                raise ValueError("Demo environment requires a non-empty database_url.")
        if self.provider_mode.lower() == "live":
            if self.ai_provider == "openai":
                if not self.openai_api_key.strip():
                    raise ValueError("Live provider mode requires non-empty openai_api_key.")
                if not _OPENAI_MODEL_RE.fullmatch(self.openai_llm_model):
                    raise ValueError("Live provider mode requires a valid openai_llm_model.")
                if not _OPENAI_MODEL_RE.fullmatch(self.openai_stt_model):
                    raise ValueError("Live provider mode requires a valid openai_stt_model.")
                if self.openai_reasoning_effort not in _OPENAI_REASONING_EFFORTS:
                    raise ValueError("Live provider mode requires a valid openai_reasoning_effort.")
            else:
                if not self.gemini_api_key.strip():
                    raise ValueError("Live provider mode requires non-empty gemini_api_key.")
                if not _GEMINI_MODEL_RE.fullmatch(self.gemini_llm_model):
                    raise ValueError("Live provider mode requires a valid gemini_llm_model.")
                if not _GEMINI_MODEL_RE.fullmatch(self.gemini_stt_model):
                    raise ValueError("Live provider mode requires a valid gemini_stt_model.")
            if not self.azure_speech_key.strip():
                raise ValueError("Live provider mode requires non-empty azure_speech_key.")
            if not _AZURE_REGION_RE.fullmatch(self.azure_speech_region):
                raise ValueError("Live provider mode requires a valid azure_speech_region.")
        return self

    @property
    def allowed_origins(self) -> frozenset[str]:
        return frozenset(
            item.strip() for item in self.allowed_origins_raw.split(",") if item.strip()
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
