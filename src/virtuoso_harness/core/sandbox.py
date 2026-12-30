"""Multi-project named Workspaces inside one Cadence environment, each with its
own isolated Scratch library, candidate branches, checkpoints, and project folder.

Only explicit commit targets the project's source library. Switching projects
hot-swaps the mounted Scratch cds.lib via vhUseLib without restarting Virtuoso.
"""

import copy
import json
import logging
import re
import secrets
import shutil
from pathlib import Path
from tempfile import mkdtemp
from time import time

from ..driver import oa_edit
from ..driver.bridge_adapter import call
from ..output import json_line
from .protocol import HarnessError

_SNAPSHOT_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MAX_SNAPSHOTS = 50
_MAX_BRANCHES = 24
_MAX_PROJECTS = 32
_COPY_IGNORE = shutil.ignore_patterns("*.cdslck*", "vhUndo*")


def _sanitize_slug(raw: str, fallback: str = "default") -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw or "").strip()).strip("._-")
    if not slug:
        slug = fallback
    if not slug[0].isalnum():
        slug = f"p_{slug}"
    return slug[:64]


def _default_lib_name(project_name: str) -> str:
    lib = re.sub(r"[^A-Za-z0-9_]+", "_", project_name).strip("_")
    if not lib or not lib[0].isalpha():
        lib = f"VH_{lib or 'PROJ'}"
    return lib[:48]


def _cell_filter_set(raw) -> set[str] | None:
    if not raw:
        return None
    if isinstance(raw, str):
        tokens = [t.strip() for t in raw.split(",") if t.strip()]
    elif isinstance(raw, (list, tuple, set)):
        tokens = []
        for item in raw:
            tokens.extend(t.strip() for t in str(item).split(",") if t.strip())
    else:
        tokens = [str(raw).strip()]
    return set(tokens) if tokens else None


def _patch(method, params, *, work_dir: Path | None = None, project_dir: Path | None = None):
    if method == "edit.patch":
        raw = params["patch"]
        if isinstance(raw, str):
            stripped = raw.strip()
            if stripped.startswith("@") and len(stripped) > 1:
                rel = Path(stripped[1:]).expanduser()
                cand = rel
                if not rel.is_absolute():
                    for base in (project_dir, work_dir):
                        if base is not None and (base / rel).is_file():
                            cand = base / rel
                            break
                if not cand.is_file():
                    raise ValueError(f"Patch file not found: {stripped[1:]}")
                raw = cand.read_text(encoding="utf-8")
        batch = json.loads(raw) if isinstance(raw, str) else raw
        return batch if isinstance(batch, list) else [batch]
    pairs = [s.partition("=") for s in params["params"]]
    if any(not sep for _, sep, _ in pairs) or len({k for k, _, _ in pairs}) != len(pairs):
        raise ValueError("Expected unique PARAM=VAL assignments")
    return [{**params, "params": {k: v for k, _, v in pairs}}]


class Sandbox:
    def __init__(self, state: Path, work_dir: Path | None = None):
        self.state = state
        self.manifest = state / "workspaces.json"
        self._legacy_manifest = state / "workspace.json"
        self.work_dir = work_dir
        self._registry = self._load_registry()

    def _load_registry(self) -> dict:
        if self.manifest.exists():
            data = json.loads(self.manifest.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("projects"), dict):
                data.setdefault("version", 2)
                data.setdefault("active_project", None)
                return data
        # Seamless one-time migration from legacy single-workspace manifest
        if self._legacy_manifest.exists():
            legacy = json.loads(self._legacy_manifest.read_text(encoding="utf-8"))
            if isinstance(legacy, dict) and legacy.get("workspace"):
                now = round(time(), 3)
                proj_name = _sanitize_slug(
                    str(legacy.get("source") or "default").lower(), fallback="default"
                )
                proj_dir = (
                    str((self.work_dir / "projects" / proj_name).resolve())
                    if self.work_dir
                    else None
                )
                entry = {
                    "project": proj_name,
                    "source": legacy.get("source"),
                    "tech_lib": legacy.get("tech_lib"),
                    "project_dir": proj_dir,
                    "created_at": now,
                    "updated_at": now,
                    **legacy,
                }
                reg = {"version": 2, "active_project": proj_name, "projects": {proj_name: entry}}
                self._registry = reg
                self._save_manifest()
                try:
                    self._legacy_manifest.rename(self.state / "workspace.json.migrated")
                except OSError:
                    pass
                return reg
        return {"version": 2, "active_project": None, "projects": {}}

    @property
    def active_project(self) -> str | None:
        return self._registry.get("active_project")

    @property
    def active(self) -> dict:
        proj = self.active_project
        if not proj:
            return {}
        return self._registry["projects"].get(proj) or {}

    @property
    def active_project_dir(self) -> Path | None:
        raw = self.active.get("project_dir")
        if raw:
            return Path(raw)
        if self.work_dir and self.active_project:
            return (self.work_dir / "projects" / self.active_project).resolve()
        return None

    @property
    def name(self):
        return self.active.get("workspace")

    @property
    def directory(self):
        if not self.name or not self.name.startswith("vh_scratch_") or Path(self.name).name != self.name:
            raise HarnessError("E_SANDBOX", "Invalid Scratch directory in workspace manifest")
        return self.state / self.name

    def _save_manifest(self):
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.state / f"workspaces.{secrets.token_hex(4)}.tmp"
        tmp.write_text(json_line(self._registry), encoding="utf-8")
        tmp.replace(self.manifest)

    def _ensure_project_dir(self, proj_name: str) -> str | None:
        if not self.work_dir:
            return None
        pdir = (self.work_dir / "projects" / proj_name).resolve()
        for sub in ("netlists", "scripts", "reports"):
            (pdir / sub).mkdir(parents=True, exist_ok=True)
        return str(pdir)

    def _project_public(self, entry: dict) -> dict:
        return {
            "project": entry["project"],
            "source": entry.get("source"),
            "tech_lib": entry.get("tech_lib"),
            "project_dir": entry.get("project_dir"),
            "workspace": entry.get("workspace"),
            "has_scratch": bool(entry.get("workspace")),
            "views": len(entry.get("views") or []),
            "active_branch": entry.get("active_branch") if entry.get("workspace") else None,
            "branch_count": len(entry.get("branches") or []) if entry.get("workspace") else 0,
            "snapshot_count": len(entry.get("snapshots") or []) if entry.get("workspace") else 0,
            "created_at": entry.get("created_at"),
            "updated_at": entry.get("updated_at"),
            "active": self.active_project == entry["project"],
        }

    def list_projects(self) -> dict:
        projects = self._registry.get("projects") or {}
        items = [self._project_public(projects[k]) for k in sorted(projects)]
        return {
            "active_project": self.active_project,
            "projects": items,
        }

    def prepare(self, method, params):
        """Validate the entire patch before starting Virtuoso or touching a view."""
        if method == "ws.projects":
            return None
        if method == "ws.new":
            pname = (params.get("name") or "").strip()
            if not pname or not _SNAPSHOT_LABEL_RE.fullmatch(pname):
                raise HarnessError(
                    "E_SANDBOX",
                    "Invalid project name (use 1-64 alphanumeric, '.', '_' or '-' characters)",
                )
            return None
        if method == "ws.use":
            pname = (params.get("name") or "").strip()
            if not pname:
                raise HarnessError("E_SANDBOX", "Project name is required")
            return None
        if method == "ws.delete-project":
            pname = (params.get("name") or "").strip()
            if not pname:
                raise HarnessError("E_SANDBOX", "Project name is required")
            return None
        if method == "ws.fork":
            proj_param = (params.get("project") or "").strip()
            if proj_param and not _SNAPSHOT_LABEL_RE.fullmatch(proj_param):
                raise HarnessError(
                    "E_SANDBOX",
                    "Invalid project name (use 1-64 alphanumeric, '.', '_' or '-' characters)",
                )
            if proj_param:
                existing = (self._registry.get("projects") or {}).get(proj_param)
                if existing and existing.get("workspace"):
                    raise HarnessError(
                        "E_SANDBOX",
                        f"Project '{proj_param}' already has an active Scratch ({existing['workspace']}). "
                        f"Switch to it with `vh ws use {proj_param}` or commit/roll back first.",
                    )
            elif self.name:
                raise HarnessError(
                    "E_SANDBOX",
                    f"Active project '{self.active_project}' already has an active Scratch ({self.name}). "
                    "Commit/roll back it, or isolate a new project with `vh ws new <NAME>` or `vh ws fork LIB --project <NAME>`.",
                )
            return None
        if not self.name:
            raise HarnessError("E_SANDBOX", "Run vh ws new or vh ws fork first")
        if method == "ws.snapshot":
            label = (params.get("label") or "").strip()
            if label and not _SNAPSHOT_LABEL_RE.fullmatch(label):
                raise HarnessError(
                    "E_SANDBOX",
                    "Invalid snapshot label (use 1-64 alphanumeric, '.', '_' or '-' characters)",
                )
            return None
        if method == "ws.restore":
            target = (params.get("target") or "").strip()
            if not target:
                raise HarnessError("E_SANDBOX", "Snapshot id or label is required")
            return None
        if method == "ws.branch":
            bname = (params.get("name") or "").strip()
            if not bname or not _SNAPSHOT_LABEL_RE.fullmatch(bname):
                raise HarnessError(
                    "E_SANDBOX",
                    "Invalid branch name (use 1-64 alphanumeric, '.', '_' or '-' characters)",
                )
            return None
        if method == "ws.switch":
            bname = (params.get("name") or "").strip()
            if not bname:
                raise HarnessError("E_SANDBOX", "Branch name is required")
            return None
        if method == "ws.compare":
            ba = (params.get("branch_a") or "").strip()
            bb = (params.get("branch_b") or "").strip()
            if not ba or not bb:
                raise HarnessError("E_SANDBOX", "Both branch_a and branch_b are required")
            return None
        if method in ("ws.branches", "ws.snapshots", "ws.diff", "ws.commit", "ws.rollback"):
            return None
        if not method.startswith("edit."):
            return
        param_groups = {}
        structural_ops = []
        allowed = {(row[0], row[1]) for row in self.active.get("views", [])}
        try:
            for item in _patch(
                method,
                params,
                work_dir=self.work_dir,
                project_dir=self.active_project_dir,
            ):
                pair = item["cell"], item["view"]
                if item["lib"] != self.name:
                    raise ValueError(f"Target must be in Scratch library {self.name}")
                if item.get("delete_view"):
                    structural_ops.append(
                        {
                            "cell": pair[0],
                            "view": pair[1],
                            "action": "delete_view",
                            "ops": [],
                        }
                    )
                    continue
                handled_structural = False
                if "ops" in item:
                    ops = item["ops"]
                    create = bool(item.get("create", False))
                    replace = bool(item.get("replace", False))
                    if not isinstance(ops, list):
                        raise ValueError("Structural patch item requires an ops array")
                    if not ops and not (create or replace):
                        raise ValueError("Structural patch item requires a non-empty ops array")
                    structural_ops.append(
                        {
                            "cell": pair[0],
                            "view": pair[1],
                            "create": create,
                            "replace": replace,
                            "view_type": item.get("view_type"),
                            "ops": ops,
                        }
                    )
                    handled_structural = True
                if item.get("create_symbol"):
                    structural_ops.append(
                        {
                            "cell": pair[0],
                            "view": "symbol",
                            "action": "create_symbol",
                            "source_view": item.get("source_view")
                            or (pair[1] if handled_structural else "schematic"),
                            "ops": [],
                        }
                    )
                    handled_structural = True
                if handled_structural:
                    continue
                if pair not in allowed:
                    raise ValueError(f"Target must be a forked view in {self.name}")
                inst, values = item["inst"], item["params"]
                if (
                    not isinstance(inst, str)
                    or not inst
                    or not isinstance(values, dict)
                    or not values
                ):
                    raise ValueError("Each edit needs an instance and a nonempty params object")
                changes = param_groups.setdefault(pair, {})
                for name, value in values.items():
                    if (
                        not name
                        or (inst, name) in changes
                        or not isinstance(value, (str, int, float))
                    ):
                        raise ValueError(f"Invalid or duplicate parameter {inst}/{name}")
                    changes[inst, name] = value if isinstance(value, str) else json_line(value)
            if not param_groups and not structural_ops:
                raise ValueError("Empty patch")
        except (KeyError, ValueError, TypeError) as exc:
            raise HarnessError("E_SANDBOX", f"Invalid edit: {exc}") from exc
        return {
            "param_groups": [
                [*pair, [[*key, val] for key, val in changes.items()]]
                for pair, changes in param_groups.items()
            ],
            "structural_ops": structural_ops,
        }

    def attach(self, bridge):
        if self.name:
            call(bridge, "vhUseLib", str(self.directory / "cds.lib"))
        else:
            call(bridge, "vhUseLib", "")

    def _detach_active_for_switch(self, bridge, action: str):
        if self.name and bridge:
            self._assert_no_dirty_gui(bridge, action)
            call(bridge, "vhCloseLibViews", self.name)
            call(bridge, "vhUseLib", "")

    def _ensure_source_lib(self, bridge, lib: str, tech: str | None, seed_cell: str | None):
        if not self.work_dir:
            raise HarnessError("E_SANDBOX", "Project work directory unavailable for library init")
        cds_lib = self.work_dir / "cds.lib"
        if not cds_lib.exists():
            cds_lib.write_text("# Initialized by Virtuoso Harness\n", encoding="utf-8")
        # Always clear any forced Scratch cds.lib BEFORE ddCreateLib so Cadence records
        # DEFINE <lib> in the root project cds.lib instead of an active Scratch cds.lib.
        if bridge:
            call(bridge, "vhUseLib", "")
        lib_dir = self.work_dir / lib
        call(bridge, "vhCreateLib", lib, str(lib_dir), tech or "", seed_cell or "vh_seed")

    def create_project(
        self,
        bridge,
        name: str,
        *,
        lib: str | None = None,
        tech: str | None = None,
        cell: str | None = None,
        seed_cell: str | None = None,
        fork: bool = True,
    ) -> dict:
        projects = self._registry.setdefault("projects", {})
        if name in projects:
            raise HarnessError("E_SANDBOX", f"Project workspace already exists: {name}")
        if len(projects) >= _MAX_PROJECTS:
            raise HarnessError("E_SANDBOX", f"Project workspace limit reached ({_MAX_PROJECTS})")

        self._detach_active_for_switch(bridge, "creating a new project")
        prev_project = self.active_project
        resolved_lib = (lib or "").strip() or _default_lib_name(name)
        project_dir = self._ensure_project_dir(name)
        now = round(time(), 3)

        try:
            self._ensure_source_lib(bridge, resolved_lib, tech, seed_cell or cell)
            projects[name] = {
                "project": name,
                "source": resolved_lib,
                "tech_lib": tech or None,
                "project_dir": project_dir,
                "created_at": now,
                "updated_at": now,
                "workspace": None,
                "views": [],
                "snapshots": [],
                "next_snapshot_seq": 0,
                "active_snapshot": None,
                "active_branch": "main",
                "branches": [],
            }
            self._registry["active_project"] = name
            self._save_manifest()
            if fork:
                fork_res = self.fork(
                    bridge,
                    resolved_lib,
                    cell,
                    project=name,
                    create_lib=False,
                    tech=tech,
                    seed_cell=seed_cell,
                )
                return {
                    **self._project_public(projects[name]),
                    "previous_project": prev_project,
                    "baseline_snapshot": fork_res.get("baseline_snapshot"),
                }
            return {
                **self._project_public(projects[name]),
                "previous_project": prev_project,
            }
        except Exception:
            # Restore previous active project's Scratch mount if creation failed
            projects.pop(name, None)
            self._registry["active_project"] = prev_project
            self._save_manifest()
            if bridge and self.name:
                try:
                    self.attach(bridge)
                except Exception:
                    pass
            raise

    def use_project(self, bridge, name: str) -> dict:
        projects = self._registry.get("projects") or {}
        if name not in projects:
            raise HarnessError("E_SANDBOX", f"Unknown project workspace: {name}")
        prev = self.active_project
        if prev == name:
            if bridge:
                self.attach(bridge)
            return {
                "switched": False,
                "already_active": True,
                **self._project_public(projects[name]),
            }
        self._detach_active_for_switch(bridge, f"switching to project {name}")
        self._registry["active_project"] = name
        projects[name]["updated_at"] = round(time(), 3)
        self._save_manifest()
        if bridge:
            self.attach(bridge)
        return {
            "switched": True,
            "previous_project": prev,
            **self._project_public(projects[name]),
        }

    def delete_project(self, bridge, name: str, *, discard_scratch: bool = False) -> dict:
        projects = self._registry.get("projects") or {}
        if name not in projects:
            raise HarnessError("E_SANDBOX", f"Unknown project workspace: {name}")
        entry = projects[name]
        scratch_name = entry.get("workspace")
        if scratch_name and not discard_scratch:
            raise HarnessError(
                "E_SANDBOX",
                f"Project '{name}' has an active Scratch ({scratch_name}). "
                "Commit/roll back it first, or pass --discard-scratch.",
            )
        was_active = self.active_project == name
        if scratch_name:
            if was_active and bridge:
                call(bridge, "vhCloseLibViews", scratch_name)
                call(bridge, "vhUseLib", "")
            folder = self.state / scratch_name
            shutil.rmtree(folder, ignore_errors=True)
        projects.pop(name, None)
        next_active = self.active_project
        if was_active:
            next_active = next(iter(sorted(projects)), None)
            self._registry["active_project"] = next_active
            if bridge:
                self.attach(bridge)
        self._save_manifest()
        return {
            "deleted": name,
            "discarded_scratch": bool(scratch_name),
            "active_project": self.active_project,
        }

    def fork(
        self,
        bridge,
        lib,
        cell=None,
        *,
        project: str | None = None,
        create_lib=False,
        tech=None,
        seed_cell=None,
    ):
        projects = self._registry.setdefault("projects", {})
        proj_name = (project or "").strip()
        if not proj_name:
            if self.active_project and not self.name:
                proj_name = self.active_project
            else:
                base_slug = _sanitize_slug(str(lib).lower(), fallback="default")
                proj_name = base_slug
                suffix = 2
                while proj_name in projects and projects[proj_name].get("workspace"):
                    proj_name = f"{base_slug}_{suffix}"
                    suffix += 1

        prev_project = self.active_project
        switching = prev_project is not None and prev_project != proj_name
        if switching:
            self._detach_active_for_switch(bridge, f"forking project {proj_name}")

        if create_lib:
            self._ensure_source_lib(bridge, lib, tech, seed_cell or cell)
        elif bridge and not switching:
            # Ensure vhFork inspects root cds.lib cleanly
            call(bridge, "vhUseLib", "")

        folder = Path(mkdtemp(dir=self.state, prefix="vh_scratch_"))
        mounted = False
        try:
            tech_name, views = call(bridge, "vhFork", lib, cell, folder.name, str(folder))
            mounted = True
            for row in views:
                row[5:5] = [Path(path).stat().st_mtime_ns for path in row[2:4]]
            info = dict(workspace=folder.name, source=lib, cell=cell, tech_lib=tech_name)
            now = round(time(), 3)
            prev_entry = projects.get(proj_name) or {}
            project_dir = prev_entry.get("project_dir") or self._ensure_project_dir(proj_name)
            projects[proj_name] = dict(
                project=proj_name,
                project_dir=project_dir,
                created_at=prev_entry.get("created_at") or now,
                updated_at=now,
                **info,
                views=views,
                snapshots=[],
                next_snapshot_seq=0,
                active_snapshot=None,
                active_branch="main",
                branches=[
                    {
                        "name": "main",
                        "parent": None,
                        "note": "Default Scratch branch",
                        "created_at": now,
                        "updated_at": now,
                        "cells_views": sorted(f"{row[0]}/{row[1]}" for row in views),
                        "views_snapshot": copy.deepcopy(views),
                    }
                ],
            )
            self._registry["active_project"] = proj_name
            self._save_manifest()
            # Automatically capture the clean forked baseline as s000 ("base") so
            # multi-round topology exploration can always return to baseline without
            # discarding other saved checkpoints.
            base = self._write_snapshot(
                label="base",
                note="Forked baseline",
                cells_views=sorted(f"{row[0]}/{row[1]}" for row in views),
            )
            return dict(
                info,
                project=proj_name,
                project_dir=project_dir,
                views=len(views),
                baseline_snapshot=base["id"],
                active_branch="main",
            )
        except Exception:
            if mounted:
                call(bridge, "vhUseLib", "")
            shutil.rmtree(folder, ignore_errors=True)
            if switching and prev_project and bridge:
                self._registry["active_project"] = prev_project
                if self.name:
                    try:
                        self.attach(bridge)
                    except Exception:
                        pass
            raise

    def _snapshots_root(self) -> Path:
        root = self.directory / "_snapshots"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        return root

    def _snapshot_public(self, entry: dict) -> dict:
        return {
            "id": entry["id"],
            "label": entry["label"],
            "note": entry.get("note") or "",
            "created_at": entry.get("created_at"),
            "views": len(entry.get("cells_views") or []),
            "cells_views": list(entry.get("cells_views") or []),
            "active": self.active.get("active_snapshot") == entry["id"],
        }

    def _write_snapshot(self, *, label: str | None, note: str | None, cells_views: list[str]) -> dict:
        snapshots = self.active.setdefault("snapshots", [])
        if len(snapshots) >= _MAX_SNAPSHOTS:
            raise HarnessError(
                "E_SANDBOX", f"Snapshot limit reached ({_MAX_SNAPSHOTS}); commit or roll back Scratch"
            )
        seq = int(self.active.get("next_snapshot_seq", len(snapshots) + 1))
        snap_id = f"s{seq:03d}"
        resolved_label = (label or "").strip() or snap_id
        if any(s["label"] == resolved_label or s["id"] == resolved_label for s in snapshots):
            raise HarnessError("E_SANDBOX", f"Snapshot label already exists: {resolved_label}")
        clean_note = str(note or "").strip()[:240]

        live_lib = self.directory / self.name
        if not live_lib.is_dir():
            raise HarnessError("E_SANDBOX", f"Missing Scratch library directory: {live_lib}")

        snap_root = self._snapshots_root()
        stage_dir = snap_root / f".tmp_{snap_id}_{secrets.token_hex(4)}"
        final_dir = snap_root / snap_id
        try:
            stage_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
            shutil.copytree(live_lib, stage_dir / "lib", ignore=_COPY_IGNORE)
            stage_dir.rename(final_dir)
        except Exception as exc:
            shutil.rmtree(stage_dir, ignore_errors=True)
            raise HarnessError("E_SANDBOX", f"Failed to capture Scratch snapshot: {exc}") from exc

        entry = {
            "id": snap_id,
            "label": resolved_label,
            "note": clean_note,
            "created_at": round(time(), 3),
            "cells_views": sorted(set(cells_views)),
            "views_snapshot": copy.deepcopy(self.active.get("views", [])),
        }
        snapshots.append(entry)
        self.active["next_snapshot_seq"] = seq + 1
        self.active["active_snapshot"] = snap_id
        self._save_manifest()
        return {**self._snapshot_public(entry), "workspace": self.name}

    def snapshot(self, bridge, *, label: str | None = None, note: str | None = None) -> dict:
        if bridge:
            try:
                dirty = call(bridge, "vhScratchDirty", self.name) or []
            except HarnessError:
                dirty = []
            if dirty:
                names = ", ".join(f"{row[0]}/{row[1]}" for row in dirty)
                raise HarnessError(
                    "E_LOCK", f"Save or discard unsaved edits in Scratch before snapshotting: {names}"
                )
        tracked = [f"{row[0]}/{row[1]}" for row in self.active.get("views", [])]
        if bridge:
            extra = [f"{c}/{v}" for c, v in self._discover_scratch_views(bridge)]
            tracked.extend(extra)
        return self._write_snapshot(label=label, note=note, cells_views=tracked)

    def list_snapshots(self) -> dict:
        snapshots = self.active.get("snapshots") or []
        return {
            "workspace": self.name,
            "source": self.active.get("source"),
            "active_snapshot": self.active.get("active_snapshot"),
            "snapshots": [self._snapshot_public(entry) for entry in snapshots],
        }

    def restore(self, bridge, target: str) -> dict:
        target = str(target or "").strip()
        snapshots = self.active.get("snapshots") or []
        entry = next(
            (s for s in snapshots if s["id"] == target or s["label"] == target),
            None,
        )
        if not entry:
            raise HarnessError("E_SANDBOX", f"Unknown Scratch snapshot: {target}")

        snap_lib = self.directory / "_snapshots" / entry["id"] / "lib"
        if not snap_lib.is_dir():
            raise HarnessError("E_SANDBOX", f"Missing snapshot files for {entry['id']}")

        live_lib = self.directory / self.name
        token = secrets.token_hex(4)
        staging = self.directory / f".restore_tmp_{token}"
        backup = self.directory / f".restore_old_{token}"

        if bridge:
            call(bridge, "vhCloseLibViews", self.name)

        moved_old = False
        try:
            shutil.copytree(snap_lib, staging, ignore=_COPY_IGNORE)
            if live_lib.exists():
                live_lib.rename(backup)
                moved_old = True
            staging.rename(live_lib)
        except Exception as exc:
            shutil.rmtree(staging, ignore_errors=True)
            if moved_old and not live_lib.exists() and backup.exists():
                try:
                    backup.rename(live_lib)
                except OSError:
                    pass
            raise HarnessError("E_SANDBOX", f"Failed to restore snapshot {entry['id']}: {exc}") from exc
        else:
            shutil.rmtree(backup, ignore_errors=True)

        if bridge:
            self.attach(bridge)

        self.active["views"] = copy.deepcopy(entry.get("views_snapshot", []))
        self.active["active_snapshot"] = entry["id"]
        self._save_manifest()
        return {
            "restored": True,
            **self._snapshot_public(entry),
            "workspace": self.name,
        }

    # ---- P2.2 Named Parallel Candidate Branches inside Scratch ----
    def _branches_root(self) -> Path:
        root = self.directory / "_branches"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        return root

    def _ensure_branches(self) -> list[dict]:
        branches = self.active.get("branches")
        if not branches:
            now = round(time(), 3)
            views = self.active.get("views", [])
            branches = [
                {
                    "name": "main",
                    "parent": None,
                    "note": "Default Scratch branch",
                    "created_at": now,
                    "updated_at": now,
                    "cells_views": sorted(f"{row[0]}/{row[1]}" for row in views),
                    "views_snapshot": copy.deepcopy(views),
                }
            ]
            self.active["branches"] = branches
            self.active.setdefault("active_branch", "main")
        return branches

    def _branch_public(self, entry: dict) -> dict:
        return {
            "name": entry["name"],
            "parent": entry.get("parent"),
            "note": entry.get("note") or "",
            "created_at": entry.get("created_at"),
            "updated_at": entry.get("updated_at"),
            "views": len(entry.get("cells_views") or []),
            "cells_views": list(entry.get("cells_views") or []),
            "active": self.active.get("active_branch", "main") == entry["name"],
        }

    def _all_live_pairs(self, bridge) -> list[tuple[str, str]]:
        seen = []
        known = set()
        for row in self.active.get("views", []):
            dst = row[3] if len(row) > 3 else ""
            if dst and not Path(dst).exists():
                continue
            pair = (row[0], row[1])
            if pair not in known:
                known.add(pair)
                seen.append(pair)
        if bridge:
            for pair in self._discover_scratch_views(bridge):
                if pair not in known:
                    known.add(pair)
                    seen.append(pair)
        return seen

    def _save_branch_state(self, bridge, branch_name: str, *, note: str | None = None) -> dict:
        branches = self._ensure_branches()
        entry = next((b for b in branches if b["name"] == branch_name), None)
        if not entry:
            raise HarnessError("E_SANDBOX", f"Unknown Scratch branch: {branch_name}")
        live_lib = self.directory / self.name
        if not live_lib.is_dir():
            raise HarnessError("E_SANDBOX", f"Missing Scratch library directory: {live_lib}")

        b_root = self._branches_root()
        target_dir = b_root / branch_name
        stage_dir = b_root / f".tmp_{branch_name}_{secrets.token_hex(4)}"
        old_dir = b_root / f".old_{branch_name}_{secrets.token_hex(4)}"

        pairs = self._all_live_pairs(bridge)
        fp = oa_edit.capture_fingerprint(bridge, self.name, pairs) if bridge else None

        try:
            stage_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
            shutil.copytree(live_lib, stage_dir / "lib", ignore=_COPY_IGNORE)
            if fp is not None:
                (stage_dir / "fingerprint.json").write_text(json_line(fp), encoding="utf-8")
            moved_old = False
            if target_dir.exists():
                target_dir.rename(old_dir)
                moved_old = True
            try:
                stage_dir.rename(target_dir)
            except Exception:
                if moved_old and old_dir.exists() and not target_dir.exists():
                    old_dir.rename(target_dir)
                raise
            finally:
                shutil.rmtree(old_dir, ignore_errors=True)
        except Exception as exc:
            shutil.rmtree(stage_dir, ignore_errors=True)
            raise HarnessError("E_SANDBOX", f"Failed to persist branch {branch_name}: {exc}") from exc

        entry["updated_at"] = round(time(), 3)
        entry["cells_views"] = sorted(f"{c}/{v}" for c, v in pairs)
        entry["views_snapshot"] = copy.deepcopy(self.active.get("views", []))
        if note is not None:
            entry["note"] = str(note).strip()[:240]
        return entry

    def _swap_live_lib(self, bridge, src_lib: Path, label: str):
        live_lib = self.directory / self.name
        token = secrets.token_hex(4)
        staging = self.directory / f".switch_tmp_{token}"
        backup = self.directory / f".switch_old_{token}"
        if bridge:
            call(bridge, "vhCloseLibViews", self.name)
        moved_old = False
        try:
            shutil.copytree(src_lib, staging, ignore=_COPY_IGNORE)
            if live_lib.exists():
                live_lib.rename(backup)
                moved_old = True
            staging.rename(live_lib)
        except Exception as exc:
            shutil.rmtree(staging, ignore_errors=True)
            if moved_old and not live_lib.exists() and backup.exists():
                try:
                    backup.rename(live_lib)
                except OSError:
                    pass
            raise HarnessError("E_SANDBOX", f"Failed to load {label}: {exc}") from exc
        else:
            shutil.rmtree(backup, ignore_errors=True)
        if bridge:
            self.attach(bridge)

    def _assert_no_dirty_gui(self, bridge, action: str):
        if bridge:
            try:
                dirty = call(bridge, "vhScratchDirty", self.name) or []
            except HarnessError:
                dirty = []
            if dirty:
                names = ", ".join(f"{row[0]}/{row[1]}" for row in dirty)
                raise HarnessError(
                    "E_LOCK", f"Save or discard unsaved edits in Scratch before {action}: {names}"
                )

    def create_branch(
        self,
        bridge,
        name: str,
        *,
        from_ref: str | None = None,
        note: str | None = None,
        stay: bool = False,
    ) -> dict:
        self._assert_no_dirty_gui(bridge, "branching")
        branches = self._ensure_branches()
        cur_name = self.active.get("active_branch", "main")
        if any(b["name"] == name for b in branches):
            raise HarnessError("E_SANDBOX", f"Branch already exists: {name}")
        if len(branches) >= _MAX_BRANCHES:
            raise HarnessError(
                "E_SANDBOX", f"Branch limit reached ({_MAX_BRANCHES}); commit or roll back Scratch"
            )

        # Persist current live branch first so nothing is lost
        self._save_branch_state(bridge, cur_name)

        src_lib = self.directory / self.name
        src_fp = self._branches_root() / cur_name / "fingerprint.json"
        parent_name = cur_name
        src_views_snap = copy.deepcopy(self.active.get("views", []))
        src_cells_views = sorted(f"{c}/{v}" for c, v in self._all_live_pairs(bridge))

        if from_ref and from_ref.strip() and from_ref.strip() != cur_name:
            ref = from_ref.strip()
            b_match = next((b for b in branches if b["name"] == ref), None)
            s_match = next(
                (s for s in (self.active.get("snapshots") or []) if s["id"] == ref or s["label"] == ref),
                None,
            )
            if b_match:
                cand_lib = self._branches_root() / b_match["name"] / "lib"
                if not cand_lib.is_dir():
                    raise HarnessError("E_SANDBOX", f"Missing stored files for branch {ref}")
                src_lib = cand_lib
                src_fp = self._branches_root() / b_match["name"] / "fingerprint.json"
                parent_name = b_match["name"]
                src_views_snap = copy.deepcopy(b_match.get("views_snapshot", []))
                src_cells_views = list(b_match.get("cells_views") or [])
            elif s_match:
                cand_lib = self.directory / "_snapshots" / s_match["id"] / "lib"
                if not cand_lib.is_dir():
                    raise HarnessError("E_SANDBOX", f"Missing snapshot files for {ref}")
                src_lib = cand_lib
                src_fp = None
                parent_name = s_match["label"]
                src_views_snap = copy.deepcopy(s_match.get("views_snapshot", []))
                src_cells_views = list(s_match.get("cells_views") or [])
            else:
                raise HarnessError("E_SANDBOX", f"Unknown source branch or snapshot: {ref}")

        b_root = self._branches_root()
        stage_dir = b_root / f".tmp_{name}_{secrets.token_hex(4)}"
        final_dir = b_root / name
        try:
            stage_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
            shutil.copytree(src_lib, stage_dir / "lib", ignore=_COPY_IGNORE)
            if src_fp and src_fp.is_file():
                shutil.copy2(src_fp, stage_dir / "fingerprint.json")
            stage_dir.rename(final_dir)
        except Exception as exc:
            shutil.rmtree(stage_dir, ignore_errors=True)
            raise HarnessError("E_SANDBOX", f"Failed to create branch {name}: {exc}") from exc

        now = round(time(), 3)
        entry = {
            "name": name,
            "parent": parent_name,
            "note": str(note or "").strip()[:240],
            "created_at": now,
            "updated_at": now,
            "cells_views": src_cells_views,
            "views_snapshot": src_views_snap,
        }
        branches.append(entry)

        switched = False
        if not stay:
            if src_lib != (self.directory / self.name):
                self._swap_live_lib(bridge, final_dir / "lib", f"branch {name}")
                self.active["views"] = copy.deepcopy(src_views_snap)
            self.active["active_branch"] = name
            switched = True
        self._save_manifest()
        return {
            **self._branch_public(entry),
            "switched": switched,
            "active_branch": self.active.get("active_branch", "main"),
            "workspace": self.name,
        }

    def list_branches(self) -> dict:
        branches = self._ensure_branches()
        return {
            "workspace": self.name,
            "source": self.active.get("source"),
            "active_branch": self.active.get("active_branch", "main"),
            "branches": [self._branch_public(entry) for entry in branches],
        }

    def switch_branch(self, bridge, name: str) -> dict:
        self._assert_no_dirty_gui(bridge, "switching branches")
        branches = self._ensure_branches()
        target = next((b for b in branches if b["name"] == name), None)
        if not target:
            raise HarnessError("E_SANDBOX", f"Unknown Scratch branch: {name}")
        cur_name = self.active.get("active_branch", "main")
        if cur_name == name:
            return {
                "switched": False,
                "already_active": True,
                **self._branch_public(target),
                "workspace": self.name,
            }
        # Persist current live branch before switching away
        self._save_branch_state(bridge, cur_name)
        target_lib = self._branches_root() / name / "lib"
        if not target_lib.is_dir():
            raise HarnessError("E_SANDBOX", f"Missing stored files for branch {name}")
        self._swap_live_lib(bridge, target_lib, f"branch {name}")
        self.active["views"] = copy.deepcopy(target.get("views_snapshot", []))
        self.active["active_branch"] = name
        self.active["active_snapshot"] = None
        self._save_manifest()
        return {
            "switched": True,
            "previous_branch": cur_name,
            **self._branch_public(target),
            "workspace": self.name,
        }

    def compare_branches(
        self,
        bridge,
        branch_a: str,
        branch_b: str,
        *,
        cell=None,
        view: str | None = None,
    ) -> dict:
        branches = self._ensure_branches()
        cur_name = self.active.get("active_branch", "main")

        def _load_fp(ref: str) -> tuple[str, dict]:
            clean = cur_name if ref in ("current", "HEAD") else ref
            if clean == cur_name:
                pairs = self._all_live_pairs(bridge)
                fp = oa_edit.capture_fingerprint(bridge, self.name, pairs)
                # Cache fresh fingerprint for active branch if directory exists
                b_dir = self._branches_root() / cur_name
                if b_dir.is_dir():
                    try:
                        (b_dir / "fingerprint.json").write_text(json_line(fp), encoding="utf-8")
                    except OSError:
                        pass
                return clean, fp
            if not any(b["name"] == clean for b in branches):
                raise HarnessError("E_SANDBOX", f"Unknown Scratch branch: {ref}")
            fp_path = self._branches_root() / clean / "fingerprint.json"
            if not fp_path.is_file():
                raise HarnessError(
                    "E_SANDBOX",
                    f"No OA fingerprint saved yet for branch {clean}. Switch to it once to capture.",
                )
            return clean, json.loads(fp_path.read_text(encoding="utf-8"))

        label_a, fp_a = _load_fp(branch_a)
        label_b, fp_b = _load_fp(branch_b)
        return oa_edit.diff_fingerprints(
            fp_a,
            fp_b,
            label_a=label_a,
            label_b=label_b,
            cell_filter=_cell_filter_set(cell),
            view_filter=(view or "").strip() or None,
        )

    def discard(self, bridge):
        scratch_name = self.name
        if not scratch_name:
            return
        if bridge:
            call(bridge, "vhCloseLibViews", scratch_name)
            call(bridge, "vhUseLib", "")
        folder = self.directory
        proj = self.active_project
        if proj and proj in self._registry.get("projects", {}):
            entry = self._registry["projects"][proj]
            entry["workspace"] = None
            entry["cell"] = None
            entry["views"] = []
            entry["snapshots"] = []
            entry["next_snapshot_seq"] = 0
            entry["active_snapshot"] = None
            entry["active_branch"] = "main"
            entry["branches"] = []
            entry["updated_at"] = round(time(), 3)
            self._save_manifest()
        try:
            shutil.rmtree(folder)
        except OSError:
            logging.exception("Cannot remove inactive Scratch directory %s", folder)

    def _discover_scratch_views(self, bridge) -> list[tuple[str, str]]:
        """Discover any new cellviews added to Scratch via structural ops or vh eval."""
        tracked = {(row[0], row[1]) for row in self.active.get("views", [])}
        extra = []
        try:
            cells = bridge.execute(f'vhCells("{self.name}")') or []
            for cell_name, view_names in cells:
                if cell_name.startswith("vhUndo"):
                    continue
                for view_name in view_names or []:
                    if (cell_name, view_name) not in tracked:
                        extra.append((cell_name, view_name))
        except Exception:
            pass
        return extra

    def _track_created_view(self, c: str, v: str, created):
        views = self.active.setdefault("views", [])
        dst_file = created[2] if isinstance(created, list) and len(created) >= 4 else ""
        counter = created[3] if isinstance(created, list) and len(created) >= 4 else 0
        mtime = Path(dst_file).stat().st_mtime_ns if dst_file and Path(dst_file).exists() else 0
        for row in views:
            if row[0] == c and row[1] == v:
                row[3] = dst_file or row[3]
                row[6] = mtime
                return
        views.append([c, v, "", dst_file, 0, 0, mtime, counter])

    def run(self, bridge, method, params, groups):
        if method == "ws.projects":
            return self.list_projects()
        if method == "ws.new":
            return self.create_project(
                bridge,
                params["name"],
                lib=params.get("lib"),
                tech=params.get("tech"),
                cell=params.get("cell"),
                seed_cell=params.get("seed_cell"),
                fork=not bool(params.get("no_fork", False)),
            )
        if method == "ws.use":
            return self.use_project(bridge, params["name"])
        if method == "ws.delete-project":
            return self.delete_project(
                bridge,
                params["name"],
                discard_scratch=bool(params.get("discard_scratch", False)),
            )
        if method == "ws.fork":
            return self.fork(
                bridge,
                params["lib"],
                params.get("cell"),
                project=params.get("project"),
                create_lib=bool(params.get("create_lib", False)),
                tech=params.get("tech"),
                seed_cell=params.get("seed_cell"),
            )
        if method == "ws.rollback":
            self.discard(bridge)
            return {"rolled_back": True}
        if method == "ws.snapshot":
            return self.snapshot(bridge, label=params.get("label"), note=params.get("note"))
        if method == "ws.snapshots":
            return self.list_snapshots()
        if method == "ws.restore":
            return self.restore(bridge, params["target"])
        if method == "ws.branch":
            return self.create_branch(
                bridge,
                params["name"],
                from_ref=params.get("from_ref"),
                note=params.get("note"),
                stay=bool(params.get("stay", False)),
            )
        if method == "ws.branches":
            return self.list_branches()
        if method == "ws.switch":
            return self.switch_branch(bridge, params["name"])
        if method == "ws.compare":
            return self.compare_branches(
                bridge,
                params["branch_a"],
                params["branch_b"],
                cell=params.get("cell"),
                view=params.get("view"),
            )
        path = str(self.directory / self.name)
        if groups:
            param_groups = groups["param_groups"]
            structural_ops = groups["structural_ops"]
            results = {}
            if structural_ops:
                applied = []
                for step in structural_ops:
                    c, v = step["cell"], step["view"]
                    action = step.get("action")
                    if action == "delete_view":
                        call(bridge, "vhDeleteView", self.name, c, v)
                        self.active["views"] = [
                            row for row in self.active.get("views", []) if not (row[0] == c and row[1] == v)
                        ]
                        self._save_manifest()
                        applied.append({"cell": c, "view": v, "deleted": True})
                        continue
                    if action == "create_symbol":
                        sym = call(
                            bridge, "vhCreateSymbol", self.name, c, step.get("source_view") or "schematic"
                        )
                        self._track_created_view(c, "symbol", sym)
                        self._save_manifest()
                        pins = sym[4] if isinstance(sym, list) and len(sym) >= 5 else []
                        applied.append(
                            {
                                "cell": c,
                                "view": "symbol",
                                "created_symbol": True,
                                "pins": [
                                    {"name": p[0], "direction": p[1], "side": p[2], "xy": p[3]}
                                    for p in (pins or [])
                                ],
                                "verified": True,
                            }
                        )
                        continue
                    if step.get("replace"):
                        created = call(
                            bridge, "vhReplaceView", self.name, c, v, step.get("view_type") or ""
                        )
                        self._track_created_view(c, v, created)
                        self._save_manifest()
                    elif step.get("create"):
                        created = call(
                            bridge, "vhCreateCell", self.name, c, v, step.get("view_type") or ""
                        )
                        self._track_created_view(c, v, created)
                        self._save_manifest()
                    if step["ops"]:
                        applied.append(oa_edit.apply_ops(bridge, self.name, c, v, step["ops"]))
                    else:
                        applied.append({"cell": c, "view": v, "ops_applied": 0, "verified": True})
                results["ops"] = applied
            if param_groups:
                edit_res = oa_edit.edit(
                    bridge, self.name, path, param_groups, patch=method == "edit.patch"
                )
                if self.active.get("active_snapshot") is not None:
                    self.active["active_snapshot"] = None
                    self._save_manifest()
                if not structural_ops:
                    return edit_res
                results.update(edit_res)
            if self.active.get("active_snapshot") is not None:
                self.active["active_snapshot"] = None
                self._save_manifest()
            results.setdefault("verified", True)
            return results

        source = self.active["source"]
        changed, compare = [], []
        force = params.get("force") is True
        include_all = params.get("all") is True
        keep_scratch = params.get("keep") is True
        cell_filter = _cell_filter_set(params.get("cell"))
        view_filter = (params.get("view") or "").strip() or None

        def _matches_filter(c: str, v: str) -> bool:
            if cell_filter and c not in cell_filter:
                return False
            if view_filter and v != view_filter:
                return False
            return True

        views = self.active.get("views", [])
        tracked_pairs = [row[:2] for row in views]
        counters = call(bridge, "vhCounters", self.name, tracked_pairs) if tracked_pairs else []
        all_dirty_cells = set()
        dirty_unselected = 0
        pruned_views = []
        kept_rows = []
        deleted_views = []

        for row, current in zip(views, counters, strict=True):
            cell, view, src, dst, counter, original, copied, *baseline = row
            src_exists = bool(src) and Path(src).exists()
            dst_exists = (current is not None) and bool(dst) and Path(dst).exists()
            if not dst_exists:
                if not src_exists:
                    # Scratch-only temporary view (e.g. deleted via ddDeleteObj / vh eval) — prune cleanly.
                    pruned_views.append(f"{cell}/{view}")
                    continue
                kept_rows.append(row)
                all_dirty_cells.add(cell)
                if method == "ws.diff" and _matches_filter(cell, view):
                    deleted_views.append(
                        {
                            "cell": cell,
                            "view": view,
                            "deleted_in_scratch": True,
                            "new_view": False,
                            "instances": {"added": [], "removed": [], "changed_master": []},
                            "connectivity": {
                                "added_nets": [],
                                "removed_nets": [],
                                "pin_changes": [],
                                "term_changes": [],
                            },
                        }
                    )
                continue
            kept_rows.append(row)
            try:
                conflict = src_exists and Path(src).stat().st_mtime_ns != original
                touched = Path(dst).stat().st_mtime_ns != copied
            except OSError as exc:
                raise HarnessError("E_SANDBOX", f"Missing OA file for {cell}/{view}") from exc
            dirty = (not src_exists) or (current != (baseline[0] if baseline else counter))
            if dirty or touched or conflict:
                all_dirty_cells.add(cell)
            if method == "ws.diff" and (dirty or touched or conflict):
                if _matches_filter(cell, view):
                    compare.append((cell, view, src_exists))
            if dirty and method == "ws.commit":
                if not _matches_filter(cell, view):
                    dirty_unselected += 1
                    continue
                if not src_exists:
                    changed.append([cell, view, None, ""])
                else:
                    if conflict and not force:
                        raise HarnessError("E_SANDBOX", f"Source changed since fork: {cell}/{view}")
                    changed.append([cell, view, None if force else str(counter), src])

        if pruned_views:
            self.active["views"] = kept_rows
            views = kept_rows
            self._save_manifest()

        discovered = self._discover_scratch_views(bridge)
        for cell, view in discovered:
            all_dirty_cells.add(cell)
            if method == "ws.diff":
                if _matches_filter(cell, view):
                    compare.append((cell, view, False))
            elif method == "ws.commit":
                if _matches_filter(cell, view):
                    changed.append([cell, view, None, ""])
                else:
                    dirty_unselected += 1

        if method == "ws.diff":
            out = oa_edit.diff(bridge, source, self.name, compare, include_all=include_all)
            if deleted_views:
                out["views"] = list(out.get("views") or []) + deleted_views
            out["all_dirty_cells"] = sorted(all_dirty_cells)
            out["active_branch"] = self.active.get("active_branch", "main")
            if pruned_views:
                out["pruned_missing_views"] = pruned_views
            if cell_filter:
                out["filtered_cells"] = sorted(cell_filter)
            if view_filter:
                out["filtered_view"] = view_filter
            return out

        if method != "ws.commit":
            raise HarnessError("E_SANDBOX", "Expected an explicit commit")

        committed_pairs = []
        if changed:
            existing_batch = [row for row in changed if row[3]]
            new_cells = [row for row in changed if not row[3]]
            if existing_batch:
                call(bridge, "vhBatch", self.name, path, source, existing_batch)
            for cell, view, _, _ in new_cells:
                call(bridge, "vhInstall", self.name, source, cell, view)
            committed_pairs = [(row[0], row[1]) for row in changed]

        # Selective commit with --keep (or when unselected dirty views remain AND user filtered)
        selective = bool(cell_filter or view_filter)
        if keep_scratch or (selective and dirty_unselected > 0):
            # Refresh baselines for every committed view so future diffs show them clean
            committed_set = set(committed_pairs)
            src_paths = (
                call(bridge, "vhViewPaths", [[source, c, v] for c, v in committed_pairs]) or []
                if committed_pairs
                else []
            )
            dst_paths = (
                call(bridge, "vhViewPaths", [[self.name, c, v] for c, v in committed_pairs]) or []
                if committed_pairs
                else []
            )
            src_counters = (
                call(bridge, "vhCounters", source, [[c, v] for c, v in committed_pairs]) or []
                if committed_pairs
                else []
            )
            dst_counters = (
                call(bridge, "vhCounters", self.name, [[c, v] for c, v in committed_pairs]) or []
                if committed_pairs
                else []
            )
            refreshed = {}
            for (c, v), sp, dp, sc, dc in zip(committed_pairs, src_paths, dst_paths, src_counters, dst_counters):
                s_mt = Path(sp).stat().st_mtime_ns if sp and Path(sp).exists() else 0
                d_mt = Path(dp).stat().st_mtime_ns if dp and Path(dp).exists() else 0
                refreshed[(c, v)] = [c, v, sp or "", dp or "", sc, s_mt, d_mt, dc]
            new_views = []
            seen_pairs = set()
            for row in views:
                pair = (row[0], row[1])
                seen_pairs.add(pair)
                new_views.append(refreshed.get(pair, row))
            for pair in committed_set - seen_pairs:
                if pair in refreshed:
                    new_views.append(refreshed[pair])
            self.active["views"] = new_views
            self._save_manifest()
            return {
                "committed": len(changed),
                "committed_views": [f"{c}/{v}" for c, v in committed_pairs],
                "kept_scratch": True,
                "remaining_dirty": dirty_unselected,
                "source": source,
                "workspace": self.name,
            }

        self.discard(bridge)
        return {
            "committed": len(changed),
            "committed_views": [f"{c}/{v}" for c, v in committed_pairs],
            "kept_scratch": False,
            "source": source,
        }
