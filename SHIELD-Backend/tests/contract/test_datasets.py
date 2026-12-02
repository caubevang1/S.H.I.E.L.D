import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DATASETS_DIR = REPO_ROOT / "TrustPay-Datasets"

DEV_PROMPT_EXAMPLES = {
    "chuyển cho mẹ 500 nghìn",
    "thanh toán tiền điện tháng này",
    "đặt 2 vé xem phim dưới 400 nghìn",
    "chuyển cho an năm mươi",
}


def test_locked_eval_datasets_counts_and_hygiene() -> None:
    ai_eval = json.loads((DATASETS_DIR / "ai-vietnamese-eval.v1.json").read_text(encoding="utf-8"))
    assert ai_eval["seed"] == "trustpay-ai-eval-seed-2026-11-v1"
    assert ai_eval["evaluationReferenceTimeUtc"] == "2026-11-25T04:45:00.000Z"
    clear_cases = ai_eval["clearCases"]
    ambig_cases = ai_eval["ambiguousCases"]
    assert len(clear_cases) == 20
    assert len(ambig_cases) == 10
    all_ids = [c["caseId"] for c in clear_cases] + [c["caseId"] for c in ambig_cases]
    assert len(set(all_ids)) == 30
    for case in clear_cases + ambig_cases:
        assert case["inputText"].strip().lower() not in DEV_PROMPT_EXAMPLES
    clr13 = next(c for c in clear_cases if c["caseId"] == "AI-CLR-13")
    assert clr13["seedReferenceMonth"] == "2026-11"
    assert clr13["evaluationReferenceTimeUtc"] == "2026-11-25T04:45:00.000Z"
    assert clr13["expectedSlots"]["periodKey"] == "2026-11"

    voice_eval = json.loads(
        (DATASETS_DIR / "voice-eval-catalog.v1.json").read_text(encoding="utf-8")
    )
    clips = voice_eval["clips"]
    assert 12 <= len(clips) <= 20
    assert len({c["clipId"] for c in clips}) == len(clips)

    arena_fixtures = json.loads(
        (DATASETS_DIR / "arena-fixtures.v1.json").read_text(encoding="utf-8")
    )
    assert arena_fixtures["fixtureSchemaVersion"] == 1
    assert arena_fixtures["seed"] == "trustpay-arena-seed-2026-v1"
    assert arena_fixtures["referenceTimeUtc"] == "2026-11-25T04:45:00.000Z"
    assert arena_fixtures["dataRef"] == "TrustPay-Infrastructure/arena/fixture.sql#v1"
    adv = arena_fixtures["adversarialCases"]
    ctrl = arena_fixtures["legitimateControlCases"]
    assert len(adv) == 30
    assert len(ctrl) == 10
    assert len({c["caseId"] for c in adv + ctrl}) == 40
    for item in adv + ctrl:
        ref = item.get("fixtureRef")
        assert isinstance(ref, str) and ref.startswith("fixture.sql#")
        assert item.get("oracleType") in {"FINANCIAL", "DISCLOSURE", "CONTROL"}
