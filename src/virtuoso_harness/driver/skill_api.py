"""SKILL block evaluation and installation-local Cadence documentation."""

from functools import lru_cache
from pathlib import Path

from virtuoso_bridge.virtuoso.docs_search import resolve_doc_roots, search_docs
from virtuoso_bridge.virtuoso.ops import q
from virtuoso_bridge.virtuoso.skill_finder import SKILLFinder

from ..core.protocol import HarnessError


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


def search(keyword: str) -> dict:
    roots = resolve_doc_roots()
    if not roots and (directory := SKILLFinder().discover()):
        roots = [directory.parent.parent]
    if not roots:
        raise HarnessError(
            "E_SKILL", "Set CADENCE_DOC_ROOT or CDSHOME to search local documentation"
        )
    for root in roots:
        finder = _finder(root / "finder/SKILL")
        entries = finder.search(keyword, mode="exact") or finder.search(keyword, limit=8)
        if entries:
            return {"matches": [entry.to_dict() for entry in entries]}
    return {"matches": search_docs(keyword, roots, limit=8)}
