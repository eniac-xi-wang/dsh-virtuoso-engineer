"""Resolve an endpoint and remember it only after a successful handshake."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic, sleep

from ..core.protocol import HarnessError, default_socket, response
from ..output import json_line
from .socket_client import SocketClient
from .ssh_tunnel import remote_dirs


def session_path(profile: str) -> Path:
    if not re.fullmatch(r"[\w.-]+", profile):
        raise HarnessError("E_CONN", "Invalid profile name")
    root = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
    return root / "vh" / f"{profile}.json"


def _load_session(profile: str) -> dict:
    try:
        return json.loads(session_path(profile).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise HarnessError("E_CONN", f"Run vh connect for profile {profile}") from exc


def load_client(profile: str = "default") -> SocketClient:
    session = _load_session(profile)
    return SocketClient(Path(session["socket"]), session["host"])


def connect(host: str, work_dir: str | None = None, profile: str = "default") -> dict:
    start = monotonic()
    try:
        destination = session_path(profile)
        if host == "local":
            directory = Path(work_dir or ".").expanduser().resolve()
            path = default_socket(directory)
        else:
            home, runtime = remote_dirs(host, timeout=15)
            target = work_dir or "."
            if target == "~" or target.startswith("~/"):
                target = target[2:]
            directory = Path(os.path.normpath(home / target))
            path = default_socket(directory, runtime)

        reply = SocketClient(path, host).call("connect")
        if not reply["ok"]:
            return reply
        data = reply["data"]
        if not isinstance(data, dict) or data.get("work_dir") != str(directory):
            raise HarnessError("E_CONN", "Server returned a different project directory")
        session = {"host": host, "work_dir": str(directory), "socket": str(path)}
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temp = NamedTemporaryFile(dir=destination.parent, mode="w", encoding="utf-8", delete=False)
        try:
            with temp:
                temp.write(json_line(session) + "\n")
            os.replace(temp.name, destination)
        finally:
            Path(temp.name).unlink(missing_ok=True)
        return response("connect", start, {**data, "host": host, "profile": profile})
    except HarnessError as exc:
        return response("connect", start, error=exc)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return response("connect", start, error=HarnessError("E_CONN", str(exc)))


def _start_local(directory: Path, profile: str) -> dict:
    path = default_socket(directory)
    if path.is_socket():
        reply = connect("local", str(directory), profile)
        if reply["ok"]:
            return reply
    child = subprocess.Popen(
        [sys.executable, "-m", "virtuoso_harness.core.server"],
        cwd=directory,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = monotonic() + 10
    while monotonic() < deadline:
        if path.is_socket():
            reply = connect("local", str(directory), profile)
            if reply["ok"]:
                return reply
        if child.poll() is not None:
            break
        sleep(0.05)
    raise HarnessError("E_CONN", f"Could not start server in {directory}")


def invoke(profile: str, method: str, params: dict, work_dir: str | None = None) -> dict:
    """Bootstrap a local service on explicit start. Other calls use the selected socket."""
    start = monotonic()
    try:
        saved = session_path(profile).exists() and work_dir is None
        if saved:
            session = _load_session(profile)
            client = SocketClient(Path(session["socket"]), session["host"])
            directory = Path(session["work_dir"])
        else:
            directory = Path(work_dir or ".").expanduser().resolve()
            client = SocketClient(default_socket(directory))

        if method == "daemon.start" and client.host == "local":
            if params.get("idle_timeout", 1800) <= 0:
                raise HarnessError("E_CONN", "Expected a positive idle timeout")
            _start_local(directory, profile)
            client = load_client(profile)
        elif method == "daemon.status" and client.host == "local" and not client.path.exists():
            return response(method, start, {"running": False, "virtuoso_pid": None})
        elif not saved:
            raise HarnessError("E_CONN", "Run vh daemon start or vh connect first")
        # Allow the first OA request to bootstrap Virtuoso before its execution timeout.
        client.timeout = 90 + max(0, params.get("timeout", 30))
        if method == "snap.layout":
            client.timeout += 90  # XStream runs after the OA lookup.
        return client.call(method, params)
    except HarnessError as exc:
        return response(method, start, error=exc)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return response(method, start, error=HarnessError("E_CONN", str(exc)))
