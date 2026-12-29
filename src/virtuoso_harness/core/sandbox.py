"""One persistent Scratch library per project with multi-step checkpoints.

Only explicit commit targets the source library. Snapshots live inside the
Scratch directory and are cleaned up automatically on commit or rollback.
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
_COPY_IGNORE = shutil.ignore_patterns("*.cdslck*", "vhUndo*")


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


def _patch(method, params):
    if method == "edit.patch":
        raw = params["patch"]
        batch = json.loads(raw) if isinstance(raw, str) else raw
        return batch if isinstance(batch, list) else [batch]
    pairs = [s.partition("=") for s in params["params"]]
    if any(not sep for _, sep, _ in pairs) or len({k for k, _, _ in pairs}) != len(pairs):
        raise ValueError("Expected unique PARAM=VAL assignments")
    return [{**params, "params": {k: v for k, _, v in pairs}}]


class Sandbox:
    def __init__(self, state: Path, work_dir: Path | None = None):
        self.manifest = state / "workspace.json"
        self.work_dir = work_dir
        self.active = json.loads(self.manifest.read_text()) if self.manifest.exists() else {}

    @property
    def name(self):
        return self.active.get("workspace")

    @property
    def directory(self):
        if not self.name.startswith("vh_scratch_") or Path(self.name).name != self.name:
            raise HarnessError("E_SANDBOX", "Invalid Scratch directory in workspace manifest")
        return self.manifest.parent / self.name

    def _save_manifest(self):
        tmp = self.directory / "manifest.tmp"
        tmp.write_text(json_line(self.active), encoding="utf-8")
        tmp.replace(self.manifest)

    def prepare(self, method, params):
        """Validate the entire patch before starting Virtuoso or touching a view."""
        if method == "ws.fork":
            if self.name:
                raise HarnessError("E_SANDBOX", "Commit or roll back the active workspace first")
            return
        if not self.name:
            raise HarnessError("E_SANDBOX", "Run vh ws fork first")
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
            for item in _patch(method, params):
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
                if item.get("create_symbol"):
                    structural_ops.append(
                        {
                            "cell": pair[0],
                            "view": "symbol",
                            "action": "create_symbol",
                            "source_view": item.get("source_view", "schematic"),
                            "ops": [],
                        }
                    )
                    continue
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

    def _ensure_source_lib(self, bridge, lib: str, tech: str | None, seed_cell: str | None):
        if not self.work_dir:
            raise HarnessError("E_SANDBOX", "Project work directory unavailable for library init")
        cds_lib = self.work_dir / "cds.lib"
        if not cds_lib.exists():
            cds_lib.write_text("# Initialized by Virtuoso Harness\n", encoding="utf-8")
        lib_dir = self.work_dir / lib
        call(bridge, "vhCreateLib", lib, str(lib_dir), tech or "", seed_cell or "vh_seed")

    def fork(self, bridge, lib, cell=None, *, create_lib=False, tech=None, seed_cell=None):
        if create_lib:
            self._ensure_source_lib(bridge, lib, tech, seed_cell or cell)
        folder = Path(mkdtemp(dir=self.manifest.parent, prefix="vh_scratch_"))
        mounted = False
        try:
            tech_name, views = call(bridge, "vhFork", lib, cell, folder.name, str(folder))
            mounted = True
            for row in views:
                row[5:5] = [Path(path).stat().st_mtime_ns for path in row[2:4]]
            info = dict(workspace=folder.name, source=lib, cell=cell, tech_lib=tech_name)
            now = round(time(), 3)
            self.active = dict(
                info,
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
            self._save_manifest()
            # Automatically capture the clean forked baseline as s000 ("base") so
            # multi-round topology exploration can always return to baseline without
            # discarding other saved checkpoints.
            base = self._write_snapshot(
                label="base",
                note="Forked baseline",
                cells_views=sorted(f"{row[0]}/{row[1]}" for row in views),
            )
            return dict(info, views=len(views), baseline_snapshot=base["id"], active_branch="main")
        except Exception:
            if mounted:
                call(bridge, "vhUseLib", "")
            shutil.rmtree(folder, ignore_errors=True)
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
        if bridge:
            call(bridge, "vhCloseLibViews", self.name)
            call(bridge, "vhUseLib", "")
        folder = self.directory
        self.manifest.unlink()
        self.active = {}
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
        if method == "ws.fork":
            return self.fork(
                bridge,
                params["lib"],
                params.get("cell"),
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

        for row, current in zip(views, counters, strict=True):
            cell, view, src, dst, counter, original, copied, *baseline = row
            src_exists = bool(src) and Path(src).exists()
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
            out["all_dirty_cells"] = sorted(all_dirty_cells)
            out["active_branch"] = self.active.get("active_branch", "main")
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
