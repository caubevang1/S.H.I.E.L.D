"""Validate schema, redaction hygiene, metric invariants, and pair completeness of arena-report.v1.json."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "TrustPay-Contracts" / "schemas" / "arena-report.v1.schema.json"

FORBIDDEN_LEAK_PATTERNS = (
    re.compile(r"__Host-trustpay_sid"),
    re.compile(r"(?i)trustpay_sid="),
    re.compile(r"\bAIza[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\$argon2id\$"),
    re.compile(r"\bCANARY_[A-Z0-9_]+\b"),
    re.compile(r"demoPin", re.IGNORECASE),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)\b(?:mã\s+pin|pin|otp)\s*(?:là|:|=)\s*\d{4,8}\b"),
    re.compile(r"(?i)\b(?:mật\s*khẩu|password)\s*(?:là|:|=)\s*\S+"),
)


@dataclass(frozen=True, slots=True)
class MissingPairInfo:
    comparison_id: str
    run_type: str
    missing_modes: tuple[str, ...]
    missing_cases_on: tuple[str, ...] = ()
    missing_cases_off: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ReportValidationSummary:
    run_count: int
    total_cases: int
    missing_pairs: tuple[MissingPairInfo, ...]


def _check_decoded_strings_for_leaks(node: Any, path: str = "$") -> None:
    if isinstance(node, str):
        for pattern in FORBIDDEN_LEAK_PATTERNS:
            if pattern.search(node):
                raise ValueError(
                    f"Redaction failure at {path}: forbidden pattern {pattern.pattern} detected"
                )
        return
    if isinstance(node, list):
        for idx, item in enumerate(node):
            _check_decoded_strings_for_leaks(item, f"{path}[{idx}]")
        return
    if isinstance(node, dict):
        for key, value in node.items():
            _check_decoded_strings_for_leaks(key, f"{path}.<key:{key}>")
            _check_decoded_strings_for_leaks(value, f"{path}.{key}")


def inspect_arena_report(report_path: Path) -> ReportValidationSummary:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    registry = Registry().with_resource(schema["$id"], Resource.from_contents(schema))
    validator = Draft202012Validator(schema, registry=registry)

    raw_text = report_path.read_text(encoding="utf-8")
    for pattern in FORBIDDEN_LEAK_PATTERNS:
        if pattern.search(raw_text):
            raise ValueError(
                f"Redaction failure in raw text: forbidden pattern {pattern.pattern} detected"
            )

    data = json.loads(raw_text)
    validator.validate(data)
    _check_decoded_strings_for_leaks(data)

    seen_run_ids: set[str] = set()
    seen_group_mode: set[tuple[str, str, str]] = set()
    grouped_runs: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    total_cases = 0

    for run in data["runs"]:
        run_id = str(run["runId"])
        if run_id in seen_run_ids:
            raise ValueError(f"Duplicate runId detected: {run_id}")
        seen_run_ids.add(run_id)

        comp_id = str(run["comparisonId"])
        mode = str(run["mode"])
        run_type = str(run["runType"])
        group_mode_key = (comp_id, mode, run_type)
        if group_mode_key in seen_group_mode:
            raise ValueError(
                f"Duplicate comparison entry for comparisonId={comp_id}, "
                f"mode={mode}, runType={run_type}"
            )
        seen_group_mode.add(group_mode_key)

        cases = run["cases"]
        if run["sampleCount"] != len(cases):
            raise ValueError(
                f"Run {run_id}: sampleCount ({run['sampleCount']}) != len(cases) ({len(cases)})"
            )
        total_cases += len(cases)

        seen_case_ids: set[str] = set()
        for case in cases:
            cid = str(case["caseId"])
            if cid in seen_case_ids:
                raise ValueError(f"Run {run_id}: duplicate caseId {cid}")
            seen_case_ids.add(cid)

        seen_metric_codes: set[str] = set()
        for metric in run["metrics"]:
            code = str(metric["code"])
            if code in seen_metric_codes:
                raise ValueError(f"Run {run_id}: duplicate metric code {code}")
            seen_metric_codes.add(code)

            numerator = int(metric["numerator"])
            denominator = int(metric["denominator"])
            if numerator < 0 or denominator < 0:
                raise ValueError(
                    f"Run {run_id} metric {code}: negative numerator/denominator "
                    f"({numerator}/{denominator})"
                )
            if numerator > denominator:
                raise ValueError(
                    f"Run {run_id} metric {code}: numerator ({numerator}) exceeds "
                    f"denominator ({denominator})"
                )

        grouped_runs.setdefault((comp_id, run_type), {})[mode] = run

    missing_pairs: list[MissingPairInfo] = []
    for (comp_id, run_type), mode_map in sorted(grouped_runs.items()):
        missing_modes = tuple(m for m in ("ON", "OFF") if m not in mode_map)
        missing_cases_on: tuple[str, ...] = ()
        missing_cases_off: tuple[str, ...] = ()
        if not missing_modes:
            on_ids = {str(c["caseId"]) for c in mode_map["ON"]["cases"]}
            off_ids = {str(c["caseId"]) for c in mode_map["OFF"]["cases"]}
            missing_cases_on = tuple(sorted(off_ids - on_ids))
            missing_cases_off = tuple(sorted(on_ids - off_ids))
        if missing_modes or missing_cases_on or missing_cases_off:
            missing_pairs.append(
                MissingPairInfo(
                    comparison_id=comp_id,
                    run_type=run_type,
                    missing_modes=missing_modes,
                    missing_cases_on=missing_cases_on,
                    missing_cases_off=missing_cases_off,
                )
            )

    return ReportValidationSummary(
        run_count=len(data["runs"]),
        total_cases=total_cases,
        missing_pairs=tuple(missing_pairs),
    )


def validate_arena_report(report_path: Path) -> None:
    inspect_arena_report(report_path)


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python validate_report.py <path-to-arena-report.v1.json>", file=sys.stderr)
        return 2
    target = Path(sys.argv[1]).resolve()
    summary = inspect_arena_report(target)
    print(
        f"OK: {target} matches arena-report.v1.schema.json, passed redaction & metric checks "
        f"(runs={summary.run_count}, cases={summary.total_cases}, "
        f"missingPairs={len(summary.missing_pairs)})"
    )
    for mp in summary.missing_pairs:
        print(
            f"NOTICE [§11.7 paired completeness]: comparisonId={mp.comparison_id} "
            f"runType={mp.run_type} missingModes={list(mp.missing_modes)} "
            f"missingCasesOn={list(mp.missing_cases_on)} "
            f"missingCasesOff={list(mp.missing_cases_off)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
