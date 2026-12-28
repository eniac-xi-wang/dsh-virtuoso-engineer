"""Send exactly one request over a local Unix socket or forwarded SSH tunnel."""

import os
import socket
import stat
import subprocess
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from time import monotonic

from ..core.protocol import HarnessError, Request, read_response, response
from .artifact_stream import receive
from .ssh_tunnel import parse_tcp_endpoint, ssh_tunnel


@contextmanager
def _open_stream(target: Path | PurePosixPath | str, timeout: float):
    tcp = parse_tcp_endpoint(target)
    if tcp is not None:
        with socket.create_connection(tcp, timeout=timeout) as sock:
            sock.settimeout(timeout)
            yield sock
        return
    if not hasattr(socket, "AF_UNIX"):
        raise HarnessError(
            "E_CONN", "Local Unix sockets are unsupported on this platform; connect via SSH."
        )
    local_path = Path(target)
    info = local_path.stat()
    if hasattr(os, "getuid") and (
        info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise HarnessError("E_CONN", f"Expected a private 0600 socket at {local_path}")
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(timeout)
        sock.connect(str(local_path))
        yield sock


@dataclass
class SocketClient:
    path: Path | PurePosixPath | str
    host: str = "local"
    timeout: float = 15

    def call(self, method: str, params: dict | None = None) -> dict:
        start = monotonic()
        endpoint = (
            nullcontext(self.path)
            if self.host == "local"
            else ssh_tunnel(self.host, self.path, self.timeout)
        )
        try:
            frame = Request(method, params if params is not None else {}).encode()
            with endpoint as target, _open_stream(target, self.timeout) as sock:
                sock.sendall(frame)
                with sock.makefile("rb") as stream:
                    reply = read_response(stream, method)
                    if (
                        reply["ok"]
                        and method.startswith("snap.")
                        and "artifact_id" in reply["data"]
                    ):
                        receive(stream, reply["data"])
                    return reply
        except HarnessError as exc:
            return response(method, start, error=exc)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
            return response(method, start, error=HarnessError("E_CONN", str(exc)))
