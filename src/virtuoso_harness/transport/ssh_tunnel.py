"""OpenSSH stream-local forwarding, scoped to the caller's lifetime."""

import os
import select
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..core.protocol import HarnessError


def _ssh(host: str) -> list[str]:
    if not host or host.startswith("-") or any(c.isspace() for c in host):
        raise HarnessError("E_CONN", "Invalid SSH destination")
    args = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes"]
    if config := os.getenv("VH_SSH_CONFIG"):
        args += ["-F", config]
    return args


def remote_dirs(host: str, timeout: float) -> tuple[Path, Path]:
    """Read remote defaults once. No user-supplied path enters a shell command."""
    command = r'''printf '%s\n' "$HOME" "${XDG_RUNTIME_DIR:-/tmp/vh-$(id -u)}"'''
    result = subprocess.run(
        [*_ssh(host), host, command],
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode:
        raise HarnessError("E_CONN", result.stderr.strip() or "SSH lookup failed")
    home, runtime = result.stdout.splitlines()[-2:]
    return Path(home), Path(runtime)


@contextmanager
def ssh_tunnel(host: str, remote: Path, timeout: float) -> Iterator[Path]:
    """Closing the caller or killing it delivers EOF to the tunnel guard."""
    cmd = [sys.executable, "-m", "virtuoso_harness.transport.ssh_tunnel", host, str(remote)]
    with (
        tempfile.TemporaryFile() as errors,
        subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
            start_new_session=True,
        ) as guard,
    ):
        try:
            if not select.select([guard.stdout], [], [], timeout)[0]:
                raise HarnessError("E_CONN", "SSH forwarding timed out")
            path = guard.stdout.readline().strip()
            if not path:
                raise HarnessError("E_CONN", "SSH forwarding failed")
            yield Path(os.fsdecode(path))
        except (OSError, HarnessError) as exc:
            errors.seek(0)
            detail = errors.read().decode(errors="replace").strip()
            if detail:
                raise HarnessError("E_CONN", f"{exc}: {detail}") from exc
            raise
        finally:
            guard.stdin.close()


def _ready(local: Path):
    local.chmod(0o600)
    sys.stdout.write(f"{local}\n")
    sys.stdout.flush()


def _supervise(host: str, remote: str) -> int:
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
                _ready(local)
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
                        return child.returncode
                    if not ready and local.is_socket():
                        _ready(local)
                        ready = True
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        child.kill()
        return 0


if __name__ == "__main__":
    raise SystemExit(_supervise(*sys.argv[1:]))
