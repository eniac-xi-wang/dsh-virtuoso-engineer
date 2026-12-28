"""Read-only environment preflight diagnostics for local or remote daemon hosts."""

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

from .. import __version__
from .display import _MAX_UNIX_SOCKET_BYTES, _short_vnc_socket


def _probe_bin(env_key: str, *names: str) -> dict:
    explicit = os.getenv(env_key) if env_key else None
    candidates = [explicit] if explicit else list(names)
    for item in candidates:
        if not item:
            continue
        found = item if Path(item).is_file() and os.access(item, os.X_OK) else shutil.which(item)
        if found:
            return {"ok": True, "path": str(found), "source": env_key if explicit else item}
    return {"ok": False, "path": None, "expected": candidates}


def _probe_stdbuf() -> dict:
    path = shutil.which("stdbuf")
    if not path:
        return {"ok": False, "path": None, "detail": "stdbuf not found on PATH"}
    try:
        proc = subprocess.run(
            [path, "-oL", "true"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            return {"ok": True, "path": path}
        detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:240]
        return {"ok": False, "path": path, "detail": detail}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "path": path, "detail": str(exc)}


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def diagnose(work_dir: Path, state: Path, runtime: Path) -> dict:
    """Inspect binaries, runtime limits, libraries and optional back-end tools without touching licenses."""
    vnc_sock = _short_vnc_socket(state, runtime / f"vnc-{state.name.removeprefix('vh-')}.sock")
    socket_bytes = len(os.fsencode(vnc_sock))

    cds_lib = work_dir / "cds.lib"
    checks = {
        "virtuoso": _probe_bin("VH_VIRTUOSO", "virtuoso"),
        "spectre": _probe_bin("VH_SPECTRE", "spectre"),
        "ocean": _probe_bin("VH_OCEAN", "ocean"),
        "strmout": _probe_bin("VH_STRMOUT", "strmout"),
        "display_xvnc": _probe_bin("VH_XVNC", "Xtigervnc", "Xvnc"),
        "display_xvfb": _probe_bin("VH_XVFB", "Xvfb"),
        "display_x11vnc": _probe_bin("VH_X11VNC", "x11vnc"),
        "window_manager": _probe_bin("VH_WM", "fluxbox", "openbox"),
        "xauth": _probe_bin("", "xauth"),
        "stdbuf": _probe_stdbuf(),
        "drc": _probe_bin("VH_DRC_CMD", "calibre", "pegasus", "pvs", "klayout"),
        "lvs": _probe_bin("VH_LVS_CMD", "calibre", "pegasus", "pvs", "klayout"),
        "pex": _probe_bin("VH_PEX_CMD", "calibre", "quantus", "qrc"),
    }

    gui_ready = checks["display_xvnc"]["ok"] or (
        checks["display_xvfb"]["ok"] and checks["display_x11vnc"]["ok"]
    )
    python_extras = {
        "pillow": _has_module("PIL"),
        "klayout": _has_module("klayout.db"),
    }
    docs_root = os.getenv("CADENCE_DOC_ROOT") or os.getenv("CDSHOME")

    warnings = []
    if not checks["virtuoso"]["ok"]:
        warnings.append("virtuoso binary not found on PATH (set VH_VIRTUOSO or add IC bin to PATH)")
    if not checks["stdbuf"]["ok"]:
        warnings.append(
            f"stdbuf self-test failed ({checks['stdbuf'].get('detail', 'missing')}): "
            "RAMIC bridge inside containers/bwrap needs /usr/libexec bound for libstdbuf.so"
        )
    if not gui_ready:
        warnings.append(
            "No GUI display backend found (install Xtigervnc/Xvnc or Xvfb+x11vnc for --display gui)"
        )
    if not cds_lib.is_file():
        warnings.append(
            f"No cds.lib in {work_dir}; create one or use `vh ws fork LIB --create-lib` to initialize a workspace"
        )
    if socket_bytes > _MAX_UNIX_SOCKET_BYTES:
        warnings.append(f"VNC socket path too long ({socket_bytes} bytes > {_MAX_UNIX_SOCKET_BYTES})")
    if not python_extras["pillow"]:
        warnings.append("Pillow missing on daemon host (needed for `vh snap wave` and `vh snap layout`)")
    if not python_extras["klayout"]:
        warnings.append("klayout.db missing on daemon host (`vh snap layout` will fall back to local render)")

    return {
        "version": __version__,
        "work_dir": str(work_dir),
        "state_dir": str(state),
        "runtime_dir": str(runtime),
        "cds_lib": {"exists": cds_lib.is_file(), "path": str(cds_lib)},
        "vnc_socket": {"path": str(vnc_sock), "bytes": socket_bytes, "ok": socket_bytes <= _MAX_UNIX_SOCKET_BYTES},
        "gui_ready": gui_ready,
        "docs_root": docs_root,
        "python_extras": python_extras,
        "checks": checks,
        "warnings": warnings,
        "ok": checks["virtuoso"]["ok"] and checks["stdbuf"]["ok"] and socket_bytes <= _MAX_UNIX_SOCKET_BYTES,
    }
