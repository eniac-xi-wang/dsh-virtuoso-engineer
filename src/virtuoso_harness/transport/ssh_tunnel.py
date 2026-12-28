"""OpenSSH forwarding to a remote Unix socket, scoped to the caller's lifetime.

Uses local AF_UNIX stream-local forwarding on POSIX (reusing ControlMaster when
available) and loopback TCP forwarding (`tcp://127.0.0.1:<port>`) on Windows
(or when `VH_TUNNEL_TRANSPORT=tcp` is set for testing).
"""

import os
import queue
import re
import select
import socket
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from time import sleep

from ..core.protocol import HarnessError

_TCP_ENDPOINT_RE = re.compile(r"^tcp://(127\.0\.0\.1|localhost):(\d+)$")


def parse_tcp_endpoint(endpoint: Path | PurePosixPath | str) -> tuple[str, int] | None:
    match = _TCP_ENDPOINT_RE.fullmatch(str(endpoint))
    if not match:
        return None
    port = int(match.group(2))
    if not (1 <= port <= 65535):
        return None
    return match.group(1), port


def _use_tcp_tunnel() -> bool:
    return os.name == "nt" or os.getenv("VH_TUNNEL_TRANSPORT", "").lower() == "tcp"


def _no_window_kwargs() -> dict:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def _detached_popen_kwargs() -> dict:
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
            subprocess, "CREATE_NO_WINDOW", 0
        )
        return {"creationflags": flags}
    return {"start_new_session": True}


def _ssh(host: str) -> list[str]:
    if not host or host.startswith("-") or any(c.isspace() for c in host):
        raise HarnessError("E_CONN", "Invalid SSH destination")
    args = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes"]
    if config := os.getenv("VH_SSH_CONFIG"):
        args += ["-F", config]
    return args


def _readline_timeout(stream, timeout: float) -> bytes:
    if os.name != "nt":
        if not select.select([stream], [], [], timeout)[0]:
            raise HarnessError("E_CONN", "SSH forwarding timed out")
        return stream.readline()
    result: queue.Queue[bytes | BaseException] = queue.Queue(maxsize=1)

    def _reader():
        try:
            result.put(stream.readline())
        except BaseException as exc:  # pragma: no cover - defensive pipe cleanup
            result.put(exc)

    threading.Thread(target=_reader, daemon=True).start()
    try:
        item = result.get(timeout=timeout)
    except queue.Empty as exc:
        raise HarnessError("E_CONN", "SSH forwarding timed out") from exc
    if isinstance(item, BaseException):
        raise item
    return item


def remote_dirs(host: str, timeout: float) -> tuple[PurePosixPath, PurePosixPath]:
    """Read remote defaults once. No user-supplied path enters a shell command."""
    command = r'''printf '%s\n' "$HOME" "${XDG_RUNTIME_DIR:-/tmp/vh-$(id -u)}"'''
    result = subprocess.run(
        [*_ssh(host), host, command],
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        **_no_window_kwargs(),
    )
    if result.returncode:
        raise HarnessError("E_CONN", result.stderr.strip() or "SSH lookup failed")
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        raise HarnessError("E_CONN", "Unexpected SSH home/runtime lookup output")
    home, runtime = lines[-2], lines[-1]
    return PurePosixPath(home), PurePosixPath(runtime)


@contextmanager
def ssh_tunnel(host: str, remote: Path | PurePosixPath | str, timeout: float) -> Iterator[Path | str]:
    """Closing the caller or killing it delivers EOF to the tunnel guard."""
    remote_str = remote.as_posix() if isinstance(remote, (Path, PurePosixPath)) else str(remote)
    cmd = [sys.executable, "-m", "virtuoso_harness.transport.ssh_tunnel", host, remote_str]
    with (
        tempfile.TemporaryFile() as errors,
        subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
            **_detached_popen_kwargs(),
        ) as guard,
    ):
        try:
            raw = _readline_timeout(guard.stdout, timeout).strip()
            if not raw:
                raise HarnessError("E_CONN", "SSH forwarding failed")
            text = os.fsdecode(raw)
            yield text if parse_tcp_endpoint(text) is not None else Path(text)
        except (OSError, HarnessError) as exc:
            errors.seek(0)
            detail = errors.read().decode("utf-8", errors="replace").strip()
            if detail:
                raise HarnessError("E_CONN", f"{exc}: {detail}") from exc
            raise
        finally:
            try:
                if guard.stdin:
                    guard.stdin.close()
            except OSError:
                pass


def _ready_unix(local: Path) -> None:
    local.chmod(0o600)
    sys.stdout.write(f"{local}\n")
    sys.stdout.flush()


def _ready_tcp(port: int) -> None:
    sys.stdout.write(f"tcp://127.0.0.1:{port}\n")
    sys.stdout.flush()


def _pick_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _is_loopback_port_listening(port: int) -> bool:
    """Detect whether ssh has bound 127.0.0.1:<port> without sending traffic to the remote socket."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", port))
        return False
    except OSError:
        return True
    finally:
        probe.close()


def _watch_stdin_eof() -> threading.Event:
    closed = threading.Event()

    def _wait():
        try:
            while sys.stdin.buffer.read(1):
                pass
        except OSError:
            pass
        finally:
            closed.set()

    threading.Thread(target=_wait, daemon=True).start()
    return closed


def _supervise_tcp(host: str, remote: str) -> int:
    """Forward a loopback TCP port to a remote Unix socket (Windows OpenSSH & TCP mode)."""
    ssh = _ssh(host)
    port = _pick_free_loopback_port()
    cmd = [
        *ssh,
        "-S",
        "none",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ForkAfterAuthentication=no",
        "-o",
        "ControlPersist=no",
        "-N",
        "-L",
        f"127.0.0.1:{port}:{remote}",
        host,
    ]
    stdin_closed = _watch_stdin_eof()
    with subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        **_no_window_kwargs(),
    ) as child:
        ready = False
        try:
            while not stdin_closed.is_set():
                if child.poll() is not None:
                    return int(child.returncode or 0)
                if not ready and _is_loopback_port_listening(port):
                    _ready_tcp(port)
                    ready = True
                stdin_closed.wait(0.2 if ready else 0.02)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    child.kill()
    return 0


def _supervise_unix(host: str, remote: str) -> int:
    """Own the socket directory. Reuse an existing master without starting a shell."""
    ssh = _ssh(host)
    with tempfile.TemporaryDirectory(prefix="vh-", dir="/tmp") as directory:
        local = Path(directory) / "forward.sock"
        forward = ["-L", f"{local}:{remote}", host]
        shared = subprocess.run(
            [*ssh, "-O", "forward", *forward],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        # Some OpenSSH versions report a mux refusal on stderr but still exit 0.
        if shared.returncode == 0 and local.is_socket():
            try:
                _ready_unix(local)
                select.select([sys.stdin], [], [])
            finally:
                subprocess.run(
                    [*ssh, "-O", "cancel", *forward], stdin=subprocess.DEVNULL, timeout=3
                )
            return 0

        # No master. Keep this ssh in the foreground so it can always be reaped.
        cmd = [
            *ssh,
            "-S",
            "none",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "StreamLocalBindMask=0177",
            "-o",
            "ForkAfterAuthentication=no",
            "-o",
            "ControlPersist=no",
            "-N",
            *forward,
        ]
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL) as child:
            ready = False
            try:
                while not select.select([sys.stdin], [], [], 0.2 if ready else 0.02)[0]:
                    if child.poll() is not None:
                        return int(child.returncode or 0)
                    if not ready and local.is_socket():
                        _ready_unix(local)
                        ready = True
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        child.kill()
        return 0


def _supervise(host: str, remote: str) -> int:
    if _use_tcp_tunnel():
        return _supervise_tcp(host, remote)
    return _supervise_unix(host, remote)


if __name__ == "__main__":
    raise SystemExit(_supervise(*sys.argv[1:]))
