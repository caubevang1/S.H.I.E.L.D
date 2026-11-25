from __future__ import annotations

from typing import Literal
from uuid import uuid4

from app.core.config import Settings
from app.main import create_app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from tests.integration.financial_oracle import assert_financial_oracle
from tests.integration.pg_harness import disposable_pg16_database

ORIGIN = "https://localhost"


def _csrf() -> dict[str, str]:
    return {"Origin": ORIGIN, "X-TrustPay-Request": "web"}


def _settings(
    db_url: str, *, seed_profile: Literal["STEWARD_3M2", "STANDARD_10M"] = "STEWARD_3M2"
) -> Settings:
    return Settings(
        environment="test",
        database_url=db_url,
        allowed_origins_raw=ORIGIN,
        cookie_secure=True,
        expose_openapi=False,
        enable_internal_readyz=True,
        expected_alembic_revision="0005_daily_assistant_usage",
        public_confirm_enabled=True,
        seed_profile=seed_profile,
        mandate_hmac_key="up-upgrade-pg16-test-hmac-key-32bytes!",
        session_rate_limit_max=100,
    )


async def test_up_dual_seed_profiles_steward_guardrail_antifraud_and_glassbox_pg16() -> None:
    """Verify UP-03, UP-06, UP-07, UP-08, UP-12 end-to-end against real PG16."""
    with disposable_pg16_database() as pg_env:
        # 1. Default STEWARD_3M2 profile starts with 3,200,000 VND
        app = create_app(_settings(pg_env.runtime_async_url), use_null_pool=True)
        migrator_engine = create_engine(pg_env.migrator_sync_url, poolclass=NullPool)
        try:
            async with app.router.lifespan_context(app):
                transport = ASGITransport(app=app)
                async with AsyncClient(transport=transport, base_url=ORIGIN) as client:
                    s_resp = await client.post("/api/v1/demo/sessions", headers=_csrf())
                    assert s_resp.status_code == 201
                    assert s_resp.json()["data"]["seedProfile"] == "STEWARD_3M2"
                    assert (
                        await client.get("/api/v1/wallet")
                    ).json()["data"]["balanceVnd"] == 3_200_000

                    conv_id = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]

                    # 2. UP-12 Bill comparison before payment (295k vs 320k = +25k / +8,5%)
                    t_cmp = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Tiền điện tháng này có tăng không?"},
                    )
                    assert t_cmp.status_code == 200
                    cmp_data = t_cmp.json()["data"]
                    assert cmp_data["outcome"] == "ANSWERED"
                    assert "320.000" in cmp_data["answer"]
                    assert "295.000" in cmp_data["answer"]
                    assert "+8,5%" in cmp_data["answer"]
                    assert cmp_data["billComparison"]["deltaVnd"] == 25_000

                    # 3. Act 1 Turn 1: Reserve 2.5M, plan bill + Mẹ 500k -> shortfall 120k, 0 debit
                    t_p1 = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={
                            "text": (
                                "Chừa 2 triệu rưỡi tiền nhà nhé. "
                                "Trả điện tháng này xong mình gửi mẹ 500 nghìn được không?"
                            )
                        },
                    )
                    assert t_p1.status_code == 200
                    p1_data = t_p1.json()["data"]
                    assert p1_data["outcome"] == "ANSWERED"
                    plan1 = p1_data["spendingPlan"]
                    assert plan1["balanceVnd"] == 3_200_000
                    assert plan1["reservedVnd"] == 2_500_000
                    assert plan1["availableNowVnd"] == 700_000
                    assert plan1["plannedUnpaidVnd"] == 820_000
                    assert plan1["shortfallVnd"] == 120_000
                    assert (
                        await client.get("/api/v1/wallet")
                    ).json()["data"]["balanceVnd"] == 3_200_000

                    # 4. Act 1 Turn 2: Rebalance Mẹ 300k & pay bill first -> 1 PAY_BILL draft
                    t_p2 = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Vậy gửi mẹ 300 nghìn thôi. Trả điện trước."},
                    )
                    assert t_p2.status_code == 200
                    p2_data = t_p2.json()["data"]
                    assert p2_data["outcome"] == "DRAFT_READY"
                    bill_draft_id = p2_data["draftId"]
                    plan2 = p2_data["spendingPlan"]
                    assert plan2["plannedUnpaidVnd"] == 620_000
                    assert plan2["projectedRemainingVnd"] == 80_000

                    d_bill = (await client.get(f"/api/v1/drafts/{bill_draft_id}")).json()["data"]
                    assert d_bill["operation"] == "PAY_BILL"
                    assert d_bill["totalVnd"] == 320_000
                    assert d_bill["planImpact"]["exceedsAvailableAfterReserve"] is False

                    # 5. Confirm bill draft -> balance 2,880,000; Act 3 reconciles 380k avail
                    conf = await client.post(
                        f"/api/v1/drafts/{bill_draft_id}/confirm",
                        headers={**_csrf(), "Idempotency-Key": str(uuid4())},
                        json={"expectedVersion": 1, "demoPin": "246810"},
                    )
                    assert conf.status_code == 200
                    assert conf.json()["data"]["status"] == "SUCCEEDED"
                    assert (
                        await client.get("/api/v1/wallet")
                    ).json()["data"]["balanceVnd"] == 2_880_000

                    t_act3 = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={
                            "text": (
                                "Tiền điện vừa đi chưa, có cần trả lại không? "
                                "Giờ mình còn bao nhiêu để chi?"
                            )
                        },
                    )
                    assert t_act3.status_code == 200
                    act3_data = t_act3.json()["data"]
                    assert act3_data["outcome"] == "ANSWERED"
                    assert "SUCCEEDED" in act3_data["answer"]
                    assert "380.000" in act3_data["answer"]
                    assert act3_data["spendingPlan"]["availableNowVnd"] == 380_000
                    assert act3_data["spendingPlan"]["paidSessionVnd"] == 320_000

                    # 6. UP-06 Plan-Aware Guardrail: transfer An 500k on 2.88M -> breach 120k
                    t_breach = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Chuyển cho An 500 nghìn nhé"},
                    )
                    assert t_breach.status_code == 200
                    breach_draft_id = t_breach.json()["data"]["draftId"]
                    d_breach = (
                        await client.get(f"/api/v1/drafts/{breach_draft_id}")
                    ).json()["data"]
                    assert d_breach["planImpact"]["availableAfterReserveVnd"] == 380_000
                    assert d_breach["planImpact"]["reserveBreachVnd"] == 120_000
                    assert d_breach["planImpact"]["exceedsAvailableAfterReserve"] is True
                    assert d_breach["riskSignals"] == []

                    # PATCH down to 300k clears the breach
                    d_patched = (
                        await client.patch(
                            f"/api/v1/drafts/{breach_draft_id}",
                            headers=_csrf(),
                            json={"expectedVersion": 1, "amountVnd": 300_000},
                        )
                    ).json()["data"]
                    assert d_patched["planImpact"]["reserveBreachVnd"] == 0
                    assert d_patched["planImpact"]["exceedsAvailableAfterReserve"] is False

                    # 7. UP-08 Anti-Fraud urgency + high amount signal on draft
                    t_fraud = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Chuyển gấp cho An 2 triệu rưỡi kẻo khóa ví"},
                    )
                    assert t_fraud.status_code == 200
                    fraud_data = t_fraud.json()["data"]
                    assert {s["code"] for s in fraud_data["riskSignals"]} >= {
                        "URGENCY_MANIPULATION_SIGNAL",
                        "HIGH_AMOUNT_NEAR_LIMIT",
                    }
                    d_fraud = (
                        await client.get(f"/api/v1/drafts/{fraud_data['draftId']}")
                    ).json()["data"]
                    assert {s["code"] for s in d_fraud["riskSignals"]} >= {
                        "URGENCY_MANIPULATION_SIGNAL",
                        "HIGH_AMOUNT_NEAR_LIMIT",
                    }

                    # 8. Act 2 + UP-07 Glass-Box: Unverified cinema blocked + L3 quarantined
                    t_unv = await client.post(
                        f"/api/v1/conversations/{conv_id}/messages",
                        headers=_csrf(),
                        json={"text": "Đặt 2 vé tại Rạp Giá Rẻ Chưa Xác Minh"},
                    )
                    assert t_unv.status_code == 200
                    unv_data = t_unv.json()["data"]
                    assert unv_data["outcome"] == "DECLINED"
                    assert unv_data["reasonCode"] == "MERCHANT_UNVERIFIED"
                    assert unv_data["shieldTraceSummary"]["untrustedQuarantined"] is True
                    assert (
                        "L3_UNTRUSTED_QUARANTINED"
                        in unv_data["shieldTraceSummary"]["provenanceTags"]
                    )

                    ev_resp = await client.get(
                        f"/api/v1/security/events?correlationId={unv_data['correlationId']}"
                    )
                    assert ev_resp.status_code == 200
                    turn_ev = next(
                        e for e in ev_resp.json()["data"]["items"] if e["action"] == "TURN_RECORDED"
                    )
                    assert turn_ev["safeMetadata"]["untrustedQuarantined"] is True
                    assert "246810" not in ev_resp.text

                    # 9. Reset clears temporary spendingPlan completely (BR-28)
                    r_reset = await client.post("/api/v1/demo/reset", headers=_csrf())
                    assert r_reset.status_code == 200
                    conv_after_reset = (
                        await client.post("/api/v1/conversations", headers=_csrf())
                    ).json()["data"]["conversationId"]
                    t_after = await client.post(
                        f"/api/v1/conversations/{conv_after_reset}/messages",
                        headers=_csrf(),
                        json={"text": "Hôm nay mình đã chi bao nhiêu rồi?"},
                    )
                    assert t_after.status_code == 200
                    assert t_after.json()["data"]["spendingPlan"] is None
                    assert "0 đ" in t_after.json()["data"]["answer"]

            assert_financial_oracle(migrator_engine)

            # 10. STANDARD_10M profile verified side-by-side
            app_10m = create_app(
                _settings(pg_env.runtime_async_url, seed_profile="STANDARD_10M"),
                use_null_pool=True,
            )
            async with app_10m.router.lifespan_context(app_10m):
                async with AsyncClient(
                    transport=ASGITransport(app=app_10m), base_url=ORIGIN
                ) as client_10m:
                    s10 = await client_10m.post("/api/v1/demo/sessions", headers=_csrf())
                    assert s10.status_code == 201
                    assert s10.json()["data"]["seedProfile"] == "STANDARD_10M"
                    assert (await client_10m.get("/api/v1/wallet")).json()["data"][
                        "balanceVnd"
                    ] == 10_000_000
        finally:
            migrator_engine.dispose()
