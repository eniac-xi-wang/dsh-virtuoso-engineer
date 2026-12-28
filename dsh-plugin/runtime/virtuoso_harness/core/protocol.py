"""A JSON exchange, optionally followed by exactly byte_count artifact bytes."""

import getpass
import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from hashlib import blake2s
from pathlib import Path, PurePosixPath
from time import monotonic
from typing import Any, BinaryIO

from ..output import json_line, redact_value

EXIT_CODES = {
    "E_CONN": 2,
    "E_LOCK": 3,
    "E_SANDBOX": 4,
    "E_SKILL": 5,
    "E_CDF_VERIFY": 6,
    "E_SIM": 7,
    "E_RENDER": 7,
}


class HarnessError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class Artifact:
    metadata: dict
    body: bytes | Path


def default_socket(
    work_dir: Path | PurePosixPath | str,
    runtime_dir: Path | PurePosixPath | str | None = None,
) -> Path | PurePosixPath:
    """Use a short, deterministic project name to stay within AF_UNIX path limits."""
    if runtime_dir is not None:
        posix_work = PurePosixPath(work_dir)
        project = blake2s(str(posix_work).encode("utf-8"), digest_size=8).hexdigest()
        return PurePosixPath(runtime_dir) / f"vh-{project}.sock"
    if hasattr(os, "getuid"):
        base = Path(os.getenv("XDG_RUNTIME_DIR") or f"/tmp/vh-{os.getuid()}")
    else:
        base = Path(
            os.getenv("XDG_RUNTIME_DIR") or (Path(tempfile.gettempdir()) / f"vh-{getpass.getuser()}")
        )
    project = blake2s(os.fsencode(work_dir), digest_size=8).hexdigest()
    return base / f"vh-{project}.sock"


def _finite(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON number")
    return number


def read_frame(stream: BinaryIO) -> dict:
    line = stream.readline()
    if not line.endswith(b"\n"):
        raise HarnessError("E_CONN", "Incomplete or missing JSON frame")
    try:
        obj = json.loads(line.decode(), parse_constant=_finite, parse_float=_finite)
    except (ValueError, RecursionError) as exc:
        raise HarnessError("E_CONN", "Invalid JSON frame") from exc
    if not isinstance(obj, dict):
        raise HarnessError("E_CONN", "Expected a JSON object")
    return obj


@dataclass
class Request:
    method: str
    params: dict = field(default_factory=dict)

    @classmethod
    def read(cls, stream: BinaryIO) -> "Request":
        obj = read_frame(stream)
        method, params = obj.get("method"), obj.get("params", {})
        if not isinstance(method, str) or not method.strip() or not isinstance(params, dict):
            raise HarnessError("E_CONN", "Expected a method name and object params")
        return cls(method, params)

    def encode(self) -> bytes:
        return (json_line({"method": self.method, "params": self.params}) + "\n").encode()


def response(
    method: str,
    start: float,
    data: Any = None,
    *,
    error: HarnessError | None = None,
    workspace: str | None = None,
    recorded: bool = False,
) -> dict:
    return {
        "ok": error is None,
        "data": data if error is None else None,
        "error": {"code": error.code, "message": str(error)} if error else None,
        "meta": {
            "cmd": method,
            "elapsed_ms": round((monotonic() - start) * 1000),
            "workspace": workspace,
            "recorded": recorded,
        },
    }


def read_response(stream: BinaryIO, method: str) -> dict:
    reply = read_frame(stream)
    meta = reply.get("meta")
    if not isinstance(meta, dict) or meta.get("cmd") != method:
        raise HarnessError("E_CONN", "Mismatched response method")
    match reply:
        case {"ok": True, "data": _, "error": None}:
            return reply
        case {"ok": False, "data": None, "error": {"code": str(code), "message": str()}}:
            if code in EXIT_CODES:
                return reply
    raise HarnessError("E_CONN", "Invalid response")


def encode_response(reply: dict, *, token: str | None = None) -> bytes:
    return (json_line(redact_value(reply, token)) + "\n").encode()
