"""Lightweight per-project Design Provenance & Stale Artifact Tracker.

Tracks monotonic schematic/layout revision counters and stamps every simulation,
netlist export, and DRC/LVS/PEX run so agents immediately know when results are
out-of-date after an OA edit, checkpoint restore, or branch switch.
"""

from __future__ import annotations

import json
from pathlib import Path
from time import time

_SCHEMA_VERSION = 1


class ProvenanceTracker:
    """Persist per-project design revision counters and artifact freshness under state_dir."""

    def __init__(self, state_dir: Path):
        self.path = state_dir / "provenance.json"
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("projects"), dict):
                    return raw
            except (OSError, ValueError):
                pass
        return {"version": _SCHEMA_VERSION, "projects": {}}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _entry(self, project: str | None) -> dict:
        key = str(project or "__default__")
        proj = self._data["projects"].get(key)
        if not isinstance(proj, dict):
            proj = {
                "schematic_rev": 0,
                "layout_rev": 0,
                "last_oa_hash": None,
                "updated_at": round(time(), 3),
                "artifacts": {},
            }
            self._data["projects"][key] = proj
        return proj

    def bump_view(
        self,
        project: str | None,
        view: str | None,
        *,
        cell: str | None = None,
        reason: str = "edit",
    ) -> dict:
        """Increment schematic_rev and/or layout_rev after an OA mutation."""
        proj = self._entry(project)
        vlow = str(view or "").lower()
        now = round(time(), 3)
        if not vlow or vlow == "both":
            proj["schematic_rev"] = int(proj.get("schematic_rev", 0)) + 1
            proj["layout_rev"] = int(proj.get("layout_rev", 0)) + 1
        elif "layout" in vlow:
            proj["layout_rev"] = int(proj.get("layout_rev", 0)) + 1
        else:
            proj["schematic_rev"] = int(proj.get("schematic_rev", 0)) + 1
        proj["updated_at"] = now
        proj["last_mutation"] = {"view": view or "both", "cell": cell, "reason": reason, "ts": now}
        self._save()
        return self.summary(project)

    def record_artifact(
        self,
        project: str | None,
        kind: str,
        *,
        depends_on: tuple[str, ...],
        meta: dict | None = None,
    ) -> None:
        """Stamp a simulation, netlist export, or verification result with current design revisions."""
        proj = self._entry(project)
        now = round(time(), 3)
        if meta and meta.get("oa_hash"):
            proj["last_oa_hash"] = meta["oa_hash"]
        proj["artifacts"][kind] = {
            "kind": kind,
            "depends_on": list(depends_on),
            "schematic_rev": int(proj.get("schematic_rev", 0)),
            "layout_rev": int(proj.get("layout_rev", 0)),
            "oa_hash": proj.get("last_oa_hash"),
            "ts": now,
            "meta": meta or {},
        }
        proj["updated_at"] = now
        self._save()

    def summary(self, project: str | None) -> dict:
        """Compute current freshness/staleness of every tracked artifact for a project."""
        proj = self._entry(project)
        cur_sch = int(proj.get("schematic_rev", 0))
        cur_lay = int(proj.get("layout_rev", 0))
        artifacts_out: dict[str, dict] = {}
        stale_list: list[str] = []

        for kind, rec in sorted((proj.get("artifacts") or {}).items()):
            deps = set(rec.get("depends_on") or ())
            reasons: list[str] = []
            if "schematic" in deps and int(rec.get("schematic_rev", -1)) < cur_sch:
                reasons.append(f"schematic modified (rev {rec.get('schematic_rev')} -> {cur_sch})")
            if "layout" in deps and int(rec.get("layout_rev", -1)) < cur_lay:
                reasons.append(f"layout modified (rev {rec.get('layout_rev')} -> {cur_lay})")
            is_stale = bool(reasons)
            if is_stale:
                stale_list.append(kind)
            artifacts_out[kind] = {
                "stale": is_stale,
                "reason": "; ".join(reasons) if reasons else None,
                "schematic_rev": rec.get("schematic_rev"),
                "layout_rev": rec.get("layout_rev"),
                "ts": rec.get("ts"),
                **(rec.get("meta") or {}),
            }

        return {
            "project": project,
            "schematic_rev": cur_sch,
            "layout_rev": cur_lay,
            "last_oa_hash": proj.get("last_oa_hash"),
            "stale_artifacts": stale_list,
            "all_fresh": len(stale_list) == 0,
            "artifacts": artifacts_out,
        }
