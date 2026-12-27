"""Send exactly one request over a local or forwarded Unix stream."""

import os
import socket
import stat
import subprocess
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from ..core.protocol import HarnessError, Request, read_response, response
from .artifact_stream import receive
from .ssh_tunnel import ssh_tunnel


@dataclass
class SocketClient:
    path: Path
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
            with endpoint as path, socket.socket(socket.AF_UNIX) as sock:
                info = path.stat()
                if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
                    raise HarnessError("E_CONN", f"Expected a private 0600 socket at {path}")
                sock.settimeout(self.timeout)
                sock.connect(str(path))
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
