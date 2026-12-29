"""Resolve an endpoint and remember it only after a successful handshake."""

import json
import os
import posixpath
import re
import subprocess
import sys
import threading
from contextlib import nullcontext
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from time import monotonic, sleep

from .. import __version__
from ..core.protocol import HarnessError, default_socket, response
from ..output import json_line
from .socket_client import SocketClient
from .ssh_tunnel import remote_dirs, ssh_tunnel


def _state_root() -> Path:
    explicit = os.getenv("VH_STATE_DIR")
    if explicit:
        return Path(explicit).expanduser()
    return Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state") / "vh"


def session_path(profile: str) -> Path:
    if not re.fullmatch(r"[\w.-]+", profile):
        raise HarnessError("E_CONN", "Invalid profile name")
    return _state_root() / f"{profile}.json"


def _load_session(profile: str) -> dict:
    try:
        return json.loads(session_path(profile).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise HarnessError("E_CONN", f"Run vh connect for profile {profile}") from exc


def _client_from_session(session: dict) -> SocketClient:
    host = session["host"]
    sock_path = Path(session["socket"]) if host == "local" else PurePosixPath(session["socket"])
    return SocketClient(sock_path, host)


def load_client(profile: str = "default") -> SocketClient:
    return _client_from_session(_load_session(profile))


def connect(host: str, work_dir: str | None = None, profile: str = "default") -> dict:
    start = monotonic()
    try:
        destination = session_path(profile)
        if host == "local":
            if os.name == "nt":
                raise HarnessError(
                    "E_CONN",
                    "Local Cadence daemon requires Linux; connect to your Linux VM or SSH server instead.",
                )
            directory: Path | PurePosixPath = Path(work_dir or ".").expanduser().resolve()
            path = default_socket(directory)
        else:
            home, runtime = remote_dirs(host, timeout=15)
            target = (work_dir or ".").replace("\\", "/")
            if target == "~":
                target = "."
            elif target.startswith("~/"):
                target = target[2:]
            joined = target if target.startswith("/") else f"{home}/{target}"
            directory = PurePosixPath(posixpath.normpath(joined))
            path = default_socket(directory, runtime)

        reply = SocketClient(path, host).call("connect")
        if not reply["ok"]:
            return reply
        data = reply["data"]
        if not isinstance(data, dict) or data.get("work_dir") != str(directory):
            raise HarnessError("E_CONN", "Server returned a different project directory")
        session = {"host": host, "work_dir": str(directory), "socket": str(path)}
        try:
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            temp = NamedTemporaryFile(dir=destination.parent, mode="w", encoding="utf-8", delete=False)
            try:
                with temp:
                    temp.write(json_line(session) + "\n")
                os.replace(temp.name, destination)
            finally:
                Path(temp.name).unlink(missing_ok=True)
        except PermissionError as exc:
            raise HarnessError(
                "E_CONN",
                f"Cannot write vh profile {destination} ({exc}). "
                "If running inside a sandboxed shell, call virtuoso_bind_session(host=..., work_dir=...) "
                "or set VH_STATE_DIR to a writable directory.",
            ) from exc
        return response("connect", start, {**data, "host": host, "profile": profile})
    except HarnessError as exc:
        return response("connect", start, error=exc)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return response("connect", start, error=HarnessError("E_CONN", str(exc)))


def _start_local(directory: Path, profile: str) -> dict:
    if os.name == "nt":
        raise HarnessError(
            "E_CONN",
            "Local Cadence daemon requires Linux; connect to your Linux VM or SSH server instead.",
        )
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


def list_profiles() -> dict:
    start = monotonic()
    root = _state_root()
    profiles = []
    if root.is_dir():
        for entry in sorted(root.glob("*.json")):
            try:
                data = json.loads(entry.read_text(encoding="utf-8"))
                profiles.append(
                    {
                        "profile": entry.stem,
                        "host": data.get("host"),
                        "work_dir": data.get("work_dir"),
                    }
                )
            except (OSError, ValueError):
                continue
    return response("daemon.profiles", start, {"version": __version__, "profiles": profiles})


def _display_tunnel(profile: str, client: SocketClient, ensure: bool) -> dict:
    start = monotonic()
    client.timeout = 120
    reply = client.call("daemon.display", {"action": "status", "ensure": ensure})
    if not reply["ok"]:
        return reply
    data = reply["data"]
    remote_sock = data.get("vnc_socket")
    if not remote_sock:
        raise HarnessError(
            "E_CONN",
            "No active VNC display socket on daemon (start daemon with --display gui)",
        )
    stop_ping = threading.Event()

    def keepalive():
        while not stop_ping.wait(30):
            try:
                SocketClient(client.path, client.host, timeout=10).call(
                    "daemon.display", {"action": "ping", "ttl": 90}
                )
            except Exception:
                pass

    endpoint = (
        nullcontext(Path(remote_sock))
        if client.host == "local"
        else ssh_tunnel(client.host, PurePosixPath(remote_sock), timeout=15)
    )
    with endpoint as local_sock:
        # Initial viewer lease before announcing readiness.
        client.call("daemon.display", {"action": "ping", "ttl": 90})
        pinger = threading.Thread(target=keepalive, daemon=True)
        pinger.start()
        try:
            ready = response(
                "daemon.display",
                start,
                {**data, "local_socket": str(local_sock), "profile": profile},
            )
            sys.stdout.write(json_line(ready) + "\n")
            sys.stdout.flush()
            while True:
                if not sys.stdin.buffer.read(1):
                    break
        finally:
            stop_ping.set()
    return response("daemon.display", start, {"closed": True})


def invoke(profile: str, method: str, params: dict, work_dir: str | None = None) -> dict:
    """Bootstrap a local service on explicit start. Other calls use the selected socket."""
    start = monotonic()
    try:
        if method == "daemon.profiles":
            return list_profiles()
        saved = session_path(profile).exists() and work_dir is None
        if saved:
            session = _load_session(profile)
            client = _client_from_session(session)
            directory = (
                Path(session["work_dir"])
                if session["host"] == "local"
                else PurePosixPath(session["work_dir"])
            )
        else:
            directory = Path(work_dir or ".").expanduser().resolve()
            client = SocketClient(default_socket(directory))

        if method == "daemon.display" and params.get("action") == "tunnel":
            if not saved:
                raise HarnessError("E_CONN", "Run vh daemon start or vh connect first")
            return _display_tunnel(profile, client, bool(params.get("ensure", True)))
        if method == "daemon.start" and client.host == "local":
            if params.get("idle_timeout", 1800) <= 0:
                raise HarnessError("E_CONN", "Expected a positive idle timeout")
            _start_local(Path(directory), profile)
            client = load_client(profile)
        elif method == "daemon.status" and client.host == "local" and (
            os.name == "nt" or not Path(client.path).exists()
        ):
            return response(method, start, {"running": False, "virtuoso_pid": None, "version": __version__})
        elif not saved:
            raise HarnessError("E_CONN", "Run vh daemon start or vh connect first")
        # Allow the first OA request to bootstrap Virtuoso before its execution timeout.
        client.timeout = 90 + max(0, params.get("timeout", 30))
        if method == "snap.layout":
            client.timeout += 90  # XStream runs after the OA lookup.
        elif method == "sim.sweep":
            client.timeout = max(client.timeout, 60 + max(0, float(params.get("timeout", 180))))
        return client.call(method, params)
    except HarnessError as exc:
        return response(method, start, error=exc)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return response(method, start, error=HarnessError("E_CONN", str(exc)))
