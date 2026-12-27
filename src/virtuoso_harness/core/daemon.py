"""Per-project dispatcher and a lazy, single-license Virtuoso session."""

import fcntl
import logging
import os
import pwd
import signal
import socket
import subprocess
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic

from ..driver.bridge_adapter import SKILL, Bridge, SessionLost
from ..driver.oa_inspect import inspect_oa
from ..driver.skill_api import evaluate, search
from ..oob.streamout import LayoutCache
from .job_queue import JobQueue
from .protocol import HarnessError, Request
from .recorder import Recorder
from .sandbox import Sandbox

logger = logging.getLogger(__name__)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def unlock(root: Path, directory: str = ".") -> dict:
    """Only remove same-host, same-user LockStake records with a dead PID."""
    target = (root / directory).resolve()
    if not target.is_relative_to(root) or not target.is_dir():
        raise HarnessError("E_LOCK", "Select a directory inside the project")
    owner = pwd.getpwuid(os.getuid()).pw_name
    removed, kept = [], []
    for path in target.rglob("*.cdslck"):
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid():
                kept.append(str(path))
                continue
            fields = {}
            for line in path.read_text(errors="replace").splitlines():
                parts = line.split(None, 1)
                if len(parts) == 2:
                    fields[parts[0]] = parts[1].strip()
            pid = int(fields.get("ProcessIdentifier", "0"))
            if (
                fields.get("HostName") != socket.gethostname()
                or fields.get("LoginName") != owner
                or pid <= 0
                or _alive(pid)
            ):
                kept.append(str(path))
                continue
            for peer in path.parent.glob(f"*.cdslck.*.{pid}"):
                if not peer.is_symlink() and peer.samefile(path):
                    peer.unlink()
            path.unlink()
            removed.append(str(path))
        except (OSError, ValueError, OverflowError):
            kept.append(str(path))
    return {"removed": removed, "kept": kept}


class Daemon:
    def __init__(self, work_dir: Path, state: Path, runtime: Path):
        self.work_dir, self.state, self.runtime = work_dir, state, runtime
        self.idle_timeout = 1800
        self.last_use = monotonic()
        self.stopping = False
        self.sandbox = Sandbox(state)
        self.jobs = JobQueue(work_dir, state, runtime)
        self.layouts = LayoutCache(work_dir, state)
        self.recorder = None
        self.process = self.bridge = self.slot = None

    def _reserve(self):
        # Shared by all project sockets for this Unix user, including other vh processes.
        lock = (self.runtime / "vh-virtuoso.lock").open("a+")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lock.seek(0)
            previous = lock.read().strip()
            if previous and _alive(int(previous)):
                raise HarnessError("E_LOCK", f"Virtuoso PID {previous} still holds the slot")
        except BlockingIOError as exc:
            lock.close()
            raise HarnessError("E_LOCK", "Virtuoso license slot in use") from exc
        except Exception:
            lock.close()
            raise
        self.slot = lock

    def _start(self):
        self._reserve()
        try:
            run = Path(mkdtemp(prefix="session-", dir=self.state))
            self.bridge = Bridge(run, self.recorder)
            fifo = run / "stdin.fifo"
            os.mkfifo(fifo, 0o600)
            argv = [
                os.getenv("VH_VIRTUOSO", "virtuoso"),
                "-nograph",
                "-nocdsinit",
                "-log",
                str(run / "virtuoso.log"),
                "-restore",
                str(SKILL / "boot.il"),
            ]
            with (
                (run / "startup.log").open("wb") as log,
                open(os.open(fifo, os.O_RDWR), "rb", buffering=0) as stdin,
            ):
                self.process = subprocess.Popen(
                    argv,
                    cwd=self.work_dir,
                    env=self.bridge.environment(),
                    stdin=stdin,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    pass_fds=(self.slot.fileno(),),
                )
            self.slot.truncate(0)
            self.slot.write(str(self.process.pid))
            self.slot.flush()
            self.bridge.verify_session(self.process)
            self.sandbox.attach(self.bridge)
        except Exception as exc:
            self.stop_session()
            if isinstance(exc, HarnessError):
                raise
            raise HarnessError("E_CONN", f"Cannot start Virtuoso: {exc}") from exc

    def stop_session(self, *, graceful=True):
        proc = self.process
        if proc and proc.poll() is None:
            # An unreaped Popen child owns this private process group. Never signal a saved PID.
            if os.getpgid(proc.pid) != proc.pid:
                raise HarnessError("E_LOCK", "Cannot confirm ownership of Virtuoso process group")
            if graceful and self.bridge.instance:
                self.bridge.request_exit()
            try:
                proc.wait(timeout=2 if graceful and self.bridge.instance else 0)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=3)
        if self.bridge:
            run = self.bridge.token_path.parent
            self.bridge.close()
            (run / "stdin.fifo").unlink(missing_ok=True)
            # A forced exit can leave the private Virtuoso log locked.
            unlock(run)
        if self.slot:
            self.slot.truncate(0)
            self.slot.close()
        self.process = self.bridge = self.slot = None

    def reap_idle(self):
        if self.process and (
            self.process.poll() is not None or monotonic() - self.last_use >= self.idle_timeout
        ):
            logger.info("Releasing Virtuoso session")
            self.stop_session()

    def status(self):
        return {
            "running": not self.stopping,
            "pid": os.getpid(),
            "work_dir": str(self.work_dir),
            "virtuoso_pid": self.bridge.pid if self.bridge else None,
            "idle_timeout": self.idle_timeout,
            "journal": str(self.state / "journal.jsonl"),
            "record": str(self.recorder.path) if self.recorder else None,
            "workspace": self.sandbox.name,
        }

    def dispatch(self, request: Request):
        self.reap_idle()
        method, params = request.method, request.params
        if method == "daemon.start":
            seconds = params.get("idle_timeout", self.idle_timeout)
            if not isinstance(seconds, int) or seconds <= 0:
                raise HarnessError("E_CONN", "idle_timeout must be a positive integer")
            if directory := params.get("record"):
                try:
                    self.recorder = Recorder(
                        (self.work_dir / Path(directory).expanduser()).resolve()
                    )
                except OSError as exc:
                    raise HarnessError("E_CONN", f"Cannot open recording: {exc}") from exc
                if self.bridge:
                    self.bridge.recorder = self.recorder
            self.idle_timeout = seconds
            return self.status()
        if method == "daemon.status":
            return self.status()
        if method == "daemon.stop":
            self.stop_session()
            self.stopping = True
            return self.status()
        if method == "daemon.unlock":
            return unlock(self.work_dir, **params)
        if method == "api.search":
            return search(**params)
        if method in self.jobs.methods:
            return self.jobs.dispatch(method, params)
        workspace = method in {
            "ws.fork",
            "ws.diff",
            "ws.commit",
            "ws.rollback",
            "edit.set-param",
            "edit.patch",
        }
        if workspace:
            groups = self.sandbox.prepare(method, params)
        elif method == "snap.layout":
            plan = self.layouts.prepare(**params)
        elif method not in {"eval", "inspect.libs", "inspect.cells", "inspect.cell", "inspect.cdf"}:
            raise HarnessError("E_CONN", f"Unknown method: {method}")
        if method == "eval" and params.get("timeout", 30) <= 0:
            raise HarnessError("E_SKILL", "Expected a positive timeout")
        if not self.bridge and method != "ws.rollback":
            self._start()
        try:
            if workspace:
                return self.sandbox.run(self.bridge, method, params, groups)
            if method == "snap.layout":
                return self.layouts.snapshot(self.bridge, **plan)
            if method == "eval":
                return evaluate(self.bridge, **params)
            return inspect_oa(self.bridge, method, params)
        except SessionLost:
            self.stop_session(graceful=False)
            raise
        finally:
            self.last_use = monotonic()
