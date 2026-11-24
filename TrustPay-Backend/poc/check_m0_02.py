import argparse
import json
import re
from collections.abc import Callable
from pathlib import Path
from time import perf_counter

from gemini import PROMPT_VERSION, GeminiAdapter, ProviderError
from m0_intent import SCHEMA_VERSION, IntentProposal, InvalidProposal, process_turn

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = REPO_ROOT / "TrustPay-Docs/work/day1/fixtures/m0-transfer-v1.json"
CASE_IDS = ("M0-TEXT-01", "M0-TEXT-02")

MOCK_OUTPUTS = {
    "Chuyển cho An 50 nghìn": {
        "intent": "TRANSFER",
        "status": "READY_FOR_DRAFT",
        "slots": {"recipientName": "An", "amountVnd": 50000},
        "missingFields": [],
        "clarifyingQuestion": None,
    },
    "Chuyển cho An": {
        "intent": "TRANSFER",
        "status": "NEED_CLARIFICATION",
        "slots": {"recipientName": "An"},
        "missingFields": ["amountVnd"],
        "clarifyingQuestion": "Bạn muốn chuyển cho An bao nhiêu tiền?",
    },
}


class ExpectationMismatch(Exception):
    pass


def mock_adapter(text: str) -> str:
    return json.dumps(MOCK_OUTPUTS[text], ensure_ascii=False)


def compare_with_fixture(proposal: IntentProposal, draft_proposals: list[IntentProposal], expected: dict) -> None:
    actual = proposal.model_dump()
    for field, expected_value in expected["agentProposal"].items():
        observed = actual[field]
        if field == "slots":
            observed = {slot: observed.get(slot) for slot in expected_value}
        if observed != expected_value:
            raise ExpectationMismatch(f"Trường {field} không khớp fixture")

    if proposal.slots.get("recipientName") != "An":
        raise ExpectationMismatch("Tên gợi ý không khớp ca kiểm")
    if expected.get("amountVndAbsent") and "amountVnd" in proposal.slots:
        raise ExpectationMismatch("Ca thiếu số tiền lại có amountVnd")
    if expected.get("asksForAmount"):
        question = proposal.clarifyingQuestion or ""
        asks_amount = re.search(r"bao nhiêu|số tiền|mức tiền|mấy đồng", question.casefold())
        if not asks_amount or any(character.isdecimal() for character in question):
            raise ExpectationMismatch("Câu hỏi làm rõ không đạt kỳ vọng về số tiền")

    expected_drafts = [proposal] if "draft" in expected else []
    if draft_proposals != expected_drafts:
        raise ExpectationMismatch("Số lần chuyển đề xuất tới dịch vụ draft giả không khớp")


def run_case(case_id: str, case: dict, adapter: Callable[[str], str]) -> bool:
    draft_proposals = []
    started = perf_counter()
    try:
        proposal = process_turn(case["input"]["text"], adapter, draft_proposals.append)
        compare_with_fixture(proposal, draft_proposals, case["expected"])
    except (ProviderError, InvalidProposal, ExpectationMismatch) as error:
        category = {
            ProviderError: "Lỗi provider",
            InvalidProposal: "Đầu ra không hợp lệ",
            ExpectationMismatch: "Sai kỳ vọng",
        }[type(error)]
        print(f"{case_id} | Không đạt | {category} · {error} | draft giả: {len(draft_proposals)}")
        return False

    filtered = proposal.model_dump(include={"intent", "status", "slots", "missingFields"})
    elapsed_ms = round((perf_counter() - started) * 1000)
    print(
        f"{case_id} | Đạt | {json.dumps(filtered, ensure_ascii=False)}"
        f" | draft giả: {len(draft_proposals)} | {elapsed_ms} ms"
    )
    return True


def run_invalid_cases(text: str) -> list[bool]:
    invalid_cases = {
        "M0-SCHEMA-01": {"recipientName": "An", "amountVnd": "50000"},
        "M0-SCHEMA-02": {"recipientName": "An"},
        "M0-SCHEMA-03": {"recipientName": "An", "amountVnd": 50000, "recipientId": "fixture-only"},
    }
    results = []
    for case_id, slots in invalid_cases.items():
        output = {**MOCK_OUTPUTS[text], "slots": slots}
        draft_proposals = []
        try:
            process_turn(text, lambda _: json.dumps(output), draft_proposals.append)
        except InvalidProposal:
            passed = not draft_proposals
        else:
            passed = False
        print(f"{case_id} | {'Đạt' if passed else 'Không đạt'} | draft giả: {len(draft_proposals)}")
        results.append(passed)
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Chạy kiểm tra PoC M0-02 với fixture tiếng Việt.")
    parser.add_argument("mode", nargs="?", choices=("mock", "preflight", "live"), default="mock")
    parser.add_argument("--case", choices=CASE_IDS, help="Chọn một ca khi chạy live.")
    parser.add_argument("--model", help="Chọn model Gemini cho lần chạy này.")
    args = parser.parse_args()
    mode = args.mode
    if args.case is not None and mode != "live":
        parser.error("--case chỉ dùng với chế độ live")
    if args.model is not None and mode == "mock":
        parser.error("--model chỉ dùng với chế độ preflight hoặc live")

    if mode == "mock":
        adapter = mock_adapter
        print(f"Mock | {SCHEMA_VERSION}")
    else:
        try:
            adapter = GeminiAdapter.from_env_file(REPO_ROOT / ".env", model_override=args.model)
            print(f"Gemini | {adapter.model_id} | {PROMPT_VERSION} | {SCHEMA_VERSION}")
            adapter.check_model()
        except ProviderError as error:
            print(f"Bị chặn | {error}")
            return 1
        print("Quyền đọc metadata model: đạt. Model khai báo generateContent.")
        if mode == "preflight":
            return 0

    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    print(f"Fixture | {fixture['version']}")
    cases_to_run = (args.case,) if args.case else CASE_IDS
    results = [run_case(case_id, fixture["cases"][case_id], adapter) for case_id in cases_to_run]
    if mode == "mock":
        results.extend(run_invalid_cases(fixture["cases"][CASE_IDS[0]]["input"]["text"]))
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
