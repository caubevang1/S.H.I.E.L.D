"""Shared judge trial account (Doc 07 "Tài khoản dùng thử"): seeded at startup, idempotent,
usable like any registered account, and its password/PIN cannot be changed."""

from __future__ import annotations

import httpx
import pytest
from app.core.config import Settings
from app.main import create_app
from app.modules.identity.models import User
from app.modules.identity.service import (
    TRIAL_ACCOUNT_EMAIL,
    TRIAL_ACCOUNT_PASSWORD,
    TRIAL_ACCOUNT_PIN,
)
from sqlalchemy import create_engine, func, select
from sqlalchemy.pool import NullPool

from tests.integration.pg_harness import REVISION, disposable_pg16_database

ORIGIN = "http://localhost:3000"
CSRF_HEADERS = {"Origin": ORIGIN, "X-Shield-Request": "web"}


def _settings(runtime_url: str, *, enabled: bool) -> Settings:
    return Settings(
        environment="test",
        database_url=runtime_url,
        allowed_origins_raw=ORIGIN,
        cookie_secure=False,
        expected_alembic_revision=REVISION,
        enable_internal_readyz=True,
        provider_mode="mock",
        trial_account_enabled=enabled,
        session_rate_limit_max=200,
    )


@pytest.mark.asyncio
async def test_trial_account_seeded_once_usable_and_credentials_locked() -> None:
    assert TRIAL_ACCOUNT_EMAIL == "user@gmail.com"
    assert TRIAL_ACCOUNT_PASSWORD == "12345678"
    assert TRIAL_ACCOUNT_PIN == "123456"

    with disposable_pg16_database() as pg:
        migrator = create_engine(pg.migrator_sync_url, poolclass=NullPool)

        def trial_user_count() -> int:
            with migrator.connect() as conn:
                return int(
                    conn.execute(
                        select(func.count())
                        .select_from(User)
                        .where(User.email == TRIAL_ACCOUNT_EMAIL)
                    ).scalar_one()
                )

        try:
            # Disabled by default: nothing is created.
            off = create_app(_settings(pg.runtime_async_url, enabled=False), use_null_pool=True)
            async with off.router.lifespan_context(off):
                pass
            before = trial_user_count()

            app = create_app(_settings(pg.runtime_async_url, enabled=True), use_null_pool=True)
            # Two startups (e.g. a container restart) must not duplicate the account.
            for _ in range(2):
                async with app.router.lifespan_context(app):
                    pass
            assert trial_user_count() == max(before, 1) == 1

            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    login = await client.post(
                        "/api/v1/auth/login",
                        headers=CSRF_HEADERS,
                        json={"email": TRIAL_ACCOUNT_EMAIL, "password": TRIAL_ACCOUNT_PASSWORD},
                    )
                    assert login.status_code == 200, login.text
                    wallet = await client.get("/api/v1/wallet")
                    assert wallet.status_code == 200
                    assert wallet.json()["data"]["balanceVnd"] >= 0

                    pwd = await client.post(
                        "/api/v1/auth/change-password",
                        headers=CSRF_HEADERS,
                        json={
                            "currentPassword": TRIAL_ACCOUNT_PASSWORD,
                            "newPassword": "hijacked-password",
                        },
                    )
                    assert pwd.status_code == 403, pwd.text
                    assert pwd.json()["error"]["code"] == "TRIAL_ACCOUNT_LOCKED"

                    pin = await client.post(
                        "/api/v1/auth/change-pin",
                        headers=CSRF_HEADERS,
                        json={"currentPin": TRIAL_ACCOUNT_PIN, "newPin": "999999"},
                    )
                    assert pin.status_code == 403, pin.text
                    assert pin.json()["error"]["code"] == "TRIAL_ACCOUNT_LOCKED"

                # The original credentials still work after the refused changes.
                async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as again:
                    relog = await again.post(
                        "/api/v1/auth/login",
                        headers=CSRF_HEADERS,
                        json={"email": TRIAL_ACCOUNT_EMAIL, "password": TRIAL_ACCOUNT_PASSWORD},
                    )
                    assert relog.status_code == 200, relog.text
        finally:
            migrator.dispose()
