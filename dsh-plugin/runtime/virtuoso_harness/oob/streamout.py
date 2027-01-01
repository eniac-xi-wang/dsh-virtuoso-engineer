"""Daemon-side, read-only OA export. No SSH, Qt or KLayout requirement here."""

import gzip
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory

from virtuoso_bridge.virtuoso.layout.xstream import parse_xstream_log

from ..core.protocol import Artifact, HarnessError
from ..driver.bridge_adapter import call
from . import layout_snap


def _stamp(files):
    return [(s.st_mtime_ns, s.st_size) for s in map(Path.stat, files)]


@dataclass
class _Export:
    folder: TemporaryDirectory
    gds: Path
    top: str
    sources: list[Path]
    stamp: list
    warnings: int

    def current(self):
        try:
            return self.gds.is_file() and self.stamp == _stamp(self.sources)
        except FileNotFoundError:
            return False

    def compressed(self):
        path = self.gds.with_suffix(".gds.gz")
        if not path.exists():
            tmp = path.with_suffix(".part")
            with self.gds.open("rb") as src, gzip.open(tmp, "wb", compresslevel=1) as out:
                copyfileobj(src, out)
            tmp.replace(path)
        return path


def _export(bridge, state, ref, source, cds, layer_map):
    lib, cell, view = ref
    folder = TemporaryDirectory(prefix="layout-", dir=state)
    root = Path(folder.name)
    gds, log = root / "view.gds", root / "export.log"
    (root / "cds.lib").write_text(f"INCLUDE {cds}\n")
    args = [
        os.getenv("VH_STRMOUT", "strmout"),
        "-library",
        lib,
        "-topCell",
        cell,
        "-view",
        view,
        "-strmFile",
        gds,
        "-runDir",
        root,
        "-logFile",
        log,
        "-verbose",
    ]
    files = [source, cds]
    if layer_map:
        args.extend(["-layerMap", layer_map])
        files.append(layer_map)
    with (root / "console").open("wb") as out:
        proc = subprocess.run(args, cwd=root, stdout=out, stderr=subprocess.STDOUT, timeout=90)
    text = (log if log.exists() else root / "console").read_text(errors="replace")
    # IC618 capitalizes the V in the XSTRM-223 log, unlike some XStream releases.
    report = parse_xstream_log(text.replace("Translating cellView ", "Translating cellview "))
    if (
        proc.returncode
        or report.errors
        or report.error_count
        or report.terminal_failures
        or not report.completed
        or not gds.is_file()
        or not gds.stat().st_size
    ):
        detail = next(iter(report.errors or report.terminal_failures), text.strip()[-360:])
        raise HarnessError("E_RENDER", f"strmout failed ({proc.returncode}): {detail}")
    top = cell
    children = set()
    for item in report.translated_structures:
        target = item.library, item.cell, item.view
        if target == ref:
            top = item.structure
        else:
            children.add(target)
    paths = (call(bridge, "vhViewPaths", sorted(children)) or []) if children else []
    files.extend(Path(p) for p in paths if p)
    # A generated master can lack a backing file. Do not reuse an unverifiable hierarchy.
    stamp = _stamp(files) if len(paths) == len(children) and all(paths) else []
    return _Export(folder, gds, top, files, stamp, report.warning_count or 0)


class LayoutCache:
    """Small per-daemon cache keyed by OA identity, independent of the viewport."""

    def __init__(self, work_dir, state):
        self.work_dir, self.state = work_dir, state
        self.entries = {}

    def _file(self, name):
        if name:
            path = (self.work_dir / Path(name).expanduser()).resolve()
            if not path.is_file():
                raise HarnessError("E_RENDER", f"No such layer file on daemon: {path}")
            return path

    def prepare(
        self,
        lib,
        cell,
        view,
        roi=None,
        layers="auto",
        render_side="auto",
        drc=None,
        drc_report=None,
        layer_map=None,
        lyp=None,
        hide_labels=False,
        label_size=10.5,
    ):
        side = layout_snap.render_side(render_side)
        drc_boxes = [layout_snap.box(b) for b in drc or []]
        drc_labels = ["" for _ in drc_boxes]
        if drc_report:
            from . import verify_runner

            report_path = self._file(drc_report)
            parsed = verify_runner.parse_drc_report(report_path)
            for rule in parsed.get("rules", []):
                rname = rule.get("rule") or "DRC"
                for b in rule.get("boxes", []):
                    drc_boxes.append(b)
                    drc_labels.append(rname)
        return dict(
            ref=(lib, cell, view),
            side=side,
            roi=layout_snap.box(roi) if roi else None,
            drc=drc_boxes[:40],
            drc_labels=drc_labels[:40],
            layers=layers or "auto",
            layer_map=self._file(layer_map or os.getenv("VH_LAYER_MAP")),
            lyp=self._file(lyp or os.getenv("VH_LYP")),
            hide_labels=bool(hide_labels),
            label_size=float(label_size or 10.5),
        )

    def snapshot(
        self,
        bridge,
        *,
        ref,
        side,
        roi,
        drc,
        drc_labels,
        layers,
        layer_map,
        lyp,
        hide_labels=False,
        label_size=10.5,
    ):
        try:
            source, cds, default_map = call(bridge, "vhLayoutSource", ref)
            paths = Path(source), Path(cds), layer_map or self._file(default_map)
            selected = layout_snap.select_layers(layers, paths[2], lyp)
            key = ref, paths
            entry = self.entries.get(key)
            hit = entry is not None and entry.current()
            if not hit:
                entry = _export(bridge, self.state, ref, *paths)
                if key not in self.entries and len(self.entries) >= 8:
                    self.entries.pop(next(iter(self.entries)))
                self.entries[key] = entry
            plan = dict(
                top=entry.top,
                layers=selected,
                roi=roi,
                drc=drc,
                drc_labels=drc_labels,
                hide_labels=hide_labels,
                label_size=label_size,
            )
            info = dict(
                lib=ref[0],
                cell=ref[1],
                view=ref[2],
                render_side=side,
                cache_hit=hit,
                export_warnings=entry.warnings,
            )
            if side == "local":
                return Artifact(dict(info, gds_gzip=plan), entry.compressed())
            png = layout_snap.render(entry.gds, **plan)
            png.metadata.update(info)
            return png
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise HarnessError("E_RENDER", str(exc)) from exc
