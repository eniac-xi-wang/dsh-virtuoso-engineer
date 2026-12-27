"""Serial Unix socket dispatcher. Run in the target project directory with -m."""

import fcntl
import logging
import os
import signal
from pathlib import Path
from shutil import copyfileobj
from socketserver import StreamRequestHandler, UnixStreamServer
from time import monotonic
from uuid import uuid4

from .daemon import Daemon
from .journal import record
from .protocol import Artifact, HarnessError, Request, default_socket, encode_response, response

logger = logging.getLogger(__name__)


def state_dir(path: Path) -> Path:
    root = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
    return root / "vh" / "servers" / path.stem


class _Handler(StreamRequestHandler):
    timeout = 30

    def handle(self):
        start, req = monotonic(), Request("")
        daemon = self.server.daemon
        workspace = daemon.sandbox.name
        recordings = daemon.recorder.count if daemon.recorder else 0
        body = None
        try:
            req = Request.read(self.rfile)
            data = self.server.dispatch(req)
            if isinstance(data, Artifact):
                body = data.body
                size = body.stat().st_size if isinstance(body, Path) else len(body)
                data = dict(data.metadata, artifact_id=uuid4().hex, byte_count=size)
            reply = response(req.method, start, data)
        except HarnessError as exc:
            reply = response(req.method, start, error=exc)
        except Exception:
            logger.exception("Request failed")
            error = HarnessError("E_CONN", "Server failed to process request")
            reply = response(req.method, start, error=error)
        reply["meta"].update(
            workspace=daemon.sandbox.name or workspace,
            recorded=bool(daemon.recorder and daemon.recorder.count > recordings),
        )
        record(daemon.state / "journal.jsonl", req.params, reply)
        self.wfile.write(encode_response(reply))
        if reply["ok"] and isinstance(body, Path):
            with body.open("rb") as source:
                copyfileobj(source, self.wfile)
        elif reply["ok"] and body:
            self.wfile.write(body)


class SocketServer(UnixStreamServer):
    timeout = 0.5

    def __init__(self, path: Path | None = None, *, work_dir: Path | None = None, handlers=None):
        self.work_dir = (work_dir or Path.cwd()).resolve()
        self.path = path or default_socket(self.work_dir)
        self.handlers = handlers or {}
        self._bound = False
        state = state_dir(self.path)
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.daemon = Daemon(self.work_dir, state, self.path.parent)
        super().__init__(str(self.path), _Handler)

    def server_bind(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        mask = os.umask(0o177)
        try:
            super().server_bind()
            self._bound = True
            self.path.chmod(0o600)
        finally:
            os.umask(mask)

    def server_close(self):
        super().server_close()
        if self._bound:
            self._bound = False
            self.path.unlink(missing_ok=True)
            self.daemon.stop_session()

    def handle_error(self, request, client_address):
        logger.exception("Socket request failed")

    def dispatch(self, request: Request) -> object:
        if request.method == "connect":
            return {"pid": os.getpid(), "work_dir": str(self.work_dir), "socket": str(self.path)}
        if handler := self.handlers.get(request.method):
            return handler(request.params)
        return self.daemon.dispatch(request)

    def run(self):
        def stop(signum, frame):
            self.daemon.stopping = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        while not self.daemon.stopping:
            self.handle_request()
            self.daemon.reap_idle()


def serve():
    os.umask(0o077)
    path = default_socket(Path.cwd())
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.parent.stat().st_uid != os.getuid():
        raise HarnessError("E_CONN", "Expected a private user runtime directory")
    state = state_dir(path)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    logging.basicConfig(filename=state / "daemon.log", level=logging.INFO)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if path.is_socket() and path.stat().st_uid == os.getuid():
            path.unlink()
        with SocketServer(path) as server:
            server.run()


if __name__ == "__main__":
    serve()
