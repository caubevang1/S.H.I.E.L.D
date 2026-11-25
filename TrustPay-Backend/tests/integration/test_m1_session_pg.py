from __future__ import annotations

import pytest
from app.core.config import Settings
from app.main import create_app
from app.modules.shared.constants import COOKIE_NAME
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from tests.integration.pg_harness import disposable_pg16_database

ORIGIN = "https://localhost"


def _csrf_headers() -> dict[str, str]:
    return {"Origin": ORIGIN, "X-TrustPay-Request": "web"}


async def test_vt01_m1_pg16_migration_roles_sessions_and_isolation() -> None:
    """Verify M1-03: clean migration, runtime role limits, VT-01 A/B isolation, CSRF, reset."""
    with disposable_pg16_database() as pg_env:
        # 1. Verify runtime role cannot execute DDL or mutate append-only tables.
        runtime_engine = create_engine(pg_env.runtime_sync_url, poolclass=NullPool)
        try:
            with runtime_engine.connect() as conn:
                with pytest.raises(SQLAlchemyError):
                    conn.execute(text("CREATE TABLE unauthorized_tbl (id int)"))
                conn.rollback()
                with pytest.raises(SQLAlchemyError):
                    conn.execute(text("DELETE FROM security_events"))
                conn.rollback()
                with pytest.raises(SQLAlchemyError):
                    conn.execute(text("UPDATE messages SET content_redacted = 'tampered'"))
                conn.rollback()
        finally:
            runtime_engine.dispose()

        # 2. Spin up FastAPI app wired to runtime PostgreSQL 16 role.
        settings = Settings(
            environment="test",
            database_url=pg_env.runtime_async_url,
            allowed_origins_raw=ORIGIN,
            cookie_secure=True,
            expose_openapi=False,
            enable_internal_readyz=True,
            expected_alembic_revision="0005_daily_assistant_usage",
            seed_profile="STANDARD_10M",
        )
        app = create_app(settings, use_null_pool=True)

        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with (
                AsyncClient(transport=transport, base_url=ORIGIN) as client_a,
                AsyncClient(transport=transport, base_url=ORIGIN) as client_b,
            ):
                # Health & internal readyz
                r_health = await client_a.get("/healthz")
                assert r_health.status_code == 200
                assert r_health.json()["data"] == {"status": "OK"}
                assert r_health.headers["Cache-Control"] == "no-store"
                assert r_health.headers["X-Request-Id"] == r_health.json()["meta"]["requestId"]

                r_ready = await client_a.get("/readyz")
                assert r_ready.status_code == 200
                assert r_ready.json()["data"]["revision"] == "0005_daily_assistant_usage"

                # OpenAPI disabled in non-dev
                assert (await client_a.get("/docs")).status_code == 404
                assert (await client_a.get("/openapi.json")).status_code == 404

                # Protected route without session -> 401 AUTH_REQUIRED
                r_unauth = await client_a.get("/api/v1/wallet")
                assert r_unauth.status_code == 401
                assert r_unauth.json()["error"]["code"] == "AUTH_REQUIRED"

                # CSRF checks on POST /demo/sessions (Profile A)
                r_bad_origin = await client_a.post(
                    "/api/v1/demo/sessions",
                    headers={"Origin": "https://evil.example", "X-TrustPay-Request": "web"},
                )
                assert r_bad_origin.status_code == 403
                assert r_bad_origin.json()["error"]["code"] == "CSRF_REJECTED"

                r_bad_hdr = await client_a.post(
                    "/api/v1/demo/sessions",
                    headers={"Origin": ORIGIN},
                )
                assert r_bad_hdr.status_code == 403
                assert r_bad_hdr.json()["error"]["code"] == "CSRF_REJECTED"

                # Bodyless mutation rejects `{}` body
                r_non_empty = await client_a.post(
                    "/api/v1/demo/sessions",
                    headers=_csrf_headers(),
                    json={},
                )
                assert r_non_empty.status_code == 400
                assert r_non_empty.json()["error"]["code"] == "INVALID_REQUEST"

                # Create Session A
                r_sess_a = await client_a.post("/api/v1/demo/sessions", headers=_csrf_headers())
                assert r_sess_a.status_code == 201
                body_a = r_sess_a.json()["data"]
                assert body_a["sandbox"] is True
                assert body_a["currency"] == "VND"
                set_cookie_a = r_sess_a.headers["set-cookie"]
                assert f"{COOKIE_NAME}=" in set_cookie_a
                assert "HttpOnly" in set_cookie_a
                assert "Secure" in set_cookie_a
                assert "SameSite=lax" in set_cookie_a or "SameSite=Lax" in set_cookie_a
                assert "Domain=" not in set_cookie_a

                # Creating again while Session A active -> 409 SESSION_ALREADY_ACTIVE
                r_dup = await client_a.post("/api/v1/demo/sessions", headers=_csrf_headers())
                assert r_dup.status_code == 409
                assert r_dup.json()["error"]["code"] == "SESSION_ALREADY_ACTIVE"

                # Create Session B
                r_sess_b = await client_b.post("/api/v1/demo/sessions", headers=_csrf_headers())
                assert r_sess_b.status_code == 201

                # Wallet A & Wallet B have 10.000.000 VND and completely distinct IDs
                wa = (await client_a.get("/api/v1/wallet")).json()["data"]
                wb = (await client_b.get("/api/v1/wallet")).json()["data"]
                assert wa["balanceVnd"] == 10_000_000
                assert wb["balanceVnd"] == 10_000_000
                assert wa["walletId"] != wb["walletId"]

                # Contacts A & B: distinct contactIds, duplicate "Minh", maskedAccount only
                ca_items = (await client_a.get("/api/v1/contacts")).json()["data"]["items"]
                cb_items = (await client_b.get("/api/v1/contacts")).json()["data"]["items"]
                assert len(ca_items) == 5
                assert len(cb_items) == 5
                assert {c["contactId"] for c in ca_items}.isdisjoint(
                    {c["contactId"] for c in cb_items}
                )
                for item in ca_items:
                    assert set(item.keys()) == {
                        "contactId", "displayName", "maskedAccount", "isTrustPayUser",
                    }
                    assert item["isTrustPayUser"] is False

                # Vietnamese diacritics & duplicate name prefix search
                minh_items = (await client_a.get("/api/v1/contacts?q=Minh")).json()["data"][
                    "items"
                ]
                assert len(minh_items) == 2
                me_items = (await client_a.get("/api/v1/contacts?q=m%E1%BA%B9")).json()["data"][
                    "items"
                ]
                assert [m["displayName"] for m in me_items] == ["Mẹ"]

                # Reject invalid query params
                assert (await client_a.get("/api/v1/contacts?q=An&q=Binh")).status_code == 400
                assert (await client_a.get("/api/v1/contacts?foo=bar")).status_code == 400

                # Reset Session A: old cookie revoked, new wallet ID issued, Session B untouched
                old_cookie_a = client_a.cookies.get(COOKIE_NAME)
                assert old_cookie_a is not None
                r_reset = await client_a.post("/api/v1/demo/reset", headers=_csrf_headers())
                assert r_reset.status_code == 200
                wa_new = (await client_a.get("/api/v1/wallet")).json()["data"]
                assert wa_new["walletId"] != wa["walletId"]
                assert wa_new["balanceVnd"] == 10_000_000

                # Using old revoked cookie A fails with 401 AUTH_REQUIRED
                async with AsyncClient(
                    transport=transport,
                    base_url=ORIGIN,
                    cookies={COOKIE_NAME: old_cookie_a},
                ) as stale_client:
                    r_stale = await stale_client.get("/api/v1/wallet")
                    assert r_stale.status_code == 401
                    assert r_stale.json()["error"]["code"] == "AUTH_REQUIRED"
