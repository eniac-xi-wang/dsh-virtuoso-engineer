"""Generic parsers and command builders for pluggable DRC, LVS, and PEX verification jobs."""

import json
import os
import re
import shlex
import shutil
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

_NUM_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_CALIBRE_RULE_RE = re.compile(r"^([A-Za-z0-9_.\-]+)\s*$")
_CALIBRE_COUNTS_RE = re.compile(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+")


def _box_from_points(pts: list[tuple[float, float]]) -> list[float] | None:
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if x0 == x1:
        x0 -= 0.05
        x1 += 0.05
    if y0 == y1:
        y0 -= 0.05
        y1 += 0.05
    return [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


def _parse_lyrdb_value(text: str) -> list[float] | None:
    nums = [float(m) for m in _NUM_RE.findall(text or "")]
    if len(nums) < 4:
        return None
    pts = [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
    return _box_from_points(pts)


def parse_lyrdb(path: Path, *, max_boxes: int = 40) -> dict:
    """Parse a KLayout XML report database (.lyrdb) into compact grouped rules and µm boxes."""
    tree = ET.parse(path)
    root = tree.getroot()
    grouped: dict[str, list[list[float]]] = defaultdict(list)
    counts: dict[str, int] = defaultdict(int)
    total = 0
    for item in root.iter("item"):
        cat = (item.findtext("category") or "DRC").strip().strip("'\"")
        counts[cat] += 1
        total += 1
        if len(grouped[cat]) >= 8:
            continue
        for val in item.findall(".//value"):
            box = _parse_lyrdb_value(val.text or "")
            if box:
                grouped[cat].append(box)
                break
    rules = []
    flat_boxes = []
    for name, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        sample_boxes = grouped.get(name, [])[:8]
        rules.append({"rule": name, "count": cnt, "boxes": sample_boxes})
        for b in sample_boxes:
            if len(flat_boxes) < max_boxes:
                flat_boxes.append(b)
    return {
        "engine": "drc",
        "format": "lyrdb",
        "clean": total == 0,
        "total_violations": total,
        "rules": rules[:30],
        "boxes": flat_boxes,
        "report_path": str(path),
    }


def parse_calibre_rve(path: Path, *, max_boxes: int = 40) -> dict:
    """Parse a Calibre RVE ASCII results database into compact grouped rules and µm boxes."""
    lines = path.read_text(errors="replace").splitlines()
    if not lines:
        return {
            "engine": "drc",
            "format": "calibre_rve",
            "clean": True,
            "total_violations": 0,
            "rules": [],
            "boxes": [],
            "report_path": str(path),
        }
    header_parts = lines[0].split()
    precision = 1000.0
    if len(header_parts) >= 2:
        try:
            precision = float(header_parts[1]) or 1000.0
        except ValueError:
            precision = 1000.0

    grouped: dict[str, list[list[float]]] = defaultdict(list)
    counts: dict[str, int] = {}
    i = 1
    n = len(lines)
    current_rule = None
    while i < n:
        line = lines[i].strip()
        if not line:
            i += 1
            continue
        if _CALIBRE_RULE_RE.match(line) and i + 1 < n and _CALIBRE_COUNTS_RE.match(lines[i + 1]):
            current_rule = line
            m = _CALIBRE_COUNTS_RE.match(lines[i + 1])
            rule_count = int(m.group(1))
            desc_lines = int(m.group(3))
            counts[current_rule] = rule_count
            i += 2 + desc_lines
            continue
        if current_rule and (line.startswith("p ") or line.startswith("e ")):
            parts = line.split()
            kind = parts[0]
            try:
                expected = int(parts[2]) if len(parts) >= 3 else 0
            except ValueError:
                expected = 0
            i += 1
            pts = []
            while i < n and len(pts) < (expected * (2 if kind == "e" else 1)):
                coords = lines[i].split()
                if len(coords) >= 2:
                    try:
                        if kind == "e" and len(coords) >= 4:
                            pts.append((float(coords[0]) / precision, float(coords[1]) / precision))
                            pts.append((float(coords[2]) / precision, float(coords[3]) / precision))
                        else:
                            pts.append((float(coords[0]) / precision, float(coords[1]) / precision))
                    except ValueError:
                        break
                    i += 1
                else:
                    break
            box = _box_from_points(pts)
            if box and len(grouped[current_rule]) < 8:
                grouped[current_rule].append(box)
            continue
        i += 1

    total = sum(counts.values())
    rules = []
    flat_boxes = []
    for name, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if cnt == 0:
            continue
        sample_boxes = grouped.get(name, [])[:8]
        rules.append({"rule": name, "count": cnt, "boxes": sample_boxes})
        for b in sample_boxes:
            if len(flat_boxes) < max_boxes:
                flat_boxes.append(b)
    return {
        "engine": "drc",
        "format": "calibre_rve",
        "clean": total == 0,
        "total_violations": total,
        "rules": rules[:30],
        "boxes": flat_boxes,
        "report_path": str(path),
    }


def parse_drc_report(path: Path, *, max_boxes: int = 40) -> dict:
    """Auto-detect and parse KLayout .lyrdb, Calibre RVE ASCII, or JSON DRC reports."""
    if not path.is_file():
        raise ValueError(f"DRC report not found: {path}")
    suffix = path.suffix.lower()
    head = path.read_text(errors="replace")[:512].lstrip()
    if suffix == ".lyrdb" or head.startswith("<?xml") or "<report-database" in head:
        return parse_lyrdb(path, max_boxes=max_boxes)
    if suffix == ".json" or head.startswith(("{", "[")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw.get("violations", raw.get("rules", [])) if isinstance(raw, dict) else raw
        grouped: dict[str, list[list[float]]] = defaultdict(list)
        counts: dict[str, int] = defaultdict(int)
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            rule = str(item.get("rule") or item.get("category") or "DRC")
            if isinstance(item.get("boxes"), list):
                cnt = int(item.get("count", len(item["boxes"])))
                counts[rule] += cnt
                for b in item["boxes"]:
                    if isinstance(b, list) and len(b) == 4 and len(grouped[rule]) < 8:
                        grouped[rule].append([float(v) for v in b])
            elif isinstance(item.get("bbox"), list) and len(item["bbox"]) == 4:
                counts[rule] += 1
                if len(grouped[rule]) < 8:
                    grouped[rule].append([float(v) for v in item["bbox"]])
        total = sum(counts.values())
        rules = [
            {"rule": r, "count": c, "boxes": grouped.get(r, [])}
            for r, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        boxes = [b for r in rules for b in r["boxes"]][:max_boxes]
        return {
            "engine": "drc",
            "format": "json",
            "clean": total == 0,
            "total_violations": total,
            "rules": rules[:30],
            "boxes": boxes,
            "report_path": str(path),
        }
    return parse_calibre_rve(path, max_boxes=max_boxes)


def parse_lvs_report(path: Path) -> dict:
    """Extract compact MATCH/MISMATCH status and top diagnostics from an LVS report or log."""
    text = path.read_text(errors="replace")
    upper = text.upper()
    has_correct = bool(
        re.search(r"\b(?:CORRECT|LVS\s+CLEAN|NETLISTS\s+MATCH|CONGRATULATIONS.*MATCH)\b", upper)
    )
    has_incorrect = bool(
        re.search(r"\b(?:INCORRECT|MISMATCH|NOT\s+MATCH|FAILED\s+LVS|DISCREPANC)", upper)
    )
    clean = has_correct and not has_incorrect
    status = "MATCH" if clean else ("MISMATCH" if has_incorrect else "UNKNOWN")

    summary_lines = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.search(
            r"(?:correct|incorrect|mismatch|discrepanc|unmatched|missing|extra|property|parameter|netlist|pin|device|error)",
            s,
            re.I,
        ):
            summary_lines.append(s[:220])
            if len(summary_lines) >= 24:
                break

    return {
        "engine": "lvs",
        "clean": clean,
        "status": status,
        "summary_lines": summary_lines,
        "report_path": str(path),
    }


def parse_pex_output(directory: Path, log_path: Path) -> dict:
    """Locate generated parasitic netlist files and estimate parasitic R/C element counts."""
    patterns = ("*.pex.netlist*", "*.dspf", "*.spf", "*.pex.spi", "*.pex.scs", "*.extracted.scs")
    candidates = []
    for pat in patterns:
        candidates.extend(sorted(directory.rglob(pat)))
    netlist = candidates[0] if candidates else None
    r_count = c_count = 0
    if netlist and netlist.is_file() and netlist.stat().st_size <= 32 * 1024 * 1024:
        with netlist.open(errors="replace") as fh:
            for line in fh:
                s = line.lstrip()
                if not s or s.startswith(("*", "//", ";")):
                    continue
                first = s[0].upper()
                if first == "R":
                    r_count += 1
                elif first == "C":
                    c_count += 1
    return {
        "engine": "pex",
        "netlist_path": str(netlist) if netlist else None,
        "format": netlist.suffix.lstrip(".") if netlist else None,
        "parasitic_r_count": r_count,
        "parasitic_c_count": c_count,
        "log_path": str(log_path),
    }


def _find_first(directory: Path, patterns: tuple[str, ...]) -> Path | None:
    for pat in patterns:
        found = sorted(directory.rglob(pat))
        if found:
            return found[0]
    return None


def summarize(engine: str, directory: Path, log_path: Path) -> dict | None:
    """Produce a compact structured summary for a completed DRC, LVS, or PEX job."""
    try:
        if engine == "drc":
            report = _find_first(
                directory, ("*.lyrdb", "*.drc.results", "*.drc.ascii", "*.results", "*drc*.json")
            )
            if report:
                return parse_drc_report(report)
            text = log_path.read_text(errors="replace") if log_path.is_file() else ""
            m = re.search(r"TOTAL\s+DRC\s+Results\s+Generated:\s*(\d+)", text, re.I)
            total = int(m.group(1)) if m else None
            return {
                "engine": "drc",
                "format": "log",
                "clean": (total == 0) if total is not None else None,
                "total_violations": total,
                "rules": [],
                "boxes": [],
                "report_path": str(log_path),
            }
        if engine == "lvs":
            report = _find_first(directory, ("*.lvs.report", "*lvs*.rep*", "*.lvsdb", "*lvs*.txt"))
            return parse_lvs_report(report or log_path)
        if engine == "pex":
            return parse_pex_output(directory, log_path)
    except Exception as exc:
        return {"engine": engine, "parse_error": str(exc), "report_path": str(log_path)}
    return None


def build_command(engine: str, source: Path, directory: Path, args: tuple[str, ...]) -> list[str]:
    """Build a site-neutral verification command from env template, executable script, or KLayout."""
    env_key = {"drc": "VH_DRC_CMD", "lvs": "VH_LVS_CMD", "pex": "VH_PEX_CMD"}[engine]
    template = os.getenv(env_key)
    if template:
        if any(tok in template for tok in ("{input}", "{run_dir}", "{work_dir}")):
            formatted = template.format(
                input=str(source), run_dir=str(directory), work_dir=str(source.parent)
            )
            return [*shlex.split(formatted), *args]
        return [*shlex.split(template), str(source), *args]

    if source.suffix.lower() in {".sh", ".bash"} or os.access(source, os.X_OK):
        return ["bash", str(source), *args] if source.suffix.lower() in {".sh", ".bash"} else [str(source), *args]

    klayout = shutil.which("klayout")
    if engine == "drc" and source.suffix.lower() == ".drc" and klayout:
        return [klayout, "-b", "-r", str(source), "-rd", f"report={directory / 'drc.lyrdb'}", *args]
    if engine == "lvs" and source.suffix.lower() == ".lvs" and klayout:
        return [klayout, "-b", "-r", str(source), "-rd", f"report={directory / 'lvs.lvsdb'}", *args]

    raise ValueError(
        f"No {engine.upper()} runner configured for {source.name}. "
        f"Set {env_key} (supports {{input}}/{{run_dir}}), pass an executable/.sh site runner script, "
        f"or install klayout for .{engine} scripts."
    )
