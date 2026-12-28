"""SKILL block evaluation, installation-local Cadence docs, and built-in ops fallback."""

import inspect
import re
from functools import lru_cache
from pathlib import Path

from virtuoso_bridge.virtuoso.docs_search import resolve_doc_roots, search_docs
from virtuoso_bridge.virtuoso.ops import q
from virtuoso_bridge.virtuoso.skill_finder import SKILLFinder

from ..core.protocol import HarnessError

_SKILL_PROC_RE = re.compile(r"^\s*procedure\(\s*([A-Za-z_][\w]*)\s*\(([^)]*)\)", re.M)


def evaluate(bridge, expr: str, timeout: float = 30) -> dict:
    status, value = bridge.execute(f"vhSafeEval({q(expr)})", timeout)
    if status != "ok":
        raise HarnessError("E_SANDBOX" if status == "blocked" else "E_SKILL", str(value))
    return {"value": value}


@lru_cache(maxsize=4)
def _finder(directory: Path) -> SKILLFinder:
    finder = SKILLFinder()
    finder.load(directory)
    return finder


@lru_cache(maxsize=1)
def _builtin_catalog() -> list[dict]:
    """Curated fallback catalog built from installed virtuoso_bridge ops and vh SKILL helpers."""
    entries: list[dict] = []
    from virtuoso_bridge.virtuoso import ops as base_ops
    from virtuoso_bridge.virtuoso.layout import ops as layout_ops
    from virtuoso_bridge.virtuoso.schematic import ops as sch_ops

    for module_label, mod in (
        ("virtuoso_bridge.ops", base_ops),
        ("virtuoso_bridge.schematic.ops", sch_ops),
        ("virtuoso_bridge.layout.ops", layout_ops),
    ):
        for fn_name, fn in inspect.getmembers(mod, inspect.isfunction):
            if fn_name.startswith("_"):
                continue
            doc = (inspect.getdoc(fn) or "").splitlines()[0] if inspect.getdoc(fn) else ""
            sig = str(inspect.signature(fn))
            entries.append(
                {
                    "name": fn_name,
                    "source": module_label,
                    "signature": f"{fn_name}{sig}",
                    "summary": doc[:200],
                }
            )

    helpers_il = Path(__file__).parent / "skill" / "inspect_helpers.il"
    if helpers_il.is_file():
        for match in _SKILL_PROC_RE.finditer(helpers_il.read_text(encoding="utf-8", errors="replace")):
            entries.append(
                {
                    "name": match.group(1),
                    "source": "virtuoso_harness.skill",
                    "signature": f"{match.group(1)}({match.group(2).strip()})",
                    "summary": "Virtuoso Harness SKILL helper procedure",
                }
            )
    return entries


def _search_builtin(keyword: str, limit: int = 10) -> list[dict]:
    needle = keyword.strip().lower()
    if not needle:
        return []
    scored = []
    for item in _builtin_catalog():
        name_l = item["name"].lower()
        hay = f"{name_l} {item['signature'].lower()} {item['summary'].lower()}"
        if needle in hay:
            rank = 0 if name_l == needle else (1 if needle in name_l else 2)
            scored.append((rank, item["name"], item))
    scored.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in scored[:limit]]


def _discover_bridge_roots(bridge) -> list[Path]:
    if not bridge:
        return []
    try:
        res = bridge.execute(
            'list(getShellEnvVar("CADENCE_DOC_ROOT") getShellEnvVar("CDSHOME") '
            'car(errset(cdsGetInstallPath() nil)))',
            timeout=5,
        )
        if not isinstance(res, list):
            return []
        roots = []
        for raw in res:
            if not isinstance(raw, str) or not raw:
                continue
            p = Path(raw)
            for cand in (p, p / "doc"):
                if cand.is_dir() and cand not in roots:
                    roots.append(cand)
        return roots
    except Exception:
        return []


def search(keyword: str, *, bridge=None) -> dict:
    roots = list(resolve_doc_roots())
    if not roots and (directory := SKILLFinder().discover()):
        roots = [directory.parent.parent]
    if not roots and bridge is not None:
        roots = _discover_bridge_roots(bridge)
    for root in roots:
        finder_dir = root / "finder/SKILL"
        if finder_dir.is_dir():
            finder = _finder(finder_dir)
            entries = finder.search(keyword, mode="exact") or finder.search(keyword, limit=8)
            if entries:
                return {"source": "cadence_finder", "matches": [entry.to_dict() for entry in entries]}
    if roots:
        doc_matches = search_docs(keyword, roots, limit=8)
        if doc_matches:
            return {"source": "cadence_docs", "matches": doc_matches}

    fallback = _search_builtin(keyword, limit=10)
    if fallback:
        return {
            "source": "builtin_catalog",
            "note": "CADENCE_DOC_ROOT/CDSHOME unavailable; returning matching virtuoso_bridge/vh helpers.",
            "matches": fallback,
        }
    return {
        "source": "none",
        "note": "No matches found. Set CADENCE_DOC_ROOT or CDSHOME for full Cadence SKILL docs.",
        "matches": [],
    }
