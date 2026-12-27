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
    def __init__(self, state: Path):
        self.manifest = state / "workspace.json"
        self.active = json.loads(self.manifest.read_text()) if self.manifest.exists() else {}

    @property
    def name(self):
        return self.active.get("workspace")

    @property
    def directory(self):
        if not self.name.startswith("vh_scratch_") or Path(self.name).name != self.name:
            raise HarnessError("E_SANDBOX", "Invalid Scratch directory in workspace manifest")
        return self.manifest.parent / self.name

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
        groups = {}
        allowed = {(row[0], row[1]) for row in self.active["views"]}
        try:
            for item in _patch(method, params):
                pair = item["cell"], item["view"]
                if item["lib"] != self.name or pair not in allowed:
                    raise ValueError(f"Target must be a forked view in {self.name}")
                inst, values = item["inst"], item["params"]
                if (
                    not isinstance(inst, str)
                    or not inst
                    or not isinstance(values, dict)
                    or not values
                ):
                    raise ValueError("Each edit needs an instance and a nonempty params object")
                changes = groups.setdefault(pair, {})
                for name, value in values.items():
                    if (
                        not name
                        or (inst, name) in changes
                        or not isinstance(value, (str, int, float))
                    ):
                        raise ValueError(f"Invalid or duplicate parameter {inst}/{name}")
                    changes[inst, name] = value if isinstance(value, str) else json_line(value)
            if not groups:
                raise ValueError("Empty patch")
        except (KeyError, ValueError, TypeError) as exc:
            raise HarnessError("E_SANDBOX", f"Invalid edit: {exc}") from exc
        return [
            [*pair, [[*key, val] for key, val in changes.items()]]
            for pair, changes in groups.items()
        ]

    def attach(self, bridge):
        if self.name:
            call(bridge, "vhUseLib", str(self.directory / "cds.lib"))

    def fork(self, bridge, lib, cell=None):
        folder = Path(mkdtemp(dir=self.manifest.parent, prefix="vh_scratch_"))
        mounted = False
        try:
            tech, views = call(bridge, "vhFork", lib, cell, folder.name, str(folder))
            mounted = True
            for row in views:
                row[5:5] = [Path(path).stat().st_mtime_ns for path in row[2:4]]
            info = dict(workspace=folder.name, source=lib, cell=cell, tech_lib=tech)
            path = folder / "manifest.tmp"
            path.write_text(json_line(dict(info, views=views)))
            path.replace(self.manifest)
            self.active = dict(info, views=views)
            return dict(info, views=len(views))
        except Exception:
            if mounted:
                call(bridge, "vhUseLib", "")
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def discard(self, bridge):
        if bridge:
            call(bridge, "vhUseLib", "")
        folder = self.directory
        self.manifest.unlink()
        self.active = {}
        try:
            shutil.rmtree(folder)
        except OSError:
            logging.exception("Cannot remove inactive Scratch directory %s", folder)

    def run(self, bridge, method, params, groups):
        if method == "ws.fork":
            return self.fork(bridge, **params)
        if method == "ws.rollback":
            self.discard(bridge)
            return {"rolled_back": True}
        path = str(self.directory / self.name)
        if groups:
            return oa_edit.edit(bridge, self.name, path, groups, patch=method == "edit.patch")
        source = self.active["source"]
        changed, compare = [], []
        force = params.get("force") is True
        views = self.active["views"]
        counters = call(bridge, "vhCounters", self.name, [row[:2] for row in views])
        for row, current in zip(views, counters, strict=True):
            cell, view, src, dst, counter, original, copied, *baseline = row
            try:
                conflict = Path(src).stat().st_mtime_ns != original
                touched = Path(dst).stat().st_mtime_ns != copied
            except OSError as exc:
                raise HarnessError("E_SANDBOX", f"Missing OA file for {cell}/{view}") from exc
            # Same-tick saves may keep mtime. Pre-v7 manifests only have a source counter.
            dirty = current != (baseline[0] if baseline else counter)
            if method == "ws.diff" and (dirty or touched or conflict):
                compare.append((cell, view))
            if dirty and method == "ws.commit":
                if conflict and not force:
                    raise HarnessError("E_SANDBOX", f"Source changed since fork: {cell}/{view}")
                changed.append([cell, view, None if force else str(counter), src])
        if method == "ws.diff":
            return oa_edit.diff(bridge, source, self.name, compare)
        if method != "ws.commit":
            raise HarnessError("E_SANDBOX", "Expected an explicit commit")
        if changed:
            call(bridge, "vhBatch", self.name, path, source, changed)
        self.discard(bridge)
        return {"committed": len(changed), "source": source}
