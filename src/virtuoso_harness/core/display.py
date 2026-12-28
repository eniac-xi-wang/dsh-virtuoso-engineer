"""Private X11 + VNC display lifecycle for GUI-backed Virtuoso sessions."""

import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
from hashlib import blake2s
from pathlib import Path
from time import monotonic, sleep

from .protocol import HarnessError

logger = logging.getLogger(__name__)

_GEOMETRY_RE = re.compile(r"^([1-9]\d{2,3})x([1-9]\d{2,3})$")
_MAX_UNIX_SOCKET_BYTES = 98
_FONT_DIRS = (
    "/usr/share/fonts/X11/misc",
    "/usr/share/fonts/X11/75dpi",
    "/usr/share/fonts/X11/100dpi",
)


def _valid_geometry(geometry: str) -> str:
    match = _GEOMETRY_RE.fullmatch(geometry)
    if not match:
        raise HarnessError("E_CONN", f"Invalid display geometry: {geometry}")
    width, height = int(match.group(1)), int(match.group(2))
    if not (320 <= width <= 4096 and 240 <= height <= 2160):
        raise HarnessError("E_CONN", f"Display geometry out of range: {geometry}")
    return geometry


def _pick_display() -> str:
    for number in range(50, 200):
        if not Path(f"/tmp/.X11-unix/X{number}").exists() and not Path(f"/tmp/.X{number}-lock").exists():
            return f":{number}"
    raise HarnessError("E_CONN", "No free X11 display number available (:50-:199)")


def _font_path() -> str | None:
    found = [d for d in _FONT_DIRS if Path(d).is_dir()]
    return ",".join([*found, "built-ins"]) if found else None


def _terminate(proc: subprocess.Popen | None) -> None:
    if not proc or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=2)
        except OSError:
            pass
    except OSError:
        pass


def _short_vnc_socket(run: Path, preferred: Path | None) -> Path:
    """Keep the RFB Unix socket path safely within Linux/macOS AF_UNIX sun_path limits."""
    candidate = preferred or (run / "vnc.sock")
    if len(os.fsencode(candidate)) <= _MAX_UNIX_SOCKET_BYTES:
        return candidate
    runtime = Path(f"/tmp/vh-{os.getuid()}")
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    if runtime.is_symlink() or runtime.stat().st_uid != os.getuid():
        raise HarnessError("E_CONN", f"Unsafe private runtime directory for VNC socket: {runtime}")
    tag = blake2s(os.fsencode(run.resolve()), digest_size=8).hexdigest()
    short = runtime / f"vnc-{tag}.sock"
    if len(os.fsencode(short)) > _MAX_UNIX_SOCKET_BYTES:
        raise HarnessError("E_CONN", f"VNC socket path exceeds AF_UNIX limit: {short}")
    return short


def _write_fluxbox_config(run: Path) -> Path:
    """Configure Fluxbox for a clean borderless fullscreen Virtuoso canvas without toolbar chrome."""
    fb = run / "fluxbox"
    fb.mkdir(mode=0o700, parents=True, exist_ok=True)
    apps = fb / "apps"
    keys = fb / "keys"
    init = fb / "init"
    apps.write_text(
        "# Keep CIW / log windows in the bottom layer so editor windows fill the viewport.\n"
        "[app] (title=.*Log:.*)\n"
        "  [Layer] {Bottom}\n"
        "  [Maximized] {no}\n"
        "[end]\n"
        "\n"
        "# Maximize normal top-level application windows borderlessly so Schematic/Layout fills\n"
        "# the entire VNC canvas and follows every RandR resize automatically.\n"
        "[app] (name=.*)\n"
        "  [Maximized] {yes}\n"
        "  [Deco] {NONE}\n"
        "[end]\n"
        "\n"
        "# Keep transient forms/dialogs (e.g. Edit Object Properties in human takeover) floating.\n"
        "[transient] (name=.*)\n"
        "  [Maximized] {no}\n"
        "  [Deco] {NORMAL}\n"
        "[end]\n",
        encoding="utf-8",
    )
    keys.write_text(
        "Mod1 Tab :NextWindow {groups} (workspace=[current])\n"
        "Mod1 Shift Tab :PrevWindow {groups} (workspace=[current])\n"
        "Mod1 F10 :Maximize\n"
        "Mod1 F4 :Close\n",
        encoding="utf-8",
    )
    init.write_text(
        "session.screen0.toolbar.visible: false\n"
        "session.screen0.toolbar.autoHide: true\n"
        "session.screen0.slit.autoHide: true\n"
        "session.screen0.workspaces: 1\n"
        "session.screen0.fullMaximization: true\n"
        "session.screen0.maxDisableResize: false\n"
        "session.screen0.maxDisableMove: false\n"
        "session.screen0.focusModel: ClickToFocus\n"
        "session.screen0.autoRaise: false\n"
        "session.screen0.windowPlacement: RowSmartPlacement\n"
        f"session.appsFile: {apps}\n"
        f"session.keyFile: {keys}\n",
        encoding="utf-8",
    )
    return init


def _write_openbox_config(run: Path) -> Path:
    """Configure Openbox for a clean borderless fullscreen Virtuoso canvas."""
    ob = run / "openbox"
    ob.mkdir(mode=0o700, parents=True, exist_ok=True)
    rc = ob / "rc.xml"
    rc.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<openbox_config xmlns="http://openbox.org/3.4/rc">\n'
        '  <desktops><number>1</number></desktops>\n'
        '  <applications>\n'
        '    <application type="normal">\n'
        '      <decor>no</decor>\n'
        '      <maximized>yes</maximized>\n'
        '    </application>\n'
        '    <application title="*Log:*">\n'
        '      <layer>below</layer>\n'
        '      <maximized>no</maximized>\n'
        '      <decor>yes</decor>\n'
        '    </application>\n'
        '  </applications>\n'
        '</openbox_config>\n',
        encoding="utf-8",
    )
    return rc


class DisplayServer:
    """Own a private X11 server, optional lightweight WM, and 0600 RFB Unix socket."""

    def __init__(self, run: Path, geometry: str = "1440x900", vnc_socket: Path | None = None):
        self.run = run
        self.geometry = _valid_geometry(geometry)
        self.display = ""
        self.backend = ""
        self.wm_name: str | None = None
        self.vnc_socket = _short_vnc_socket(run, vnc_socket)
        self.xauth: Path | None = None
        self._xserver: subprocess.Popen | None = None
        self._vnc: subprocess.Popen | None = None
        self._wm: subprocess.Popen | None = None

    def _create_xauth(self, display: str) -> Path | None:
        if os.getenv("VH_XAUTH") == "0":
            return None
        xauth_bin = shutil.which("xauth")
        if not xauth_bin:
            return None
        path = self.run / "Xauthority"
        path.touch(mode=0o600, exist_ok=True)
        path.chmod(0o600)
        cookie = secrets.token_hex(16)
        result = subprocess.run(
            [xauth_bin, "-f", str(path), "add", display, ".", cookie],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=5,
        )
        if result.returncode != 0:
            path.unlink(missing_ok=True)
            return None
        return path

    def _spawn(self, argv: list[str], log_name: str, env: dict[str, str]) -> subprocess.Popen:
        with (self.run / log_name).open("wb") as log:
            return subprocess.Popen(
                argv,
                cwd=self.run,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

    def _wait_ready(self, number: str, *, need_vnc: bool, timeout: float = 10.0) -> None:
        x11_sock = Path(f"/tmp/.X11-unix/X{number}")
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            if self._xserver and self._xserver.poll() is not None:
                log = self.run / "display.log"
                detail = log.read_text(errors="replace").strip()[-300:] if log.is_file() else ""
                raise HarnessError("E_CONN", f"Display server exited early: {detail}")
            if self._vnc and self._vnc.poll() is not None:
                log = self.run / "vnc.log"
                detail = log.read_text(errors="replace").strip()[-300:] if log.is_file() else ""
                raise HarnessError("E_CONN", f"VNC server exited early: {detail}")
            if x11_sock.exists() and (not need_vnc or self.vnc_socket.is_socket()):
                if need_vnc:
                    self.vnc_socket.chmod(0o600)
                return
            sleep(0.05)
        raise HarnessError("E_CONN", f"Timed out waiting for display {self.display}")

    def start(self) -> None:
        self.display = _pick_display()
        number = self.display.lstrip(":")
        self.vnc_socket.unlink(missing_ok=True)
        self.xauth = self._create_xauth(self.display)
        env = os.environ.copy()
        env["DISPLAY"] = self.display
        if self.xauth:
            env["XAUTHORITY"] = str(self.xauth)

        preferred = os.getenv("VH_VNC_BACKEND", "auto").lower()
        xvnc = os.getenv("VH_XVNC") or shutil.which("Xtigervnc") or shutil.which("Xvnc")
        xvfb = os.getenv("VH_XVFB") or shutil.which("Xvfb")
        x11vnc = os.getenv("VH_X11VNC") or shutil.which("x11vnc")
        fonts = _font_path()

        try:
            if preferred in ("auto", "xtigervnc", "xvnc") and xvnc:
                self.backend = "xtigervnc"
                argv = [
                    xvnc,
                    self.display,
                    "-rfbport",
                    "-1",
                    "-rfbunixpath",
                    str(self.vnc_socket),
                    "-rfbunixmode",
                    "0600",
                    "-SecurityTypes",
                    "None",
                    "-geometry",
                    self.geometry,
                    "-depth",
                    "24",
                    "-nolisten",
                    "tcp",
                    "-noreset",
                ]
                if self.xauth:
                    argv += ["-auth", str(self.xauth)]
                if fonts:
                    argv += ["-fp", fonts]
                self._xserver = self._spawn(argv, "display.log", env)
                self._wait_ready(number, need_vnc=True)
            elif xvfb:
                self.backend = "xvfb+x11vnc" if x11vnc else "xvfb"
                argv = [
                    xvfb,
                    self.display,
                    "-screen",
                    "0",
                    f"{self.geometry}x24",
                    "-nolisten",
                    "tcp",
                    "-noreset",
                ]
                if self.xauth:
                    argv += ["-auth", str(self.xauth)]
                if fonts:
                    argv += ["-fp", fonts]
                self._xserver = self._spawn(argv, "display.log", env)
                self._wait_ready(number, need_vnc=False)
                if x11vnc:
                    vargv = [
                        x11vnc,
                        "-display",
                        self.display,
                        "-rfbport",
                        "0",
                        "-unixsock",
                        str(self.vnc_socket),
                        "-nopw",
                        "-forever",
                        "-shared",
                        "-noxdamage",
                    ]
                    if self.xauth:
                        vargv += ["-auth", str(self.xauth)]
                    self._vnc = self._spawn(vargv, "vnc.log", env)
                    self._wait_ready(number, need_vnc=True)
            else:
                raise HarnessError(
                    "E_CONN",
                    "No GUI display backend found (expected Xtigervnc/Xvnc or Xvfb on PATH)",
                )

            wm_bin = os.getenv("VH_WM") or shutil.which("fluxbox") or shutil.which("openbox")
            if wm_bin:
                self.wm_name = Path(wm_bin).name
                wm_argv = [wm_bin]
                if "fluxbox" in self.wm_name.lower():
                    wm_argv += ["-rc", str(_write_fluxbox_config(self.run))]
                elif "openbox" in self.wm_name.lower():
                    wm_argv += ["--config-file", str(_write_openbox_config(self.run))]
                self._wm = self._spawn(wm_argv, "wm.log", env)
                sleep(0.35)
        except Exception:
            self.stop()
            raise

    def env(self) -> dict[str, str]:
        extra = {
            "DISPLAY": self.display,
            "VH_DISPLAY_GEOMETRY": self.geometry,
            "VH_WM_ACTIVE": "1" if self._wm and self._wm.poll() is None else "0",
        }
        if self.xauth:
            extra["XAUTHORITY"] = str(self.xauth)
        return extra

    def alive(self) -> bool:
        return bool(self._xserver and self._xserver.poll() is None)

    def info(self) -> dict:
        return {
            "active": self.alive(),
            "backend": self.backend,
            "display": self.display,
            "vnc_socket": str(self.vnc_socket) if self.vnc_socket.is_socket() else None,
            "geometry": self.geometry,
            "wm": self.wm_name if self._wm and self._wm.poll() is None else None,
        }

    def stop(self) -> None:
        _terminate(self._wm)
        _terminate(self._vnc)
        _terminate(self._xserver)
        self._wm = self._vnc = self._xserver = None
        self.vnc_socket.unlink(missing_ok=True)
        if self.xauth:
            self.xauth.unlink(missing_ok=True)
            self.xauth = None
