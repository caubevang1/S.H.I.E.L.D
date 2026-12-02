"""Grounded answer rendering for the read-only analysis loop (Doc 12 §12.2 Nhánh C).

The LLM may write the *wording* of an analysis answer, but never a number: every figure must
be a ``{{fN}}`` placeholder whose ``ref`` resolves into a tool result the backend actually
returned during this turn. Pure functions only (no I/O) so they can be unit-tested exhaustively.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from app.modules.agent.schemas import AnalysisAnswer

MAX_GROUNDED_ANSWER_CHARS = 600
_PLACEHOLDER_RE = re.compile(r"\{\{(f[1-9][0-9]?)\}\}")
_REF_TOKEN_RE = re.compile(r"\.([A-Za-z]+)|\[([0-9])\]")
_FORBIDDEN_FRAGMENTS = ("<", ">", "http", "www.", "{", "}")
_PERCENT_RE = re.compile(r"^[+-]?\d{1,4},\d%$")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


class GroundingError(ValueError):
    """Raised when an LLM-authored answer cannot be proven against backend records."""


def format_vnd(amount: int) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}{abs(amount):,}".replace(",", ".") + " đ"


def resolve_ref(records: Mapping[str, object], ref: str) -> object:
    """Resolve ``tool_key.field[idx].field`` against the per-turn record map."""
    head_match = re.match(r"^([A-Za-z_]+)", ref)
    if head_match is None:
        raise GroundingError("Malformed ref")
    head = head_match.group(1)
    if head not in records:
        raise GroundingError(f"Ref points to a tool not called this turn: {head}")
    node: object = records[head]
    rest = ref[head_match.end() :]
    pos = 0
    for token in _REF_TOKEN_RE.finditer(rest):
        if token.start() != pos:
            raise GroundingError("Malformed ref path")
        pos = token.end()
        key, idx = token.group(1), token.group(2)
        if key is not None:
            if not isinstance(node, Mapping) or key not in node:
                raise GroundingError(f"Unknown field in ref: {key}")
            node = node[key]
        else:
            if not isinstance(node, Sequence) or isinstance(node, str):
                raise GroundingError("Index applied to a non-list value")
            i = int(idx)
            if i >= len(node):
                raise GroundingError("Index out of range")
            node = node[i]
    if pos != len(rest):
        raise GroundingError("Malformed ref path")
    return node


def _render_value(value: object, fmt: str) -> str:
    if fmt == "VND":
        if type(value) is not int:
            raise GroundingError("VND fact must resolve to an integer")
        return format_vnd(value)
    if fmt == "COUNT":
        if type(value) is int and value >= 0:
            return str(value)
        if isinstance(value, Sequence) and not isinstance(value, str):
            return str(len(value))
        raise GroundingError("COUNT fact must resolve to a non-negative int or a list")
    if fmt == "PERCENT":
        if isinstance(value, str) and _PERCENT_RE.fullmatch(value):
            return value
        raise GroundingError("PERCENT fact must resolve to a backend percent display")
    if fmt == "DATE":
        if isinstance(value, str):
            m = _ISO_DATE_RE.match(value)
            if m:
                return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
        raise GroundingError("DATE fact must resolve to an ISO date string")
    if fmt == "TEXT":
        if isinstance(value, str) and 0 < len(value) <= 80 and not any(
            frag in value.lower() for frag in _FORBIDDEN_FRAGMENTS
        ):
            return value
        raise GroundingError("TEXT fact must resolve to a short backend string")
    raise GroundingError(f"Unsupported fact format: {fmt}")


def render_grounded_answer(answer: AnalysisAnswer, records: Mapping[str, object]) -> str:
    """Render the LLM template; raise GroundingError on any unprovable content."""
    text = answer.text
    lowered = text.lower()
    if any(frag in lowered for frag in ("<", ">", "http", "www.")):
        raise GroundingError("Answer contains markup or links")

    facts = {fact.id: fact for fact in answer.facts}
    if len(facts) != len(answer.facts):
        raise GroundingError("Duplicate fact ids")

    skeleton = _PLACEHOLDER_RE.sub("", text)
    if re.search(r"\d", skeleton):
        raise GroundingError("Answer contains digits outside grounded placeholders")
    if "{" in skeleton or "}" in skeleton:
        raise GroundingError("Answer contains malformed placeholders")

    used: set[str] = set()

    def _sub(match: re.Match[str]) -> str:
        fid = match.group(1)
        fact = facts.get(fid)
        if fact is None:
            raise GroundingError(f"Placeholder without fact: {fid}")
        used.add(fid)
        return _render_value(resolve_ref(records, fact.ref), fact.format)

    rendered = _PLACEHOLDER_RE.sub(_sub, text).strip()
    if not rendered or len(rendered) > MAX_GROUNDED_ANSWER_CHARS:
        raise GroundingError("Rendered answer is empty or too long")
    return rendered
