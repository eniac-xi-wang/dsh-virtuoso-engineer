"""Offline PDK, OA library, device cell, Spectre model/corner, and rule-deck discovery.
Runs directly on the daemon filesystem with zero Virtuoso license checkout.
"""

import fnmatch
import os
import re
from pathlib import Path

_BUILTIN_LIBS = frozenset(
    {
        "analoglib",
        "basic",
        "cdsdeftechlib",
        "us_8ths",
        "sample",
        "ahdllib",
        "rflib",
        "sheet",
        "functional",
        "sbaLib".lower(),
    }
)
_VIEW_MARKERS = {"layout.oa", "sch.oa", "symbol.oa", "pc.db", "master.tag", "maestro.sdb", "verilog.v", "veriloga.va"}
_SECTION_RE = re.compile(r"^\s*section\s+([A-Za-z0-9_.-]+)\b", re.I)


def _expand_cds_path(raw: str, base_dir: Path) -> Path:
    expanded = os.path.expandvars(raw.strip().strip('"').strip("'"))
    p = Path(expanded).expanduser()
    if not p.is_absolute():
        p = (base_dir / p).resolve()
    return p


def parse_cds_lib(cds_lib_path: Path, *, _seen: set[Path] | None = None) -> dict[str, Path]:
    """Recursively parse DEFINE / INCLUDE / SOFTINCLUDE directives in cds.lib."""
    seen = _seen if _seen is not None else set()
    resolved = cds_lib_path.resolve()
    if resolved in seen or not resolved.is_file():
        return {}
    seen.add(resolved)
    libs: dict[str, Path] = {}
    base_dir = resolved.parent
    for raw in resolved.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("--", 1)[0].split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split(None, 2)
        if len(parts) < 2:
            continue
        kw = parts[0].upper()
        if kw in ("INCLUDE", "SOFTINCLUDE"):
            inc = _expand_cds_path(parts[1], base_dir)
            if inc.is_file():
                libs.update(parse_cds_lib(inc, _seen=seen))
        elif kw == "DEFINE" and len(parts) >= 3:
            name = parts[1].strip()
            target = _expand_cds_path(parts[2], base_dir)
            libs[name] = target
        elif kw == "UNDEFINE" and len(parts) >= 2:
            libs.pop(parts[1].strip(), None)
    return libs


_PRIORITY_SECTIONS = (
    "tt",
    "ff",
    "ss",
    "sf",
    "fs",
    "mc",
    "stat",
    "stat_mis",
    "tt_rf",
    "tt_na",
    "tt_lvt",
    "tt_hvt",
    "ff_lvt",
    "ss_lvt",
    "ff_hvt",
    "ss_hvt",
)


def _scan_model_sections(
    path: Path,
    max_lines: int = 500_000,
    max_bytes: int = 64 * 1024 * 1024,
    limit: int | None = 64,
) -> list[str]:
    sections: list[str] = []
    seen: set[str] = set()
    try:
        if path.stat().st_size > max_bytes:
            return sections
        with path.open(encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh):
                if idx >= max_lines:
                    break
                if "section" not in line.lower():
                    continue
                m = _SECTION_RE.match(line)
                if m:
                    sec = m.group(1)
                    if sec not in seen:
                        seen.add(sec)
                        sections.append(sec)
    except OSError:
        pass
    if limit is not None and len(sections) > limit:
        prio = {name: i for i, name in enumerate(_PRIORITY_SECTIONS)}
        sections.sort(key=lambda s: (0, prio[s.lower()]) if s.lower() in prio else (1, s.lower()))
        sections = sections[:limit]
    return sections


def _discover_pdk_assets(lib_path: Path) -> dict:
    """Discover layermap, display.drf, Spectre model files + sections, and DRC/LVS/PEX decks near a PDK lib."""
    roots = [lib_path]
    if lib_path.parent.is_dir() and lib_path.parent != lib_path:
        roots.append(lib_path.parent)

    layermaps: list[str] = []
    display_drf: str | None = None
    models: list[dict] = []
    decks: dict[str, list[str]] = {"drc": [], "lvs": [], "pex": []}

    seen_models: set[tuple[int, int]] = set()
    seen_decks: set[tuple[int, int]] = set()

    def _file_key(p: Path) -> tuple[int, int] | None:
        try:
            st = p.stat()
            return (st.st_dev, st.st_ino)
        except OSError:
            return None

    for root in roots:
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            low = entry.name.lower()
            if entry.is_file():
                if low.endswith(".layermap") and str(entry) not in layermaps:
                    layermaps.append(str(entry))
                elif low == "display.drf" and not display_drf:
                    display_drf = str(entry)

        # Scan models directories
        for mdir_name in ("models", "model", "Models"):
            mdir = root / mdir_name
            if not mdir.is_dir():
                continue
            for sub in (mdir / "spectre", mdir / "Spectre", mdir):
                if not sub.is_dir():
                    continue
                for mf in sorted(sub.iterdir()):
                    if not mf.is_file():
                        continue
                    fkey = _file_key(mf)
                    if not fkey or fkey in seen_models:
                        continue
                    if mf.suffix.lower() in (".scs", ".l", ".lib"):
                        seen_models.add(fkey)
                        secs = _scan_model_sections(mf)
                        if secs or "cor" in mf.name.lower() or "model" in mf.name.lower() or len(models) < 12:
                            models.append({"path": str(mf), "name": mf.name, "sections": secs[:20]})

        # Scan foundry rule deck directories (Calibre / Assura / PVS / Pegasus / QRC)
        for vdir_name in ("Calibre", "calibre", "Assura", "assura", "PVS", "pvs", "Pegasus", "pegasus", "QRC", "qrc"):
            vdir = root / vdir_name
            if not vdir.is_dir():
                continue
            for f in sorted(vdir.rglob("*")):
                if not f.is_file():
                    continue
                fkey = _file_key(f)
                if not fkey or fkey in seen_decks:
                    continue
                rel_low = str(f.relative_to(vdir)).lower()
                fname_low = f.name.lower()
                if fname_low.endswith((".drc", ".rul", ".pvl")) or (
                    "drc" in rel_low and fname_low in ("calibre.drc", "drc.rul", "extract.rul")
                ):
                    seen_decks.add(fkey)
                    decks["drc"].append(str(f))
                elif fname_low.endswith(".lvs") or ("lvs" in rel_low and fname_low in ("calibre.lvs", "compare.rul")):
                    seen_decks.add(fkey)
                    decks["lvs"].append(str(f))
                elif fname_low.endswith((".rcx", ".pex", ".xrc")) or (
                    ("rcx" in rel_low or "pex" in rel_low or "qrc" in rel_low)
                    and fname_low in ("calibre.rcx", "calibre.pex", "qrcTechFile")
                ):
                    seen_decks.add(fkey)
                    decks["pex"].append(str(f))

    # Prioritize master model files containing standard corners (tt/ff/ss/mc) first, then corner wrappers
    def _model_rank(m: dict) -> tuple[int, int, str]:
        secs_low = {s.lower() for s in (m.get("sections") or [])}
        has_core = bool(secs_low & {"tt", "mc", "tt_mc", "typical", "nom"})
        if has_core:
            return (0, -len(secs_low), m["name"])
        if m["name"].lower().startswith("cor"):
            return (1, 0, m["name"])
        return (2 if secs_low else 3, -len(secs_low), m["name"])

    models.sort(key=_model_rank)
    for key in decks:
        decks[key].sort(key=lambda p: (len(Path(p).parts), p))
        decks[key] = decks[key][:10]
    return {
        "layermaps": layermaps[:4],
        "display_drf": display_drf,
        "models": models[:40],
        "decks": decks,
    }


def _scan_lib_cells(lib_path: Path, query: str | None = None, limit: int = 50) -> tuple[int, list[dict]]:
    if not lib_path.is_dir():
        return 0, []
    q_norm = (query or "").strip().lower()
    is_glob = bool(q_norm and any(ch in q_norm for ch in "*?[]"))

    total_cells = 0
    matched: list[dict] = []
    for entry in sorted(lib_path.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        views = []
        try:
            for sub in sorted(entry.iterdir()):
                if not sub.is_dir() or sub.name.startswith("."):
                    continue
                # Quick check that this looks like an OA view directory
                if any((sub / m).exists() for m in _VIEW_MARKERS) or sub.name in (
                    "symbol",
                    "schematic",
                    "layout",
                    "spectre",
                    "hspiceD",
                    "auCdl",
                    "auLvs",
                    "maestro",
                    "adexl",
                    "veriloga",
                ):
                    views.append(sub.name)
        except OSError:
            continue
        if not views:
            continue
        total_cells += 1
        name_low = entry.name.lower()
        if q_norm:
            hit = fnmatch.fnmatch(name_low, q_norm) if is_glob else (q_norm in name_low)
            if not hit:
                continue
        if len(matched) < limit:
            matched.append({"cell": entry.name, "views": views})
    return total_cells, matched


def _classify_lib(name: str, path: Path) -> str:
    low = name.lower()
    if low.startswith("vh_scratch_"):
        return "scratch"
    if low in _BUILTIN_LIBS or "/tools/dfII/etc/" in str(path) or "/tools.lnx86/dfII/etc/" in str(path):
        return "cadence_builtin"
    if path.is_dir() and (
        (path / "tech.db").is_file()
        or any(path.glob("*.layermap"))
        or (path.parent / "models").is_dir()
        or (path.parent / "Calibre").is_dir()
    ):
        return "foundry_pdk"
    return "user_lib"


def inspect_pdk(
    work_dir: Path,
    *,
    lib: str | None = None,
    query: str | None = None,
    limit: int = 40,
) -> dict:
    """Discover configured OA libraries, PDK cells, Spectre models/corners, and verification decks offline."""
    cds_lib = work_dir / "cds.lib"
    libs_map = parse_cds_lib(cds_lib) if cds_lib.is_file() else {}
    cap = max(1, min(int(limit or 40), 200))

    libraries = []
    search_hits = []
    pdk_assets = {}

    for lname, lpath in sorted(libs_map.items()):
        if lib and lname != lib:
            continue
        kind = _classify_lib(lname, lpath)
        has_tech = (lpath / "tech.db").is_file() if lpath.is_dir() else False
        total_cells, matched_cells = _scan_lib_cells(lpath, query=query, limit=cap)
        libraries.append(
            {
                "name": lname,
                "kind": kind,
                "path": str(lpath),
                "exists": lpath.is_dir(),
                "has_tech_db": has_tech,
                "cell_count": total_cells,
            }
        )
        if query or lib:
            for item in matched_cells:
                if len(search_hits) < cap:
                    search_hits.append({"lib": lname, "kind": kind, **item})
        if kind == "foundry_pdk" or (lib and lname == lib):
            assets = _discover_pdk_assets(lpath)
            if assets["models"] or assets["layermaps"] or any(assets["decks"].values()):
                pdk_assets[lname] = assets

    return {
        "cds_lib": str(cds_lib) if cds_lib.is_file() else None,
        "library_count": len(libraries),
        "libraries": libraries,
        "pdk_assets": pdk_assets,
        "query": query,
        "matches": search_hits,
    }
