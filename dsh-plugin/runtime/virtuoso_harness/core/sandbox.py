"""One persistent Scratch library per project. Only commit targets the source."""

import json
import logging
import shutil
from pathlib import Path
from tempfile import mkdtemp

from ..driver import oa_edit
from ..driver.bridge_adapter import call
from ..output import json_line
from .protocol import HarnessError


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
                if "ops" in item:
                    ops = item["ops"]
                    create = bool(item.get("create", False))
                    if not isinstance(ops, list) or not ops:
                        raise ValueError("Structural patch item requires a non-empty ops array")
                    if not create and pair not in allowed:
                        # Allow creating new cellviews explicitly via create=true or targeting existing Scratch views
                        pass
                    structural_ops.append(
                        {
                            "cell": pair[0],
                            "view": pair[1],
                            "create": create,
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
            self.active = dict(info, views=views)
            self._save_manifest()
            return dict(info, views=len(views))
        except Exception:
            if mounted:
                call(bridge, "vhUseLib", "")
            shutil.rmtree(folder, ignore_errors=True)
            raise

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
        path = str(self.directory / self.name)
        if groups:
            param_groups = groups["param_groups"]
            structural_ops = groups["structural_ops"]
            results = {}
            if structural_ops:
                applied = []
                for step in structural_ops:
                    c, v = step["cell"], step["view"]
                    if step["create"]:
                        created = call(
                            bridge, "vhCreateCell", self.name, c, v, step.get("view_type") or ""
                        )
                        existing = {(row[0], row[1]) for row in self.active.get("views", [])}
                        if (c, v) not in existing and isinstance(created, list) and len(created) >= 4:
                            dst_file = created[2]
                            mtime = Path(dst_file).stat().st_mtime_ns if dst_file and Path(dst_file).exists() else 0
                            self.active.setdefault("views", []).append(
                                [c, v, "", dst_file, 0, 0, mtime, created[3]]
                            )
                            self._save_manifest()
                    applied.append(oa_edit.apply_ops(bridge, self.name, c, v, step["ops"]))
                results["ops"] = applied
            if param_groups:
                edit_res = oa_edit.edit(
                    bridge, self.name, path, param_groups, patch=method == "edit.patch"
                )
                if not structural_ops:
                    return edit_res
                results.update(edit_res)
            results.setdefault("verified", True)
            return results

        source = self.active["source"]
        changed, compare = [], []
        force = params.get("force") is True
        include_all = params.get("all") is True
        views = self.active.get("views", [])
        tracked_pairs = [row[:2] for row in views]
        counters = call(bridge, "vhCounters", self.name, tracked_pairs) if tracked_pairs else []
        for row, current in zip(views, counters, strict=True):
            cell, view, src, dst, counter, original, copied, *baseline = row
            src_exists = bool(src) and Path(src).exists()
            try:
                conflict = src_exists and Path(src).stat().st_mtime_ns != original
                touched = Path(dst).stat().st_mtime_ns != copied
            except OSError as exc:
                raise HarnessError("E_SANDBOX", f"Missing OA file for {cell}/{view}") from exc
            dirty = (not src_exists) or (current != (baseline[0] if baseline else counter))
            if method == "ws.diff" and (dirty or touched or conflict):
                compare.append((cell, view, src_exists))
            if dirty and method == "ws.commit":
                if not src_exists:
                    changed.append([cell, view, None, ""])
                else:
                    if conflict and not force:
                        raise HarnessError("E_SANDBOX", f"Source changed since fork: {cell}/{view}")
                    changed.append([cell, view, None if force else str(counter), src])
        if method == "ws.diff":
            for cell, view in self._discover_scratch_views(bridge):
                compare.append((cell, view, False))
            return oa_edit.diff(bridge, source, self.name, compare, include_all=include_all)
        if method != "ws.commit":
            raise HarnessError("E_SANDBOX", "Expected an explicit commit")
        if changed:
            # New cells without a source file are installed via vhInstall directly; existing cells use vhBatch
            existing_batch = [row for row in changed if row[3]]
            new_cells = [row for row in changed if not row[3]]
            if existing_batch:
                call(bridge, "vhBatch", self.name, path, source, existing_batch)
            for cell, view, _, _ in new_cells:
                call(bridge, "vhInstall", self.name, source, cell, view)
        self.discard(bridge)
        return {"committed": len(changed), "source": source}
