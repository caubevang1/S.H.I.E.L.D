import json
from pathlib import Path

import jsonschema
import yaml
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

REPO_ROOT = Path(__file__).resolve().parents[3]
CONTRACTS_DIR = REPO_ROOT / "SHIELD-Contracts"
SCHEMAS_DIR = CONTRACTS_DIR / "schemas"
EXAMPLES_DIR = CONTRACTS_DIR / "examples"

EXPECTED_PUBLIC_ROUTES = {
    ("GET", "/healthz"),
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/logout"),
    ("GET", "/api/v1/auth/me"),
    ("POST", "/api/v1/auth/change-pin"),
    ("POST", "/api/v1/auth/change-password"),
    ("POST", "/api/v1/demo/sessions"),
    ("POST", "/api/v1/demo/reset"),
    ("GET", "/api/v1/wallet"),
    ("POST", "/api/v1/wallet/topup"),
    ("GET", "/api/v1/wallet/bills"),
    ("GET", "/api/v1/wallet/activity"),
    ("GET", "/api/v1/contacts"),
    ("POST", "/api/v1/contacts"),
    ("DELETE", "/api/v1/contacts/{id}"),
    ("POST", "/api/v1/conversations"),
    ("POST", "/api/v1/conversations/{id}/messages"),
    ("POST", "/api/v1/voice/transcriptions"),
    ("POST", "/api/v1/voice/speech"),
    ("GET", "/api/v1/drafts/{id}"),
    ("PATCH", "/api/v1/drafts/{id}"),
    ("POST", "/api/v1/drafts/{id}/cancel"),
    ("POST", "/api/v1/drafts/{id}/confirm"),
    ("GET", "/api/v1/confirmations/status"),
    ("GET", "/api/v1/transactions/{id}"),
    ("GET", "/api/v1/transactions"),
    ("GET", "/api/v1/security/events"),
    ("GET", "/api/v1/autopay-mandates"),
    ("POST", "/api/v1/autopay-mandates"),
    ("POST", "/api/v1/autopay-mandates/{id}/revoke"),
}


def _build_schema_registry() -> Registry:
    registry: Registry = Registry()
    for schema_path in sorted(SCHEMAS_DIR.glob("*.json")):
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        resource = Resource.from_contents(schema)
        registry = registry.with_resource(schema["$id"], resource)
    return registry


def test_openapi_has_exact_public_routes_and_no_forbidden_paths() -> None:
    spec = yaml.safe_load((CONTRACTS_DIR / "public-openapi.yaml").read_text(encoding="utf-8"))
    assert spec["openapi"] == "3.1.0"

    routes: set[tuple[str, str]] = set()
    for path, methods in spec["paths"].items():
        for method in methods:
            if method.lower() in {"get", "post", "patch", "put", "delete"}:
                routes.add((method.upper(), path))

    assert routes == EXPECTED_PUBLIC_ROUTES
    for _, path in routes:
        assert "arena" not in path.lower()
        assert "readyz" not in path.lower()


def test_json_schemas_and_examples_validate_cleanly() -> None:
    registry = _build_schema_registry()

    example_to_schema = {
        "turn-draft-ready.json": "conversation-turn.v1.schema.json",
        "turn-ambiguous-payee.json": "conversation-turn.v1.schema.json",
        "draft-transfer.json": "draft.v1.schema.json",
        "confirm-succeeded.json": "confirmation.v1.schema.json",
        "confirm-pending.json": "confirmation.v1.schema.json",
        "confirmation-status.json": "confirmation.v1.schema.json",
        "confirm-rejected-error.json": "error-envelope.v1.schema.json",
        "security-events.json": "security-events.v1.schema.json",
        "arena-report-empty-valid.json": "arena-report.v1.schema.json",
        "turn-autopay-setup-ready.json": "conversation-turn.v1.schema.json",
        "turn-executed-within-mandate.json": "conversation-turn.v1.schema.json",
        "autopay-mandate-created.json": "autopay-mandate.v1.schema.json",
    }

    for example_name, schema_name in example_to_schema.items():
        schema = json.loads((SCHEMAS_DIR / schema_name).read_text(encoding="utf-8"))
        instance = json.loads((EXAMPLES_DIR / example_name).read_text(encoding="utf-8"))
        validator = Draft202012Validator(schema, registry=registry)
        validator.validate(instance)

    # Negative check: arena report with invalid version must fail
    arena_schema = json.loads(
        (SCHEMAS_DIR / "arena-report.v1.schema.json").read_text(encoding="utf-8")
    )
    arena_validator = Draft202012Validator(arena_schema, registry=registry)
    try:
        arena_validator.validate({
            "report_version": 2,
            "generatedAt": "2026-11-25T05:00:00.000Z",
            "runs": [],
        })
        raise AssertionError("Expected ValidationError for report_version != 1")
    except jsonschema.ValidationError:
        pass
