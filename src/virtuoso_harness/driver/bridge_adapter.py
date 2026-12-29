"""One authenticated upstream RAMIC bridge for a private Virtuoso process."""

import os
import pwd
import secrets
import socket
import sys
from pathlib import Path
from time import monotonic, sleep

from virtuoso_bridge import VirtuosoClient, daemon_auth
from virtuoso_bridge.models import ExecutionStatus
from virtuoso_bridge.virtuoso.basic import resources
from virtuoso_bridge.virtuoso.ops import q

from ..core.protocol import HarnessError
from ..output import parse_skill_value, redact_value

SKILL = Path(__file__).parent / "skill"
RAMIC = Path(resources.__file__).parent


def _literal(value):
    if isinstance(value, (tuple, list)):
        return "list(" + " ".join(map(_literal, value)) + ")"
    if isinstance(value, bool):
        return "t" if value else "nil"
    if isinstance(value, (int, float)):
        return repr(value)
    return "nil" if value is None else q(value)


def call(bridge, operation, *args):
    result = bridge.execute(f"vhRun('{operation} {_literal(args)})")
    if not isinstance(result, list) or len(result) != 2:
        raise HarnessError("E_SKILL", f"Incomplete result from {operation}")
    code, data = result
    if code != "ok":
        raise HarnessError(code, data)
    return data


class SessionLost(HarnessError):
    """Discard a private CIW whose next request may block or reach a different peer."""


class Bridge:
    def __init__(self, run: Path, recorder=None):
        self.recorder = recorder
        # Fixed loopback mode also works on hosts without /proc-based registration.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.token = secrets.token_hex(32)
        self.token_path = run / "bridge_token"
        self.token_path.write_text(self.token + "\n")
        self.token_path.chmod(0o600)
        self.client = VirtuosoClient(port=self.port, daemon_token=self.token, log_to_ciw=False)
        self.instance = None
        self.pid = None

    def environment(self, extra: dict[str, str] | None = None):
        env = os.environ.copy()
        for name in ("RB_AUTO_PORT", "RB_ALLOW_UNAUTHENTICATED", "VB_ALLOW_UNAUTHENTICATED_DAEMON"):
            env.pop(name, None)
        env.update(
            RB_PORT=str(self.port),
            RB_TOKEN_PATH=str(self.token_path),
            RB_LISTEN_ALL="0",
            RB_IDENTITY_PATH="",
            RB_PYTHON_PATH=sys.executable,
            RB_DAEMON_PATH=str(RAMIC / "ramic_bridge_daemon.py"),
            VH_BRIDGE_IL=str(RAMIC / "ramic_bridge.il"),
            VH_INSPECT_IL=str(SKILL / "inspect_helpers.il"),
        )
        if extra:
            env.update(extra)
        if env.get("DISPLAY") and env.get("VH_DISPLAY_MODE") != "gui":
            env.setdefault("CDS_NOGRAPH_DISPLAY", env["DISPLAY"])
        return env

    def verify_session(self, process, timeout=60):
        deadline = monotonic() + timeout
        while process.poll() is None and monotonic() < deadline:
            try:
                caps = self.client._ensure_daemon_capabilities(deadline, refresh=True)
            except ConnectionRefusedError:
                sleep(0.15)
                continue
            except (OSError, daemon_auth.DaemonAuthError, RuntimeError) as exc:
                raise HarnessError("E_CONN", "RAMIC capability handshake failed") from exc
            pid = caps.get("virtuoso_pid")
            if caps.get("auth") != "on" or not caps.get("daemon_instance") or not pid:
                raise HarnessError("E_CONN", "Missing signed RAMIC identity")
            if os.getpgid(pid) != process.pid:
                raise HarnessError("E_CONN", "Unexpected Virtuoso process group")
            user = pwd.getpwuid(os.getuid()).pw_name
            probe = self.execute(
                'list(or(getShellEnvVar("USER") getShellEnvVar("LOGNAME")) ipcGetPid() 1+1 '
                "isCallable('vhSafeEval) isCallable('vhCell))",
                timeout=5,
            )
            if probe != [user, pid, 2, True, True]:
                raise HarnessError("E_CONN", "Virtuoso user, PID or SKILL health probe failed")
            self.pid, self.instance = pid, caps["daemon_instance"]
            return
        log = self.token_path.parent / "startup.log"
        log_text = log.read_text(errors="replace") if log.is_file() else ""
        if "DB-320001" in log_text:
            raise HarnessError("E_LOCK", f"Cadence license checkout failed. See {log}")
        if "libstdbuf.so" in log_text or "stdbuf:" in log_text:
            raise HarnessError(
                "E_CONN",
                f"RAMIC bridge failed because stdbuf/libstdbuf.so is unavailable in the Virtuoso environment "
                f"(bind /usr/libexec if using bwrap/compat). See {log}",
            )
        reason = "startup timeout" if process.poll() is None else f"exit {process.returncode}"
        raise HarnessError("E_CONN", f"Virtuoso {reason}. See {log}")

    def _invoke(self, expression, timeout):
        result = self.client.execute_skill(expression, timeout=timeout, retry_connect=False)
        if self.recorder:
            self.recorder.capture(expression, result, self.token)
        return result

    def execute(self, expression: str, timeout: float = 30):
        result = self._invoke(expression, timeout)
        if result.status != ExecutionStatus.SUCCESS:
            detail = redact_value(" ".join(result.errors or ["SKILL execution failed"]), self.token)
            if detail.startswith(("Socket timeout", "SKILL execution timeout")):
                raise SessionLost("E_SKILL", detail)
            if detail.startswith(
                ("Connection refused", "Bridge authentication failed", "Empty response")
            ):
                raise SessionLost("E_CONN", detail)
            raise HarnessError("E_SKILL", detail)
        return parse_skill_value(result.output)

    def request_exit(self):
        self._invoke("exit()", 2)

    def close(self):
        self.client.close()
        self.token_path.unlink(missing_ok=True)
