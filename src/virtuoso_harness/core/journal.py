"""Append one small, credential-free audit record per request."""

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from ..output import json_line, redact_value


def record(path: Path, params: dict, reply: dict):
    meta = reply["meta"]
    if meta["cmd"] == "eval":
        params = {**params, "expr": "<redacted>"}
    if meta["cmd"] == "sim.eval":
        params = {**params, "code": "<redacted>"}
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "req_id": uuid4().hex,
        "method": meta["cmd"],
        "params": redact_value(params),
        "ok": reply["ok"],
        "code": None if reply["ok"] else reply["error"]["code"],
        "elapsed_ms": meta["elapsed_ms"],
        "workspace": meta["workspace"],
    }
    with path.open("a", encoding="utf-8") as out:
        out.write(json_line(entry) + "\n")
