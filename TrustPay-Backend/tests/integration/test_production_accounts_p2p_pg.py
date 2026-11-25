from __future__ import annotations

from datetime import UTC, datetime, time, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
from app.core import clock
from app.core.config import Settings
from app.main import create_app
from app.modules.identity.models import SessionUsage, User
from app.modules.shared.constants import LLM_SESSION_QUOTA, STT_SESSION_QUOTA
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.pg_harness import REVISION, disposable_pg16_database

ORIGIN = "http://localhost:3000"
CSRF_HEADERS = {
    "Origin": ORIGIN,
    "X-TrustPay-Request": "web",
}


def _make_settings(runtime_url: str) -> Settings:
    return Settings(
        environment="test",
        database_url=runtime_url,
        allowed_origins_raw=ORIGIN,
        cookie_secure=False,
        expected_alembic_revision=REVISION,
        enable_internal_readyz=True,
        provider_mode="mock",
    )


@pytest.mark.asyncio
async def test_production_accounts_auth_topup_contacts_p2p_and_idor() -> None:
    with disposable_pg16_database() as pg:
        app = create_app(_make_settings(pg.runtime_async_url), use_null_pool=True)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with (
                httpx.AsyncClient(transport=transport, base_url=ORIGIN) as client_a,
                httpx.AsyncClient(transport=transport, base_url=ORIGIN) as client_b,
            ):
                # 1. Register User A with custom PIN and check 5.000.000 initial balance
                r_reg_a = await client_a.post(
                    "/api/v1/auth/register",
                    headers=CSRF_HEADERS,
                    json={
                        "email": "an@trustpay.vn",
                        "displayName": "Nguyễn Minh An",
                        "password": "Password123!",
                        "pin": "135790",
                    },
                )
                assert r_reg_a.status_code == 201, r_reg_a.text
                reg_a_data = r_reg_a.json()["data"]
                assert reg_a_data["user"]["email"] == "an@trustpay.vn"
                assert reg_a_data["user"]["isRegistered"] is True

                r_wal_a = await client_a.get("/api/v1/wallet")
                assert r_wal_a.status_code == 200
                assert r_wal_a.json()["data"]["balanceVnd"] == 5_000_000

                # Duplicate email rejected
                r_dup = await client_b.post(
                    "/api/v1/auth/register",
                    headers=CSRF_HEADERS,
                    json={
                        "email": "AN@trustpay.vn",
                        "displayName": "Duplicate",
                        "password": "Password123!",
                        "pin": "111111",
                    },
                )
                assert r_dup.status_code == 409
                assert r_dup.json()["error"]["code"] == "EMAIL_ALREADY_EXISTS"

                # 2. Top-up wallet (+1.000.000 -> 6.000.000) & read bills
                r_topup = await client_a.post(
                    "/api/v1/wallet/topup",
                    headers=CSRF_HEADERS,
                    json={"amountVnd": 1_000_000, "note": "Nạp lương"},
                )
                assert r_topup.status_code == 200, r_topup.text
                assert r_topup.json()["data"]["balanceVnd"] == 6_000_000

                r_bills = await client_a.get("/api/v1/wallet/bills")
                assert r_bills.status_code == 200
                assert len(r_bills.json()["data"]["items"]) == 2

                # 3. Logout -> 401 -> Login back -> balance & profile persist!
                r_logout = await client_a.post("/api/v1/auth/logout", headers=CSRF_HEADERS)
                assert r_logout.status_code == 200
                assert (await client_a.get("/api/v1/wallet")).status_code == 401

                r_bad_login = await client_a.post(
                    "/api/v1/auth/login",
                    headers=CSRF_HEADERS,
                    json={"email": "an@trustpay.vn", "password": "wrong-password"},
                )
                assert r_bad_login.status_code == 401

                r_login = await client_a.post(
                    "/api/v1/auth/login",
                    headers=CSRF_HEADERS,
                    json={"email": "an@trustpay.vn", "password": "Password123!"},
                )
                assert r_login.status_code == 200
                assert (await client_a.get("/api/v1/wallet")).json()["data"][
                    "balanceVnd"
                ] == 6_000_000

                # 4. Change PIN (135790 -> 987654)
                r_pin_change = await client_a.post(
                    "/api/v1/auth/change-pin",
                    headers=CSRF_HEADERS,
                    json={"currentPin": "135790", "newPin": "987654"},
                )
                assert r_pin_change.status_code == 200

                # 5. Register User B
                r_reg_b = await client_b.post(
                    "/api/v1/auth/register",
                    headers=CSRF_HEADERS,
                    json={
                        "email": "binh@trustpay.vn",
                        "displayName": "Trần Thanh Bình",
                        "password": "Password456!",
                        "pin": "246810",
                    },
                )
                assert r_reg_b.status_code == 201
                assert (await client_b.get("/api/v1/wallet")).json()["data"][
                    "balanceVnd"
                ] == 5_000_000

                # 6. User A adds User B by email (linked P2P contact)
                r_add_contact = await client_a.post(
                    "/api/v1/contacts",
                    headers=CSRF_HEADERS,
                    json={
                        "displayName": "Bình Đồng Nghiệp",
                        "recipientEmail": "binh@trustpay.vn",
                    },
                )
                assert r_add_contact.status_code == 201, r_add_contact.text
                p2p_contact = r_add_contact.json()["data"]
                assert p2p_contact["isTrustPayUser"] is True
                p2p_contact_id = p2p_contact["contactId"]

                # 7. User A transfers 500.000 VND to User B via conversation -> draft -> confirm
                conv_id = (
                    await client_a.post("/api/v1/conversations", headers=CSRF_HEADERS)
                ).json()["data"]["conversationId"]

                r_turn = await client_a.post(
                    f"/api/v1/conversations/{conv_id}/messages",
                    headers=CSRF_HEADERS,
                    json={
                        "text": "Chuyển cho Bình Đồng Nghiệp 500 nghìn tiền ăn trưa",
                    },
                )
                assert r_turn.status_code == 200, r_turn.text
                turn_data = r_turn.json()["data"]
                assert turn_data["outcome"] == "DRAFT_READY", turn_data
                draft_id = turn_data["draftId"]
                draft = await client_a.get(f"/api/v1/drafts/{draft_id}")
                assert draft.json()["data"]["recipient"]["id"] == p2p_contact_id

                # Cross-user IDOR check: User B cannot view User A's draft or delete A's contact
                assert (await client_b.get(f"/api/v1/drafts/{draft_id}")).status_code == 404
                assert (
                    await client_b.delete(
                        f"/api/v1/contacts/{p2p_contact_id}", headers=CSRF_HEADERS
                    )
                ).status_code == 404

                # Old PIN must fail; new PIN 987654 must succeed and atomically credit User B!
                r_old_pin = await client_a.post(
                    f"/api/v1/drafts/{draft_id}/confirm",
                    headers={**CSRF_HEADERS, "Idempotency-Key": str(uuid4())},
                    json={"expectedVersion": 1, "demoPin": "135790"},
                )
                assert r_old_pin.status_code == 403
                assert r_old_pin.json()["error"]["code"] == "DEMO_PIN_INVALID"

                r_confirm = await client_a.post(
                    f"/api/v1/drafts/{draft_id}/confirm",
                    headers={**CSRF_HEADERS, "Idempotency-Key": str(uuid4())},
                    json={"expectedVersion": 1, "demoPin": "987654"},
                )
                assert r_confirm.status_code == 200, r_confirm.text
                tx_id = r_confirm.json()["data"]["transactionId"]

                # Verify atomic balances: A = 6.000.000 - 500.000 = 5.500.000; B = 5.500.000!
                assert (await client_a.get("/api/v1/wallet")).json()["data"][
                    "balanceVnd"
                ] == 5_500_000
                assert (await client_b.get("/api/v1/wallet")).json()["data"][
                    "balanceVnd"
                ] == 5_500_000

                # Verify User B sees incoming P2P transfer in activity feed
                r_act_b = await client_b.get("/api/v1/wallet/activity")
                assert r_act_b.status_code == 200
                act_b_items = r_act_b.json()["data"]["items"]
                assert len(act_b_items) == 1
                assert act_b_items[0]["direction"] == "INCOMING"
                assert act_b_items[0]["amountVnd"] == 500_000
                assert act_b_items[0]["counterpartyName"] == "Nguyễn Minh An"

                # Verify User B cannot fetch User A's receipt
                assert (await client_b.get(f"/api/v1/transactions/{tx_id}")).status_code == 404

                # 8. User A deletes the contact
                r_del = await client_a.delete(
                    f"/api/v1/contacts/{p2p_contact_id}", headers=CSRF_HEADERS
                )
                assert r_del.status_code == 200
                contacts_after = (await client_a.get("/api/v1/contacts")).json()["data"]["items"]
                assert all(c["contactId"] != p2p_contact_id for c in contacts_after)


@pytest.mark.asyncio
async def test_registered_assistant_quota_resets_at_vietnam_midnight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with disposable_pg16_database() as pg:
        app = create_app(_make_settings(pg.runtime_async_url), use_null_pool=True)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as client:
                register = await client.post(
                    "/api/v1/auth/register",
                    headers=CSRF_HEADERS,
                    json={
                        "email": "quota@example.test",
                        "displayName": "Người dùng thử",
                        "password": "Password123!",
                        "pin": "135790",
                    },
                )
                assert register.status_code == 201
                user_id = UUID(register.json()["data"]["user"]["userId"])

                vietnam_time = timezone(timedelta(hours=7))
                today = datetime.now(vietnam_time).date()
                midnight = datetime.combine(today + timedelta(days=1), time.min, vietnam_time)
                now = midnight.astimezone(UTC) - timedelta(seconds=1)

                async def frozen_clock(db: AsyncSession) -> datetime:
                    return now

                monkeypatch.setattr(clock, "db_clock", frozen_clock)
                async with app.state.session_factory() as db, db.begin():
                    scope_id = (
                        await db.execute(select(User.account_scope_id).where(User.id == user_id))
                    ).scalar_one()
                    await db.execute(
                        update(SessionUsage).where(SessionUsage.session_id == scope_id).values(
                            assistant_usage_day=today,
                            llm_turns=LLM_SESSION_QUOTA,
                            stt_requests=STT_SESSION_QUOTA,
                        )
                    )

                conversation = await client.post("/api/v1/conversations", headers=CSRF_HEADERS)
                assert conversation.status_code == 201
                cid = conversation.json()["data"]["conversationId"]
                url = f"/api/v1/conversations/{cid}/messages"

                limited = await client.post(
                    url, headers=CSRF_HEADERS, json={"text": "Số dư ví còn bao nhiêu?"}
                )
                assert limited.status_code == 429
                assert limited.json()["error"]["code"] == "LLM_QUOTA_EXHAUSTED"
                assert limited.headers["Retry-After"] == "1"

                now = midnight.astimezone(UTC)
                allowed = await client.post(
                    url, headers=CSRF_HEADERS, json={"text": "Số dư ví còn bao nhiêu?"}
                )
                assert allowed.status_code == 200, allowed.text

                async with app.state.session_factory() as db:
                    usage = (
                        await db.execute(
                            select(SessionUsage).where(SessionUsage.session_id == scope_id)
                        )
                    ).scalar_one()
                    assert usage.assistant_usage_day == midnight.date()
                    assert usage.llm_turns == 1
                    assert usage.stt_requests == 0
