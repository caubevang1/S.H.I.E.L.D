from pathlib import Path

import pytest
from app.core.config import Settings, resolve_migration_url
from pydantic import ValidationError


def test_settings_loads_secret_files_and_strips_newlines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TRUSTPAY_DATABASE_URL", raising=False)
    monkeypatch.delenv("TRUSTPAY_MANDATE_HMAC_KEY", raising=False)
    monkeypatch.delenv("TRUSTPAY_DEMO_PIN", raising=False)

    (tmp_path / "runtime_db_dsn").write_text(
        "postgresql+psycopg://trustpay_runtime:pw@postgres:5432/trustpay_demo\n",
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
        == "postgresql+psycopg://trustpay_runtime:pw@postgres:5432/trustpay_demo"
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
    monkeypatch.setenv("TRUSTPAY_DEMO_PIN", "222222")

    from_env = Settings(secrets_dir=str(tmp_path))
    assert from_env.demo_pin == "222222"
    assert from_env.mandate_hmac_key == "secret-file-hmac-key-at-least-32-characters"

    from_kwarg = Settings(secrets_dir=str(tmp_path), demo_pin="333333")
    assert from_kwarg.demo_pin == "333333"


def test_demo_environment_rejects_default_or_short_hmac_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TRUSTPAY_MANDATE_HMAC_KEY", raising=False)

    with pytest.raises(ValidationError):
        Settings(environment="demo", secrets_dir=str(tmp_path))

    (tmp_path / "mandate_hmac_key").write_text("too-short-key\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        Settings(environment="demo", secrets_dir=str(tmp_path))


def test_resolve_migration_url_precedence(tmp_path: Path) -> None:
    dsn_file = tmp_path / "migration_db_dsn"
    dsn_file.write_text(
        "postgresql+psycopg://trustpay_migrator:pw@postgres:5432/trustpay_demo\n",
        encoding="utf-8",
    )

    assert (
        resolve_migration_url(
            {"TRUSTPAY_MIGRATION_DSN_FILE": str(dsn_file)},
            fallback_url="postgresql+psycopg://fallback",
        )
        == "postgresql+psycopg://trustpay_migrator:pw@postgres:5432/trustpay_demo"
    )
    assert (
        resolve_migration_url(
            {
                "MIGRATION_DATABASE_URL": "postgresql+psycopg://env-override",
                "TRUSTPAY_MIGRATION_DSN_FILE": str(dsn_file),
            },
            fallback_url="postgresql+psycopg://fallback",
        )
        == "postgresql+psycopg://env-override"
    )
    assert (
        resolve_migration_url(
            {"TRUSTPAY_MIGRATION_DSN_FILE": str(tmp_path / "missing")},
            fallback_url="postgresql+psycopg://fallback",
        )
        == "postgresql+psycopg://fallback"
    )


def test_m2_defaults_and_public_confirm_gate_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TRUSTPAY_PUBLIC_CONFIRM_ENABLED", raising=False)
    monkeypatch.delenv("TRUSTPAY_EXPECTED_ALEMBIC_REVISION", raising=False)

    default_settings = Settings(secrets_dir=str(tmp_path))
    assert default_settings.expected_alembic_revision == "0005_daily_assistant_usage"
    assert default_settings.public_confirm_enabled is True

    monkeypatch.setenv("TRUSTPAY_PUBLIC_CONFIRM_ENABLED", "false")
    gated_settings = Settings(secrets_dir=str(tmp_path))
    assert gated_settings.public_confirm_enabled is False


def test_m4_live_provider_secrets_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TRUSTPAY_GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("TRUSTPAY_AZURE_SPEECH_KEY", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_KEY", raising=False)

    with pytest.raises(ValidationError):
        Settings(environment="local", provider_mode="live", secrets_dir=str(tmp_path))

    (tmp_path / "gemini_api_key").write_text("gem-test-key\n", encoding="utf-8")
    (tmp_path / "azure_speech_key").write_text("az-test-key\n", encoding="utf-8")
    live_settings = Settings(
        environment="local",
        provider_mode="live",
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
        secrets_dir=str(tmp_path),
    )
    assert overridden.gemini_stt_model == "gemini-3.5-flash-lite"
    assert overridden.gemini_stt_thinking_level == "minimal"
    assert overridden.gemini_thinking_level == "OFF"
