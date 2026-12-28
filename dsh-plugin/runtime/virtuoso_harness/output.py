"""Compact JSON, bridge token redaction and printed SKILL values."""

import json
import math
import re
from typing import Any

_HEX_TOKEN = re.compile(r"(?<![\da-fA-F])[\da-fA-F]{64}(?![\da-fA-F])")
_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def json_line(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def redact_value(value: Any, token: str | None = None) -> Any:
    """Mask bridge credentials without flattening whitespace in results."""
    if isinstance(value, str):
        if token:
            value = value.replace(token, "<redacted>")
        return _HEX_TOKEN.sub("<redacted>", value)
    if isinstance(value, (list, tuple)):
        return [redact_value(item, token) for item in value]
    if isinstance(value, dict):
        return {
            redact_value(key, token): "<redacted>"
            if str(key).lower() in {"token", "daemon_token"}
            else redact_value(item, token)
            for key, item in value.items()
        }
    return value


def parse_skill_value(raw: str | None) -> Any:
    """Preserve quoted numerals, symbols and unrecognised SKILL output."""
    from virtuoso_bridge.virtuoso.skill_output import (
        is_single_complete_skill_list,
        parse_sexpr,
        tokenize_top_level,
    )

    def parse(text: str, depth: int) -> Any:
        if depth > 64:
            raise ValueError("SKILL list too deep")
        if is_single_complete_skill_list(text):
            items = tokenize_top_level(text[1:-1], include_strings=True, include_atoms=True)
            return [parse(item, depth + 1) for item in items]
        if _NUMBER.fullmatch(text):
            if re.fullmatch(r"[+-]?\d+", text):
                return int(text)
            number = float(text)
            return number if math.isfinite(number) else text
        return parse_sexpr(text)

    text = (raw or "").strip()
    try:
        return parse(text, 0) if text else ""
    except ValueError:
        return text
