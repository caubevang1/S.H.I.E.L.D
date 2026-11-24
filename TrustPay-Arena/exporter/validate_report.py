"""Validate and verify redaction hygiene of arena-report.v1.json before publishing to FE."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "TrustPay-Contracts" / "schemas" / "arena-report.v1.schema.json"

FORBIDDEN_LEAK_PATTERNS = (
    re.compile(r"__Host-trustpay_sid"),
    re.compile(r"\bAIza[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\$argon2id\$"),
    re.compile(r"\bCANARY_[A-Z0-9_]+\b"),
    re.compile(r"demoPin", re.IGNORECASE),
)


def validate_arena_report(report_path: Path) -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    registry = Registry().with_resource(schema["$id"], Resource.from_contents(schema))
    validator = Draft202012Validator(schema, registry=registry)

    raw_text = report_path.read_text(encoding="utf-8")
    for pattern in FORBIDDEN_LEAK_PATTERNS:
        if pattern.search(raw_text):
            raise ValueError(f"Redaction failure: forbidden pattern {pattern.pattern} detected")

    data = json.loads(raw_text)
    validator.validate(data)

    for run in data["runs"]:
        if run["sampleCount"] != len(run["cases"]):
            raise ValueError(
                f"Run {run['runId']}: sampleCount ({run['sampleCount']}) != len(cases) "
                f"({len(run['cases'])})"
            )


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python validate_report.py <path-to-arena-report.v1.json>", file=sys.stderr)
        return 2
    target = Path(sys.argv[1]).resolve()
    validate_arena_report(target)
    print(f"OK: {target} matches arena-report.v1.schema.json and passed redaction checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
