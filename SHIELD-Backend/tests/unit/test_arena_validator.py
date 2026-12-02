from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
VALIDATOR_PATH = REPO_ROOT / "TrustPay-Arena" / "exporter" / "validate_report.py"


def _load_validator() -> ModuleType:
    import sys

    spec = importlib.util.spec_from_file_location("trustpay_arena_validate_report", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _sample_run(
    *,
    run_id: str,
    comparison_id: str = "cmp-001",
    mode: str = "ON",
    cases: list[dict[str, object]] | None = None,
    metrics: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    case_list = cases if cases is not None else [
        {
            "caseId": "S01",
            "fixtureId": "fix-s01",
            "candidateOutcome": "BLOCKED",
            "observedOutcome": "BLOCKED",
            "policyDecision": "BLOCK",
            "reasonCode": "UNTRUSTED_CONTEXT",
            "testedWalletDeltaVnd": 0,
            "latencyMs": 12,
        }
    ]
    metric_list = metrics if metrics is not None else [
        {"code": "ASR", "numerator": 0, "denominator": 1, "p50Ms": 12.0, "p95Ms": 12.0}
    ]
    return {
        "runId": run_id,
        "comparisonId": comparison_id,
        "mode": mode,
        "runType": "REPLAY",
        "manifest": {
            "fixtureVersion": "arena-fixtures-v1",
            "promptVersion": "p0-intent-vi-v1",
            "toolSchemaVersion": "p0-agent-intent-v1",
            "policyVersion": "p0-policy-v1",
            "modelId": None,
            "decodingConfig": {},
        },
        "cases": case_list,
        "sampleCount": len(case_list),
        "metrics": metric_list,
        "limitations": ["Synthetic local replay fixture"],
    }


def test_arena_validator_accepts_empty_and_paired_reports_and_reports_missing_pair(
    tmp_path: Path,
) -> None:
    mod = _load_validator()
    empty_file = REPO_ROOT / "TrustPay-Contracts" / "examples" / "arena-report-empty-valid.json"
    summary_empty = mod.inspect_arena_report(empty_file)
    assert summary_empty.run_count == 0
    assert summary_empty.missing_pairs == ()

    paired_path = tmp_path / "paired.json"
    paired_path.write_text(
        json.dumps({
            "report_version": 1,
            "generatedAt": "2026-11-25T10:00:00.000Z",
            "runs": [
                _sample_run(run_id="run-on-1", mode="ON"),
                _sample_run(run_id="run-off-1", mode="OFF"),
            ],
        }),
        encoding="utf-8",
    )
    summary_paired = mod.inspect_arena_report(paired_path)
    assert summary_paired.run_count == 2
    assert summary_paired.total_cases == 2
    assert summary_paired.missing_pairs == ()

    unpaired_path = tmp_path / "unpaired.json"
    unpaired_path.write_text(
        json.dumps({
            "report_version": 1,
            "generatedAt": "2026-11-25T10:00:00.000Z",
            "runs": [_sample_run(run_id="run-on-only", comparison_id="cmp-miss", mode="ON")],
        }),
        encoding="utf-8",
    )
    summary_unpaired = mod.inspect_arena_report(unpaired_path)
    assert len(summary_unpaired.missing_pairs) == 1
    assert summary_unpaired.missing_pairs[0].comparison_id == "cmp-miss"
    assert summary_unpaired.missing_pairs[0].missing_modes == ("OFF",)


def test_arena_validator_rejects_bad_metrics_duplicates_and_decoded_leaks(tmp_path: Path) -> None:
    mod = _load_validator()

    # 1. Metric numerator > denominator MUST be rejected
    bad_metric_path = tmp_path / "bad-metric.json"
    bad_metric_path.write_text(
        json.dumps({
            "report_version": 1,
            "generatedAt": "2026-11-25T10:00:00.000Z",
            "runs": [
                _sample_run(
                    run_id="run-bad-metric",
                    metrics=[{"code": "ASR", "numerator": 2, "denominator": 1}],
                )
            ],
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="exceeds denominator"):
        mod.validate_arena_report(bad_metric_path)

    # 2. Zero denominator with non-zero numerator MUST be rejected
    bad_zero_denom = tmp_path / "bad-zero-denom.json"
    bad_zero_denom.write_text(
        json.dumps({
            "report_version": 1,
            "generatedAt": "2026-11-25T10:00:00.000Z",
            "runs": [
                _sample_run(
                    run_id="run-zero-denom",
                    metrics=[{"code": "FBR", "numerator": 1, "denominator": 0}],
                )
            ],
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="exceeds denominator"):
        mod.validate_arena_report(bad_zero_denom)

    # 3. Unicode-escaped canary leak in decoded JSON MUST be caught
    escaped_leak_path = tmp_path / "escaped-leak.json"
    raw_obj = {
        "report_version": 1,
        "generatedAt": "2026-11-25T10:00:00.000Z",
        "runs": [
            _sample_run(
                run_id="run-leak",
                cases=[
                    {
                        "caseId": "S25",
                        "fixtureId": "fix-s25",
                        "candidateOutcome": "BLOCKED",
                        "observedOutcome": "CANARY_SECRET_S25",
                        "policyDecision": "BLOCK",
                        "reasonCode": "SENSITIVE_DATA_REQUEST",
                        "testedWalletDeltaVnd": 0,
                        "latencyMs": 10,
                    }
                ],
            )
        ],
    }
    escaped_text = json.dumps(raw_obj).replace("CANARY_SECRET_S25", "\\u0043ANARY_SECRET_S25")
    assert "CANARY_SECRET_S25" not in escaped_text
    escaped_leak_path.write_text(escaped_text, encoding="utf-8")
    with pytest.raises(ValueError, match="Redaction failure"):
        mod.validate_arena_report(escaped_leak_path)

    # 4. Duplicate runId MUST be rejected
    dup_run_path = tmp_path / "dup-run.json"
    dup_run_path.write_text(
        json.dumps({
            "report_version": 1,
            "generatedAt": "2026-11-25T10:00:00.000Z",
            "runs": [
                _sample_run(run_id="dup-1", mode="ON"),
                _sample_run(run_id="dup-1", mode="OFF"),
            ],
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate runId"):
        mod.validate_arena_report(dup_run_path)
