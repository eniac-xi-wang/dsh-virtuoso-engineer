"""Per-project dispatcher and a lazy, single-license Virtuoso session."""

import fcntl
import json
import logging
import os
import pwd
import signal
import socket
import subprocess
from collections import deque
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic, time

from .. import __version__
from ..driver.bridge_adapter import SKILL, Bridge, SessionLost, call
from ..driver.oa_inspect import inspect_oa
from ..driver.skill_api import evaluate, search
from ..oob.streamout import LayoutCache
from .display import DisplayServer, _valid_geometry
from .doctor import diagnose
from .job_queue import JobQueue
from .protocol import Artifact, HarnessError, Request
from .provenance import ProvenanceTracker
from .recorder import Recorder
from .sandbox import Sandbox

logger = logging.getLogger(__name__)

_AGENT_WRITE_METHODS = {
    "ws.new",
    "ws.use",
    "ws.delete-project",
    "ws.fork",
    "ws.snapshot",
    "ws.restore",
    "ws.branch",
    "ws.switch",
    "ws.commit",
    "ws.rollback",
    "edit.set-param",
    "edit.patch",
    "eval",
}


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
    resolved_root = root.resolve()
    target = (resolved_root / directory).resolve()
    if not target.is_relative_to(resolved_root) or not target.is_dir():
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
        self.display_mode = "headless"
        self.geometry = "1440x900"
        self.control_mode = "agent"
        self.controller: str | None = None
        self.auto_follow = True
        self.viewer_lease_until = 0.0
        self.focus: dict | None = None
        self._event_seq = 0
        self._events: deque[dict] = deque(maxlen=200)
        self.sandbox = Sandbox(state, work_dir)
        self.provenance = ProvenanceTracker(state)
        self.jobs = JobQueue(work_dir, state, runtime)
        self.layouts = LayoutCache(work_dir, state)
        self.recorder = None
        self.process = self.bridge = self.slot = self.display = None

    def _emit(self, kind: str, summary: str, **data) -> dict:
        self._event_seq += 1
        event = {
            "seq": self._event_seq,
            "ts": round(time(), 3),
            "kind": kind,
            "summary": summary,
            "data": data,
        }
        self._events.append(event)
        return event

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
            extra_env = {
                "VH_DISPLAY_MODE": self.display_mode,
                "VH_CONTROL_MODE": self.control_mode,
            }
            if self.display_mode == "gui":
                vnc_tag = self.state.name.removeprefix("vh-")
                vnc_sock = self.runtime / f"vnc-{vnc_tag}.sock"
                self.display = DisplayServer(run, geometry=self.geometry, vnc_socket=vnc_sock)
                self.display.start()
                extra_env.update(self.display.env())
            self.bridge = Bridge(run, self.recorder)
            fifo = run / "stdin.fifo"
            os.mkfifo(fifo, 0o600)
            argv = [os.getenv("VH_VIRTUOSO", "virtuoso")]
            if self.display_mode != "gui":
                argv.append("-nograph")
            argv += [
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
                    env=self.bridge.environment(extra_env),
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
            self._emit(
                "session",
                f"Virtuoso started ({self.display_mode}, PID {self.bridge.pid})",
                display_mode=self.display_mode,
                virtuoso_pid=self.bridge.pid,
            )
        except Exception as exc:
            try:
                self.stop_session(graceful=False)
            except Exception:
                logger.warning("Cleanup failed after Virtuoso startup error", exc_info=True)
            if isinstance(exc, HarnessError):
                raise
            raise HarnessError("E_CONN", f"Cannot start Virtuoso: {exc}") from exc

    def stop_session(self, *, graceful=True):
        proc = self.process
        bridge = self.bridge
        display = self.display
        slot = self.slot
        self.process = self.bridge = self.slot = self.display = None
        if self.control_mode == "human":
            self.control_mode = "agent"
            self.controller = None

        ownership_err: HarnessError | None = None
        try:
            if proc and proc.poll() is None:
                # An unreaped Popen child owns this private process group. Never signal a saved PID.
                if os.getpgid(proc.pid) != proc.pid:
                    ownership_err = HarnessError(
                        "E_LOCK", "Cannot confirm ownership of Virtuoso process group"
                    )
                else:
                    if graceful and bridge and bridge.instance:
                        try:
                            bridge.request_exit()
                        except Exception:
                            logger.warning("Graceful Virtuoso exit request failed", exc_info=True)
                    try:
                        proc.wait(timeout=2 if graceful and bridge and bridge.instance else 0)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGTERM)
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            os.killpg(proc.pid, signal.SIGKILL)
                            proc.wait(timeout=3)
        except OSError:
            logger.warning("Failed while terminating Virtuoso process group", exc_info=True)
        finally:
            if bridge:
                run = bridge.token_path.parent
                try:
                    bridge.close()
                except Exception:
                    logger.warning("Bridge close failed during session stop", exc_info=True)
                try:
                    (run / "stdin.fifo").unlink(missing_ok=True)
                except OSError:
                    pass
                # A forced exit can leave the private Virtuoso log locked; never abort cleanup if unlock fails.
                try:
                    unlock(run)
                except Exception:
                    logger.warning("Unlock failed for session dir %s", run, exc_info=True)
            if display:
                try:
                    display.stop()
                except Exception:
                    logger.warning("Display server stop failed during session stop", exc_info=True)
            if slot:
                try:
                    slot.truncate(0)
                except OSError:
                    pass
                try:
                    slot.close()
                except OSError:
                    pass
        if ownership_err:
            raise ownership_err

    def reap_idle(self):
        if not self.process:
            return
        if self.process.poll() is not None:
            logger.info("Reaping exited Virtuoso session")
            self.stop_session(graceful=False)
            return
        if self.control_mode == "human" or monotonic() < self.viewer_lease_until:
            return
        if monotonic() - self.last_use >= self.idle_timeout:
            logger.info("Releasing idle Virtuoso session")
            self.stop_session()

    def _display_info(self) -> dict:
        if self.display:
            return self.display.info()
        return {
            "active": False,
            "backend": None,
            "display": None,
            "vnc_socket": None,
            "geometry": self.geometry,
            "wm": None,
        }

    def status(self):
        return {
            "running": not self.stopping,
            "version": __version__,
            "pid": os.getpid(),
            "work_dir": str(self.work_dir),
            "virtuoso_pid": self.bridge.pid if self.bridge else None,
            "idle_timeout": self.idle_timeout,
            "journal": str(self.state / "journal.jsonl"),
            "record": str(self.recorder.path) if self.recorder else None,
            "project": self.sandbox.active_project,
            "project_dir": (
                str(self.sandbox.active_project_dir) if self.sandbox.active_project_dir else None
            ),
            "source_lib": self.sandbox.active.get("source"),
            "projects": self.sandbox.list_projects()["projects"],
            "workspace": self.sandbox.name,
            "snapshot_count": len(self.sandbox.active.get("snapshots") or []),
            "active_snapshot": self.sandbox.active.get("active_snapshot"),
            "active_branch": self.sandbox.active.get("active_branch") if self.sandbox.name else None,
            "branch_count": len(self.sandbox.active.get("branches") or []) if self.sandbox.name else 0,
            "display_mode": self.display_mode,
            "control_mode": self.control_mode,
            "controller": self.controller,
            "auto_follow": self.auto_follow,
            "viewer_active": monotonic() < self.viewer_lease_until,
            "display": self._display_info(),
            "focus": self.focus,
            "event_seq": self._event_seq,
            "provenance": self.provenance.summary(self.sandbox.active_project),
        }

    def _scratch_default_view(self) -> tuple[str | None, str | None, str | None]:
        scratch = self.sandbox.name
        if not scratch:
            return None, None, None
        if self.focus and self.focus.get("lib") == scratch:
            return scratch, self.focus.get("cell"), self.focus.get("view")
        views = self.sandbox.active.get("views") or []
        for preferred in ("schematic", "layout"):
            for row in views:
                if row[1] == preferred:
                    return scratch, row[0], row[1]
        if views:
            return scratch, views[0][0], views[0][1]
        return None, None, None

    def _focus_view(
        self,
        lib: str,
        cell: str,
        view: str,
        inst: str | None = None,
        *,
        bbox: list[float] | None = None,
        strict=False,
    ):
        if self.display_mode != "gui" or not self.bridge:
            return None
        try:
            args = [lib, cell, view, inst]
            if bbox is not None:
                args.append(bbox)
            opened = call(self.bridge, "vhFocusView", *args)
            if not opened:
                msg = f"GUI preview window did not open for {lib}/{cell}/{view}"
                if strict:
                    raise HarnessError("E_SKILL", msg)
                logger.warning("%s", msg)
                return None
            self.focus = {
                "lib": lib,
                "cell": cell,
                "view": view,
                "inst": inst,
                **({"bbox": bbox} if bbox else {}),
                "updated_at": round(time(), 3),
            }
            label = f"{lib}/{cell}/{view}" + (f" ({inst})" if inst else "") + (
                f" [{bbox[0]:.2f},{bbox[1]:.2f}]" if bbox else ""
            )
            self._emit("focus", f"Focused {label}", **self.focus)
            return self.focus
        except HarnessError:
            if strict:
                raise
            logger.warning("GUI auto-follow failed for %s/%s/%s", lib, cell, view, exc_info=True)
            return None

    def _handle_mode(self, params: dict) -> dict:
        auto_follow = params.get("auto_follow")
        if auto_follow is not None:
            self.auto_follow = bool(auto_follow)
        target = params.get("mode")
        controller = params.get("controller")
        force = bool(params.get("force", False))
        discard = bool(params.get("discard_unsaved", False))
        save_unsaved = bool(params.get("save_unsaved", False))

        if target is None:
            return {
                "control_mode": self.control_mode,
                "controller": self.controller,
                "auto_follow": self.auto_follow,
                "display_mode": self.display_mode,
                "virtuoso_pid": self.bridge.pid if self.bridge else None,
                "focus": self.focus,
            }
        if target not in ("agent", "human"):
            raise HarnessError("E_CONN", "mode must be 'agent' or 'human'")

        if target == "human":
            if self.display_mode != "gui":
                raise HarnessError("E_SANDBOX", "Human mode requires a GUI daemon (--display gui)")
            if (
                self.control_mode == "human"
                and self.controller
                and controller
                and self.controller != controller
                and not force
            ):
                raise HarnessError("E_LOCK", f"Human mode is already held by {self.controller}")
            if not self.bridge:
                self._start()
            lib, cell, view = self._scratch_default_view()
            call(self.bridge, "vhEnterHuman", lib, cell, view)
            self.control_mode = "human"
            self.controller = controller or self.controller or "human"
            if lib and cell and view:
                self.focus = {
                    "lib": lib,
                    "cell": cell,
                    "view": view,
                    "inst": None,
                    "updated_at": round(time(), 3),
                }
            self._emit(
                "mode",
                f"Human took control ({self.controller})",
                control_mode="human",
                controller=self.controller,
                focus=self.focus,
            )
        else:
            if (
                self.control_mode == "human"
                and self.controller
                and controller
                and self.controller != controller
                and not force
            ):
                raise HarnessError("E_LOCK", f"Only {self.controller} can release human mode")
            if self.bridge:
                outcome = call(self.bridge, "vhLeaveHuman", discard, save_unsaved)
                if isinstance(outcome, list) and outcome and outcome[0] == "unsaved":
                    dirty = ["/".join(map(str, item)) for item in (outcome[1] or [])]
                    raise HarnessError(
                        "E_LOCK",
                        f"Unsaved GUI edits in {', '.join(dirty)}. Save in Virtuoso or pass save_unsaved / discard_unsaved.",
                    )
            self.control_mode = "agent"
            self.controller = None
            self._emit("mode", "Control handed back to agent", control_mode="agent", controller=None)

        return {
            "control_mode": self.control_mode,
            "controller": self.controller,
            "auto_follow": self.auto_follow,
            "display_mode": self.display_mode,
            "virtuoso_pid": self.bridge.pid if self.bridge else None,
            "focus": self.focus,
        }

    def _handle_display(self, params: dict) -> dict:
        action = params.get("action", "status")
        if action == "ping":
            ttl = min(max(int(params.get("ttl", 90)), 15), 300)
            self.viewer_lease_until = max(self.viewer_lease_until, monotonic() + ttl)
        elif action != "status":
            raise HarnessError("E_CONN", f"Unknown display action: {action}")
        if params.get("ensure"):
            if self.display_mode != "gui":
                raise HarnessError("E_SANDBOX", "Daemon is running in headless mode (--display gui required)")
            if not self.bridge:
                self._start()
                lib, cell, view = self._scratch_default_view()
                if lib and cell and view and self.auto_follow:
                    self._focus_view(lib, cell, view)
        gui_action_result = None
        if gui_action := params.get("gui_action"):
            if gui_action not in ("fit", "check_save", "undo", "lib_manager"):
                raise HarnessError("E_CONN", f"Unknown GUI action: {gui_action}")
            if self.display_mode != "gui":
                raise HarnessError("E_SANDBOX", "GUI actions require a GUI daemon (--display gui)")
            if gui_action in ("check_save", "undo") and self.control_mode != "human":
                raise HarnessError("E_LOCK", f"{gui_action} requires human control mode")
            if not self.bridge:
                self._start()
            gui_action_result = call(self.bridge, "vhGuiAction", gui_action)
        return {
            **self._display_info(),
            "display_mode": self.display_mode,
            "control_mode": self.control_mode,
            "controller": self.controller,
            "viewer_active": monotonic() < self.viewer_lease_until,
            "virtuoso_pid": self.bridge.pid if self.bridge else None,
            "focus": self.focus,
            **({"gui_action": gui_action_result} if gui_action_result is not None else {}),
        }

    def _handle_selection(self) -> dict:
        if self.display_mode != "gui" or not self.bridge:
            return {
                "active": False,
                "lib": self.focus.get("lib") if self.focus else None,
                "cell": self.focus.get("cell") if self.focus else None,
                "view": self.focus.get("view") if self.focus else None,
                "view_type": None,
                "view_bbox": None,
                "selection_count": 0,
                "items": [],
            }
        raw = call(self.bridge, "vhGetSelection")
        if not isinstance(raw, list) or len(raw) < 6:
            return {
                "active": False,
                "lib": self.focus.get("lib") if self.focus else None,
                "cell": self.focus.get("cell") if self.focus else None,
                "view": self.focus.get("view") if self.focus else None,
                "view_type": None,
                "view_bbox": None,
                "selection_count": 0,
                "items": [],
            }
        lib, cell, view, view_type, raw_vbox, raw_items = raw[:6]
        def _flat_bb(bb):
            if isinstance(bb, list) and len(bb) == 2 and isinstance(bb[0], list) and isinstance(bb[1], list):
                try:
                    return [
                        round(min(float(bb[0][0]), float(bb[1][0])), 4),
                        round(min(float(bb[0][1]), float(bb[1][1])), 4),
                        round(max(float(bb[0][0]), float(bb[1][0])), 4),
                        round(max(float(bb[0][1]), float(bb[1][1])), 4),
                    ]
                except (TypeError, ValueError, IndexError):
                    return None
            return None

        items = []
        for row in raw_items or []:
            if not isinstance(row, list) or len(row) < 14:
                continue
            ot, nm, ilib, icell, ori, xy, bb, net_n, lyr, purp, lbl, sch_inst, terms, kparams = row[:14]
            term_map = {str(t[0]): str(t[1] or "") for t in (terms or []) if isinstance(t, list) and len(t) >= 2 and t[0]}
            param_map = {str(p[0]): str(p[1] or "") for p in (kparams or []) if isinstance(p, list) and len(p) >= 2 and p[0]}
            entry = {
                "obj_type": str(ot or ""),
                "name": str(nm or ""),
                "lib": str(ilib or ""),
                "cell": str(icell or ""),
                "orient": str(ori or ""),
                "bbox": _flat_bb(bb),
                "net": str(net_n or ""),
                "layer": str(lyr or ""),
                "purpose": str(purp or ""),
            }
            if isinstance(xy, list) and len(xy) == 2:
                try:
                    entry["xy"] = [round(float(xy[0]), 4), round(float(xy[1]), 4)]
                except (TypeError, ValueError):
                    pass
            if lbl:
                entry["label"] = str(lbl)
            if sch_inst:
                entry["sch_inst"] = str(sch_inst)
            if term_map:
                entry["terminals"] = term_map
            if param_map:
                entry["params"] = param_map
            items.append(entry)
        return {
            "active": True,
            "lib": str(lib or ""),
            "cell": str(cell or ""),
            "view": str(view or ""),
            "view_type": str(view_type or ""),
            "view_bbox": _flat_bb(raw_vbox),
            "selection_count": len(items),
            "items": items,
        }

    def _normalize_highlight_items(self, params: dict) -> list[list]:
        items: list[list] = []
        default_color = str(params.get("color") or "cyan").strip().lower()
        default_label = str(params.get("label") or "").strip()
        raw_items = params.get("items")
        if isinstance(raw_items, str) and raw_items.strip():
            try:
                raw_items = json.loads(raw_items)
            except ValueError as exc:
                raise HarnessError("E_CONN", f"Invalid items JSON: {exc}") from exc
        if isinstance(raw_items, list):
            for entry in raw_items:
                if not isinstance(entry, dict):
                    continue
                kind = str(entry.get("kind") or ("bbox" if entry.get("bbox") else "inst")).strip().lower()
                target = str(entry.get("target") or entry.get("name") or "").strip()
                color = str(entry.get("color") or default_color).strip().lower()
                label = str(entry.get("label") or "").strip()
                bbox = entry.get("bbox")
                if isinstance(bbox, str) and bbox.strip():
                    parts = [float(x.strip()) for x in bbox.split(",")]
                    bbox = parts if len(parts) == 4 else None
                elif isinstance(bbox, list) and len(bbox) == 4:
                    bbox = [float(v) for v in bbox]
                else:
                    bbox = None
                if kind == "bbox" and not bbox:
                    continue
                if kind in ("inst", "net") and not target:
                    continue
                items.append([kind, target, bbox, color, label])
        for key, kind in (("inst", "inst"), ("net", "net")):
            raw_vals = params.get(key)
            if isinstance(raw_vals, str):
                raw_vals = [v.strip() for v in raw_vals.split(",") if v.strip()]
            elif isinstance(raw_vals, list):
                flat = []
                for v in raw_vals:
                    flat.extend(t.strip() for t in str(v).split(",") if t.strip())
                raw_vals = flat
            else:
                raw_vals = []
            for target in raw_vals:
                items.append([kind, target, None, default_color, default_label])
        raw_bboxes = params.get("bbox")
        if isinstance(raw_bboxes, str) and raw_bboxes.strip():
            raw_bboxes = [raw_bboxes]
        elif isinstance(raw_bboxes, list) and len(raw_bboxes) == 4 and all(isinstance(v, (int, float)) for v in raw_bboxes):
            raw_bboxes = [raw_bboxes]
        elif not isinstance(raw_bboxes, list):
            raw_bboxes = []
        for rb in raw_bboxes:
            try:
                coords = [float(x.strip()) for x in rb.split(",")] if isinstance(rb, str) else [float(v) for v in rb]
                if len(coords) != 4:
                    raise ValueError("expected 4 floats")
                items.append(["bbox", "", coords, default_color, default_label])
            except (TypeError, ValueError) as exc:
                raise HarnessError("E_CONN", f"Invalid highlight bbox {rb!r}: {exc}") from exc
        return items

    def _run_highlight_single(self, lib: str, cell: str, view: str, skill_items: list, *, clear_first: bool, zoom: bool) -> dict:
        raw = call(self.bridge, "vhHighlight", lib, cell, view, skill_items, clear_first, zoom)
        if not isinstance(raw, list) or len(raw) < 5:
            return {"lib": lib, "cell": cell, "view": view, "matched": 0, "items": []}
        _lib, _cell, _view, matched, resolved_raw = raw[:5]
        resolved = []
        for row in resolved_raw or []:
            if not isinstance(row, list) or len(row) < 6:
                continue
            kind, target, color, label, names, boxes = row[:6]
            resolved.append(
                {
                    "kind": str(kind or ""),
                    "target": str(target or ""),
                    "color": str(color or "cyan"),
                    "label": str(label or ""),
                    "matched_names": [str(n) for n in (names or []) if n],
                    "bboxes": [
                        [round(float(b[0]), 4), round(float(b[1]), 4), round(float(b[2]), 4), round(float(b[3]), 4)]
                        for b in (boxes or [])
                        if isinstance(b, list) and len(b) == 4
                    ],
                }
            )
        if self.display_mode == "gui":
            self.focus = {"lib": lib, "cell": cell, "view": view, "inst": None}
        self._emit(
            "stage.highlight",
            f"Highlighted {matched} item(s) in {cell}/{view}",
            lib=lib,
            cell=cell,
            view=view,
            clear=clear_first,
            items=resolved,
        )
        return {
            "lib": lib,
            "cell": cell,
            "view": view,
            "matched": int(matched or 0),
            "items": resolved,
        }

    def _handle_highlight(self, params: dict) -> dict:
        lib = params.get("lib")
        cell = params.get("cell")
        view = params.get("view") or "layout"
        if not lib or not cell:
            raise HarnessError("E_CONN", "daemon.highlight requires lib and cell")
        if not self.bridge:
            self._start()
        clear_only = bool(params.get("clear", False))
        skill_items = self._normalize_highlight_items(params)
        if clear_only and not skill_items:
            call(self.bridge, "vhClearHighlight", lib, cell, view)
            self._emit(
                "stage.highlight",
                f"Cleared highlights in {cell}/{view}",
                lib=lib,
                cell=cell,
                view=view,
                clear=True,
                items=[],
            )
            if bool(params.get("cross_probe", False)) and view in ("schematic", "layout"):
                other_view = "layout" if view == "schematic" else "schematic"
                try:
                    call(self.bridge, "vhClearHighlight", lib, cell, other_view)
                    self._emit(
                        "stage.highlight",
                        f"Cleared highlights in {cell}/{other_view}",
                        lib=lib,
                        cell=cell,
                        view=other_view,
                        clear=True,
                        items=[],
                    )
                except HarnessError:
                    pass
            return {"lib": lib, "cell": cell, "view": view, "cleared": True, "matched": 0, "items": []}
        if not skill_items:
            raise HarnessError(
                "E_CONN",
                "Provide at least one --inst, --net, --bbox, --items-json, or --clear",
            )
        clear_first = not bool(params.get("append", False))
        zoom = bool(params.get("zoom", False))
        cross_probe = bool(params.get("cross_probe", False))

        counterpart = None
        if cross_probe and view in ("schematic", "layout"):
            other_view = "layout" if view == "schematic" else "schematic"
            other_items = []
            for item in skill_items:
                kind, target, _bbox, color, label = item
                if kind == "inst" and target:
                    cp = inspect_oa(self.bridge, "inspect.crossprobe", {"lib": lib, "cell": cell, "inst": target})
                    qinfo = cp.get("query") or {}
                    if other_view == "layout":
                        lay_names = [e["name"] for e in (qinfo.get("layout_insts") or []) if e.get("name")]
                        for ln in lay_names or [target]:
                            other_items.append(["inst", ln, None, color, label])
                    else:
                        sch_nm = (qinfo.get("schematic_inst") or {}).get("name")
                        if sch_nm:
                            other_items.append(["inst", sch_nm, None, color, label])
                elif kind == "net" and target:
                    other_items.append(["net", target, None, color, label])
            if other_items:
                try:
                    counterpart = self._run_highlight_single(
                        lib, cell, other_view, other_items, clear_first=clear_first, zoom=False
                    )
                except HarnessError:
                    counterpart = None

        primary = self._run_highlight_single(lib, cell, view, skill_items, clear_first=clear_first, zoom=zoom)
        return {
            **primary,
            **({"counterpart": counterpart} if counterpart is not None else {}),
        }

    def dispatch(self, request: Request):
        self.reap_idle()
        method, params = request.method, request.params
        if method == "daemon.start":
            seconds = params.get("idle_timeout", self.idle_timeout)
            if not isinstance(seconds, int) or seconds <= 0:
                raise HarnessError("E_CONN", "idle_timeout must be a positive integer")
            if mode := params.get("display"):
                if mode not in ("headless", "gui"):
                    raise HarnessError("E_CONN", "display must be 'headless' or 'gui'")
                if self.bridge and mode != self.display_mode:
                    if params.get("restart_display"):
                        if self.control_mode == "human":
                            raise HarnessError(
                                "E_LOCK",
                                "Cannot switch display mode while human control is active",
                            )
                        self.stop_session(graceful=True)
                    else:
                        raise HarnessError(
                            "E_LOCK",
                            f"Cannot change display mode from {self.display_mode} to {mode} while Virtuoso is running",
                        )
                self.display_mode = mode
            if geometry := params.get("geometry"):
                self.geometry = _valid_geometry(geometry)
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
        if method == "daemon.mode":
            return self._handle_mode(params)
        if method == "daemon.display":
            return self._handle_display(params)
        if method == "daemon.jobs":
            return {
                "jobs": self.jobs.list_jobs(
                    params.get("limit", 30), project=params.get("project")
                )
            }
        if method == "daemon.events":
            since = int(params.get("since", 0))
            limit = max(1, min(int(params.get("limit", 50)), 200))
            events = [ev for ev in self._events if ev["seq"] > since][-limit:]
            return {"events": events, "latest_seq": self._event_seq}
        if method == "daemon.doctor":
            return diagnose(self.work_dir, self.state, self.runtime)
        if method == "daemon.focus":
            if self.display_mode != "gui":
                raise HarnessError("E_SANDBOX", "daemon.focus requires a GUI daemon (--display gui)")
            if not self.bridge:
                self._start()
            raw_bbox = params.get("bbox")
            bbox = None
            if isinstance(raw_bbox, str) and raw_bbox.strip():
                try:
                    parts = [float(x.strip()) for x in raw_bbox.split(",")]
                    if len(parts) != 4:
                        raise ValueError("bbox must have 4 comma-separated floats")
                    bbox = parts
                except ValueError as exc:
                    raise HarnessError("E_CONN", f"Invalid --bbox {raw_bbox!r}: {exc}") from exc
            elif isinstance(raw_bbox, list) and len(raw_bbox) == 4:
                bbox = [float(x) for x in raw_bbox]
            return self._focus_view(
                params["lib"],
                params["cell"],
                params["view"],
                params.get("inst"),
                bbox=bbox,
                strict=True,
            )
        if method == "daemon.selection":
            return self._handle_selection()
        if method == "daemon.highlight":
            return self._handle_highlight(params)
        if method == "api.search":
            return search(**params, bridge=self.bridge)
        if method == "inspect.pdk":
            from ..oob import pdk_index

            return pdk_index.inspect_pdk(
                self.work_dir,
                lib=params.get("lib"),
                query=params.get("query"),
                limit=int(params.get("limit", 40)),
            )
        if method in self.jobs.methods:
            dispatch_params = params
            if method in ("sim.run", "sim.sweep", "sim.scorecard", "sim.mc"):
                dispatch_params = {
                    **params,
                    "_project": self.sandbox.active_project,
                    "_project_dir": self.sandbox.active_project_dir,
                }
            result = self.jobs.dispatch(method, dispatch_params)
            if method == "sim.run":
                self.provenance.record_artifact(
                    self.sandbox.active_project,
                    "sim_run",
                    depends_on=("schematic",),
                    meta={"run_id": result["run_id"], "input": Path(params["input"]).name},
                )
                self._emit(
                    "sim.run",
                    f"Submitted job {Path(params['input']).name}",
                    run_id=result["run_id"],
                    input=params["input"],
                    engine=params.get("engine", "auto"),
                )
            elif method == "snap.wave" and isinstance(result, Artifact):
                self._emit(
                    "snap.wave",
                    f"Waveform snapshot ({params.get('signals', '')})",
                    run_id=params.get("run_id"),
                    analysis=params.get("analysis"),
                    signals=params.get("signals"),
                    window=params.get("window"),
                    compare=params.get("compare"),
                    mode=params.get("mode", "auto"),
                    x_scale=params.get("x_scale", "auto"),
                    overlay=bool(params.get("overlay", False)),
                    metadata=result.metadata,
                )
            elif method in ("sim.scorecard", "sim.mc") and isinstance(result, dict):
                kind_key = "sim_mc" if method == "sim.mc" else "sim_scorecard"
                deps = ("schematic", "layout") if (method == "sim.scorecard" and (params.get("pex_netlist") or params.get("post_run"))) else ("schematic",)
                self.provenance.record_artifact(
                    self.sandbox.active_project,
                    kind_key,
                    depends_on=deps,
                    meta={
                        "run_id": result.get("run_id"),
                        "overall_status": result.get("overall_status") or result.get("overall_yield_pct"),
                    },
                )
                if result.get("card"):
                    self._emit(
                        "review.card",
                        result["card"].get("title") or "Design Verification Scorecard",
                        card=result["card"],
                    )
            elif method == "sim.sweep" and isinstance(result, dict):
                self.provenance.record_artifact(
                    self.sandbox.active_project,
                    "sim_sweep",
                    depends_on=("schematic",),
                    meta={
                        "sweep_id": result.get("sweep_id"),
                        "completed": result.get("completed"),
                        "total": result.get("total"),
                    },
                )
                if isinstance(result.get("scorecard"), dict) and result["scorecard"].get("card"):
                    self._emit(
                        "review.card",
                        result["scorecard"]["card"].get("title") or "Sweep Scorecard",
                        card=result["scorecard"]["card"],
                    )
            return result

        if self.control_mode == "human" and method in _AGENT_WRITE_METHODS:
            raise HarnessError(
                "E_LOCK",
                f"Write blocked: session is in human control mode ({self.controller or 'human'})",
            )

        workspace = method in {
            "ws.projects",
            "ws.new",
            "ws.use",
            "ws.delete-project",
            "ws.fork",
            "ws.diff",
            "ws.snapshot",
            "ws.snapshots",
            "ws.restore",
            "ws.branch",
            "ws.branches",
            "ws.switch",
            "ws.compare",
            "ws.commit",
            "ws.rollback",
            "edit.set-param",
            "edit.patch",
        }
        if workspace:
            groups = self.sandbox.prepare(method, params)
        elif method == "snap.layout":
            plan = self.layouts.prepare(**params)
        elif method == "snap.schematic":
            if not params.get("lib") or not params.get("cell"):
                raise HarnessError("E_RENDER", "snap.schematic requires lib and cell")
        elif method == "sim.verify":
            if not params.get("lib") or not params.get("cell"):
                raise HarnessError("E_SIM", "sim.verify requires lib and cell")
        elif method == "sim.maestro":
            if not params.get("lib") or not params.get("cell"):
                raise HarnessError("E_SIM", "sim.maestro requires lib and cell")
        elif method not in {
            "eval",
            "inspect.libs",
            "inspect.cells",
            "inspect.cell",
            "inspect.cdf",
            "inspect.netlist",
            "inspect.region",
            "inspect.crossprobe",
        }:
            raise HarnessError("E_CONN", f"Unknown method: {method}")
        if method == "eval" and params.get("timeout", 30) <= 0:
            raise HarnessError("E_SKILL", "Expected a positive timeout")
        if not self.bridge and method not in {
            "ws.rollback",
            "ws.snapshots",
            "ws.branches",
            "ws.projects",
            "ws.use",
            "ws.delete-project",
        }:
            self._start()
        try:
            if workspace:
                result = self.sandbox.run(self.bridge, method, params, groups)
                if method in ("ws.new", "ws.use", "ws.delete-project"):
                    self.focus = None
                    summary = (
                        f"Created project {result['project']} ({result.get('source')})"
                        if method == "ws.new"
                        else f"Switched project to {result['project']}"
                        if method == "ws.use"
                        else f"Removed project {result['deleted']}"
                    )
                    self._emit(
                        f"project.{method.split('.')[1]}",
                        summary,
                        project=self.sandbox.active_project,
                        workspace=self.sandbox.name,
                        result=result,
                    )
                    if (
                        method in ("ws.new", "ws.use")
                        and self.display_mode == "gui"
                        and self.auto_follow
                        and self.bridge
                    ):
                        lib, cell, view = self._scratch_default_view()
                        if lib and cell and view:
                            self._focus_view(lib, cell, view)
                elif method == "ws.fork":
                    self._emit(
                        "fork",
                        f"Forked {result['source']} -> {result['workspace']} ({result['views']} views)",
                        workspace=result["workspace"],
                        source=result["source"],
                        views=result["views"],
                    )
                    if self.display_mode == "gui" and self.auto_follow:
                        lib, cell, view = self._scratch_default_view()
                        if lib and cell and view:
                            self._focus_view(lib, cell, view)
                elif method in ("edit.set-param", "edit.patch"):
                    target_cell, target_view, target_inst = None, None, None
                    mutated_views: set[str] = set()
                    if isinstance(groups, dict):
                        for c_name, v_name, _ in groups.get("param_groups") or []:
                            mutated_views.add(str(v_name))
                        for step in groups.get("structural_ops") or []:
                            if step.get("view"):
                                mutated_views.add(str(step["view"]))
                        if groups.get("param_groups"):
                            target_cell, target_view, edits = groups["param_groups"][-1]
                            target_inst = edits[-1][0] if edits else None
                        elif groups.get("structural_ops"):
                            last_step = groups["structural_ops"][-1]
                            if last_step.get("action") != "delete_view":
                                target_cell, target_view = last_step["cell"], last_step["view"]
                    for mv in sorted(mutated_views) or [target_view or "both"]:
                        self.provenance.bump_view(
                            self.sandbox.active_project, mv, cell=target_cell, reason=method
                        )
                    summary = f"Edited {target_cell}/{target_view}" + (
                        f" ({target_inst})" if target_inst else ""
                    )
                    self._emit(
                        "edit",
                        summary,
                        workspace=self.sandbox.name,
                        cell=target_cell,
                        view=target_view,
                        inst=target_inst,
                        result=result,
                    )
                    if self.display_mode == "gui" and self.auto_follow and target_cell and target_view:
                        self._focus_view(self.sandbox.name, target_cell, target_view, target_inst)
                elif method == "ws.diff" and isinstance(result, dict):
                    result["provenance"] = self.provenance.summary(self.sandbox.active_project)
                elif method == "ws.snapshot":
                    self._emit(
                        "snapshot",
                        f"Saved checkpoint {result['label']} ({result['id']})",
                        workspace=self.sandbox.name,
                        snapshot=result,
                    )
                elif method == "ws.restore":
                    self.provenance.bump_view(self.sandbox.active_project, "both", reason="ws.restore")
                    valid_views = set(result.get("cells_views") or [])
                    if self.focus and (
                        self.focus.get("lib") != self.sandbox.name
                        or f"{self.focus.get('cell')}/{self.focus.get('view')}" not in valid_views
                    ):
                        self.focus = None
                    self._emit(
                        "restore",
                        f"Restored checkpoint {result['label']} ({result['id']})",
                        workspace=self.sandbox.name,
                        snapshot=result,
                    )
                    if self.display_mode == "gui" and self.auto_follow:
                        lib, cell, view = self._scratch_default_view()
                        if lib and cell and view:
                            self._focus_view(lib, cell, view)
                elif method == "ws.branch":
                    self._emit(
                        "branch",
                        f"Created branch {result['name']}"
                        + (" (active)" if result.get("switched") else ""),
                        workspace=self.sandbox.name,
                        branch=result,
                    )
                elif method == "ws.switch":
                    self.provenance.bump_view(self.sandbox.active_project, "both", reason="ws.switch")
                    valid_views = set(result.get("cells_views") or [])
                    if self.focus and (
                        self.focus.get("lib") != self.sandbox.name
                        or f"{self.focus.get('cell')}/{self.focus.get('view')}" not in valid_views
                    ):
                        self.focus = None
                    self._emit(
                        "branch.switch",
                        f"Switched Scratch to branch {result['name']}",
                        workspace=self.sandbox.name,
                        branch=result,
                    )
                    if self.display_mode == "gui" and self.auto_follow:
                        lib, cell, view = self._scratch_default_view()
                        if lib and cell and view:
                            self._focus_view(lib, cell, view)
                elif method in ("ws.commit", "ws.rollback"):
                    if not (method == "ws.commit" and result.get("kept_scratch")):
                        self.focus = None
                    self._emit(
                        method.split(".")[1],
                        "Committed Scratch changes" if method == "ws.commit" else "Rolled back Scratch",
                        result=result,
                    )
                return result
            if method == "snap.layout":
                result = self.layouts.snapshot(self.bridge, **plan)
                if isinstance(result, Artifact):
                    self._emit(
                        "snap.layout",
                        f"Layout snapshot {params['lib']}/{params['cell']}/{params['view']}",
                        lib=params["lib"],
                        cell=params["cell"],
                        view=params["view"],
                        roi=params.get("roi"),
                        layers=params.get("layers"),
                        metadata=result.metadata,
                    )
                return result
            if method == "snap.schematic":
                from ..oob import schematic_snap

                view = params.get("view") or "schematic"
                geo_raw = call(self.bridge, "vhSchematicGeo", params["lib"], params["cell"], view)
                result = schematic_snap.render(
                    params["lib"],
                    params["cell"],
                    view,
                    geo_raw,
                    theme=params.get("theme", "light"),
                    show_params=bool(params.get("show_params", True)),
                    show_labels=bool(params.get("show_labels", True)),
                )
                self._emit(
                    "snap.schematic",
                    f"Schematic snapshot {params['lib']}/{params['cell']}/{view}",
                    lib=params["lib"],
                    cell=params["cell"],
                    view=view,
                    metadata=result.metadata,
                )
                return result
            if method == "sim.verify":
                from ..oob import verify_pipeline

                out_card_raw = params.get("out_card")
                out_card = (
                    (self.work_dir / Path(out_card_raw).expanduser()).resolve()
                    if out_card_raw
                    else None
                )
                layers_raw = params.get("layers")
                layers_list = (
                    [x.strip() for x in str(layers_raw).split(",") if x.strip()]
                    if isinstance(layers_raw, str)
                    else (list(layers_raw) if isinstance(layers_raw, list) else None)
                )
                result = verify_pipeline.run_verify(
                    self.bridge,
                    self.layouts,
                    self.jobs,
                    self.sandbox.active_project_dir or self.work_dir,
                    self.state,
                    lib=params["lib"],
                    cell=params["cell"],
                    view=params.get("view") or "layout",
                    schem_view=params.get("schem_view") or "schematic",
                    mode=params.get("mode") or "drc",
                    engine=params.get("engine") or "auto",
                    deck=params.get("deck"),
                    defines=params.get("define"),
                    layers=layers_list,
                    xcell=params.get("xcell"),
                    generate_only=bool(params.get("generate_only", False)),
                    wait=bool(params.get("wait", True)),
                    timeout=float(params.get("timeout", 300.0)),
                    out_card=out_card,
                )
                v_mode = str(params.get("mode") or "drc").lower()
                v_deps = ("layout",) if v_mode == "drc" else ("schematic", "layout")
                rep = result.get("report") if isinstance(result, dict) else {}
                self.provenance.record_artifact(
                    self.sandbox.active_project,
                    f"verify_{v_mode}",
                    depends_on=v_deps,
                    meta={
                        "cell": params["cell"],
                        "engine": result.get("engine") if isinstance(result, dict) else None,
                        "clean": rep.get("clean") if isinstance(rep, dict) else None,
                        "status": rep.get("status") if isinstance(rep, dict) else None,
                    },
                )
                if isinstance(result, dict) and result.get("card"):
                    self._emit(
                        "review.card",
                        result["card"].get("title") or f"Verification ({params.get('mode', 'drc').upper()})",
                        card=result["card"],
                    )
                return result
            if method == "sim.maestro":
                from ..driver import maestro_bridge

                out_card_raw = params.get("out_card")
                out_card = (
                    (self.work_dir / Path(out_card_raw).expanduser()).resolve()
                    if out_card_raw
                    else None
                )
                result = maestro_bridge.run_maestro(
                    self.bridge,
                    lib=params["lib"],
                    cell=params["cell"],
                    view=params.get("view") or "maestro",
                    action=params.get("action") or "inspect",
                    active_scratch=self.sandbox.name,
                    display_mode=self.display_mode,
                    var_specs=params.get("var"),
                    corner_specs=params.get("corner"),
                    history=params.get("history"),
                    timeout=float(params.get("timeout", 600.0)),
                    out_card=out_card,
                )
                if isinstance(result, dict) and result.get("card"):
                    self._emit(
                        "review.card",
                        result["card"].get("title") or f"ADE Maestro ({params.get('action', 'inspect')})",
                        card=result["card"],
                    )
                return result
            if method == "eval":
                result = evaluate(self.bridge, **params)
                self._emit("eval", "Executed SKILL expression")
                return result
            out = inspect_oa(self.bridge, method, params, work_dir=self.work_dir)
            if method == "inspect.netlist" and isinstance(out, dict):
                self.provenance.record_artifact(
                    self.sandbox.active_project,
                    "netlist_export",
                    depends_on=("schematic",),
                    meta={"cell": params.get("cell"), "oa_hash": out.get("oa_hash")},
                )
            return out
        except SessionLost:
            self.stop_session(graceful=False)
            raise
        finally:
            self.last_use = monotonic()
