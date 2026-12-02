from pathlib import Path
from typing import Any

import pytest
from app.core.config import Settings, resolve_dotenv_file, resolve_migration_url
from pydantic import ValidationError


def test_settings_loads_secret_files_and_strips_newlines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SHIELD_DATABASE_URL", raising=False)
    monkeypatch.delenv("SHIELD_MANDATE_HMAC_KEY", raising=False)
    monkeypatch.delenv("SHIELD_DEMO_PIN", raising=False)

    (tmp_path / "runtime_db_dsn").write_text(
        "postgresql+psycopg://shield_runtime:pw@postgres:5432/shield_demo\n",
        encoding="utf-8",
    )
    (tmp_path / "mandate_hmac_key").write_text(
        "super-secret-demo-hmac-key-at-least-32-chars\n",
        encoding="utf-8",
    )
    (tmp_path / "demo_pin").write_text("987654\n", encoding="utf-8")

    settings = Settings(environment="demo", secrets_dir=str(tmp_path))

    assert (
        settings.database_url
        == "postgresql+psycopg://shield_runtime:pw@postgres:5432/shield_demo"
    )
    assert settings.mandate_hmac_key == "super-secret-demo-hmac-key-at-least-32-chars"
    assert settings.demo_pin == "987654"


def test_settings_precedence_kwarg_over_env_over_secret_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "demo_pin").write_text("111111\n", encoding="utf-8")
    (tmp_path / "mandate_hmac_key").write_text(
        "secret-file-hmac-key-at-least-32-characters\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SHIELD_DEMO_PIN", "222222")

    from_env = Settings(secrets_dir=str(tmp_path))
    assert from_env.demo_pin == "222222"
    assert from_env.mandate_hmac_key == "secret-file-hmac-key-at-least-32-characters"

    from_kwarg = Settings(secrets_dir=str(tmp_path), demo_pin="333333")
    assert from_kwarg.demo_pin == "333333"


def test_demo_environment_rejects_default_or_short_hmac_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SHIELD_MANDATE_HMAC_KEY", raising=False)

    with pytest.raises(ValidationError):
        Settings(environment="demo", secrets_dir=str(tmp_path))

    (tmp_path / "mandate_hmac_key").write_text("too-short-key\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        Settings(environment="demo", secrets_dir=str(tmp_path))


def test_resolve_migration_url_precedence(tmp_path: Path) -> None:
    dsn_file = tmp_path / "migration_db_dsn"
    dsn_file.write_text(
        "postgresql+psycopg://shield_migrator:pw@postgres:5432/shield_demo\n",
        encoding="utf-8",
    )

    assert (
        resolve_migration_url(
            {"SHIELD_MIGRATION_DSN_FILE": str(dsn_file)},
            fallback_url="postgresql+psycopg://fallback",
        )
        == "postgresql+psycopg://shield_migrator:pw@postgres:5432/shield_demo"
    )
    assert (
        resolve_migration_url(
            {
                "MIGRATION_DATABASE_URL": "postgresql+psycopg://env-override",
                "SHIELD_MIGRATION_DSN_FILE": str(dsn_file),
            },
            fallback_url="postgresql+psycopg://fallback",
        )
        == "postgresql+psycopg://env-override"
    )
    assert (
        resolve_migration_url(
            {"SHIELD_MIGRATION_DSN_FILE": str(tmp_path / "missing")},
            fallback_url="postgresql+psycopg://fallback",
        )
        == "postgresql+psycopg://fallback"
    )


def test_m2_defaults_and_public_confirm_gate_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SHIELD_PUBLIC_CONFIRM_ENABLED", raising=False)
    monkeypatch.delenv("SHIELD_EXPECTED_ALEMBIC_REVISION", raising=False)

    default_settings = Settings(secrets_dir=str(tmp_path))
    assert default_settings.expected_alembic_revision == "0006_standing_mandates"
    assert default_settings.public_confirm_enabled is True

    monkeypatch.setenv("SHIELD_PUBLIC_CONFIRM_ENABLED", "false")
    gated_settings = Settings(secrets_dir=str(tmp_path))
    assert gated_settings.public_confirm_enabled is False


def test_m4_live_provider_secrets_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SHIELD_GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("SHIELD_AZURE_SPEECH_KEY", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_KEY", raising=False)
    for name in ("SHIELD_OPENAI_API_KEY", "OPENAI_API_KEY", "SHIELD_AI_PROVIDER", "AI_PROVIDER"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ValidationError):
        Settings(environment="local", provider_mode="live", secrets_dir=str(tmp_path))

    (tmp_path / "gemini_api_key").write_text("gem-test-key\n", encoding="utf-8")
    (tmp_path / "azure_speech_key").write_text("az-test-key\n", encoding="utf-8")
    # Default vendor is OpenAI: a Gemini key alone must not satisfy live mode.
    with pytest.raises(ValidationError):
        Settings(environment="local", provider_mode="live", secrets_dir=str(tmp_path))
    live_settings = Settings(
        environment="local",
        provider_mode="live",
        ai_provider="gemini",
        secrets_dir=str(tmp_path),
    )
    assert live_settings.gemini_api_key == "gem-test-key"
    assert live_settings.azure_speech_key == "az-test-key"
    assert live_settings.gemini_llm_model == "gemini-3.5-flash-lite"
    assert live_settings.gemini_llm_thinking_level == "minimal"
    assert live_settings.gemini_stt_model == "gemini-4-hydrogen"
    assert live_settings.gemini_stt_thinking_level == "0"
    assert live_settings.tts_rate_limit_max == 6
    assert live_settings.provider_concurrency_limit == 2

    monkeypatch.setenv("GEMINI_STT_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setenv("GEMINI_STT_THINKING_LEVEL", "minimal")
    monkeypatch.setenv("GEMINI_THINKING_LEVEL", "OFF")
    overridden = Settings(
        environment="local",
        provider_mode="live",
        ai_provider="gemini",
        secrets_dir=str(tmp_path),
    )
    assert overridden.gemini_stt_model == "gemini-3.5-flash-lite"
    assert overridden.gemini_stt_thinking_level == "minimal"
    assert overridden.gemini_thinking_level == "OFF"


def test_openai_live_provider_secrets_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "SHIELD_OPENAI_API_KEY",
        "OPENAI_API_KEY",
        "SHIELD_AI_PROVIDER",
        "AI_PROVIDER",
        "OPENAI_LLM_MODEL",
        "OPENAI_STT_MODEL",
        "OPENAI_REASONING_EFFORT",
        "SHIELD_AZURE_SPEECH_KEY",
        "AZURE_SPEECH_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "azure_speech_key").write_text("az-test-key\n", encoding="utf-8")

    with pytest.raises(ValidationError):
        Settings(environment="local", provider_mode="live", secrets_dir=str(tmp_path))

    (tmp_path / "openai_api_key").write_text("oa-test-key\n", encoding="utf-8")
    live = Settings(environment="local", provider_mode="live", secrets_dir=str(tmp_path))
    assert live.ai_provider == "openai"
    assert live.openai_api_key == "oa-test-key"
    assert live.openai_llm_model == "gpt-6-luna"
    assert live.openai_stt_model == "gpt-4o-mini-transcribe"
    assert live.openai_reasoning_effort == "none"

    for field_name, bad_value in (
        ("openai_llm_model", "gemini-3.5-flash-lite"),
        ("openai_stt_model", "whisper 1"),
        ("openai_reasoning_effort", "turbo"),
    ):
        overrides: dict[str, Any] = {field_name: bad_value}
        with pytest.raises(ValidationError, match=field_name):
            Settings(
                environment="local",
                provider_mode="live",
                secrets_dir=str(tmp_path),
                **overrides,
            )

    # A blank env var must not silently drop to the provider's default reasoning effort.
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "  ")
    blank = Settings(environment="local", provider_mode="live", secrets_dir=str(tmp_path))
    assert blank.openai_reasoning_effort == "none"
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "LOW")
    assert (
        Settings(
            environment="local", provider_mode="live", secrets_dir=str(tmp_path)
        ).openai_reasoning_effort
        == "low"
    )
    monkeypatch.delenv("OPENAI_REASONING_EFFORT")

    monkeypatch.setenv("SHIELD_AI_PROVIDER", "gemini")
    with pytest.raises(ValidationError):  # Gemini selected but no Gemini key
        Settings(environment="local", provider_mode="live", secrets_dir=str(tmp_path))


def test_repo_root_dotenv_is_loaded_for_local_dev_with_safe_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "SHIELD_AI_PROVIDER",
        "AI_PROVIDER",
        "SHIELD_PROVIDER_MODE",
        "SHIELD_ENVIRONMENT",
        "OPENAI_API_KEY",
        "SHIELD_OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "SHIELD_GEMINI_API_KEY",
        "AZURE_SPEECH_KEY",
        "SHIELD_AZURE_SPEECH_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "SHIELD_PROVIDER_MODE=live\r\n"
        " SHIELD_AI_PROVIDER=gemini\r\n"  # leading space, CRLF: as written by Windows editors
        " GEMINI_API_KEY=gem-from-dotenv\r\n"
        "AZURE_SPEECH_KEY='az-from-dotenv'\r\n"
        "GEMINI_MODEL=ignored-unknown-key\r\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("SHIELD_DISABLE_DOTENV", raising=False)
    monkeypatch.setenv("SHIELD_DOTENV_FILE", str(dotenv))
    empty_secrets = tmp_path / "secrets"
    empty_secrets.mkdir()

    loaded = Settings(secrets_dir=str(empty_secrets))
    assert loaded.provider_mode == "live"
    assert loaded.ai_provider == "gemini"
    assert loaded.gemini_api_key == "gem-from-dotenv"
    assert loaded.azure_speech_key == "az-from-dotenv"

    monkeypatch.setenv("SHIELD_AI_PROVIDER", "openai")  # process env beats .env
    monkeypatch.setenv("OPENAI_API_KEY", "oa-from-env")
    assert Settings(secrets_dir=str(empty_secrets)).ai_provider == "openai"
    monkeypatch.delenv("SHIELD_AI_PROVIDER")

    # The EC2 demo never reads a .env file: only env vars + Docker secrets.
    assert resolve_dotenv_file() == dotenv
    monkeypatch.setenv("SHIELD_ENVIRONMENT", "demo")
    assert resolve_dotenv_file() is None
    monkeypatch.delenv("SHIELD_ENVIRONMENT")

    monkeypatch.setenv("SHIELD_DISABLE_DOTENV", "1")
    assert Settings(secrets_dir=str(empty_secrets)).provider_mode == "mock"
