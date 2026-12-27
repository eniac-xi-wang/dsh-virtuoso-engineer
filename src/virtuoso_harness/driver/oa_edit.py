"""Pass data to native OA operations. SKILL owns CDF, saving and undo."""

from ..core.protocol import HarnessError
from .bridge_adapter import call


def edit(bridge, scratch, path, groups, *, patch):
    rows = call(bridge, "vhBatch", scratch, path, scratch, groups)
    changes = []
    for cell, view, values in rows:
        for inst, param, before, expected, after, prop, callback in values:
            if after != expected:
                raise HarnessError("E_CDF_VERIFY", f"Readback mismatch for {cell}/{inst}/{param}")
            changes.append(
                {
                    "cell": cell,
                    "view": view,
                    "inst": inst,
                    "param": param,
                    "before": before,
                    "after": after,
                    "property": prop,
                    "callback": bool(callback),
                    "verified": True,
                }
            )
    if patch:
        return {"changes": changes, "verified": True}
    return {
        "before": {c["param"]: c["before"] for c in changes},
        "after": {c["param"]: c["after"] for c in changes},
        "properties": {c["param"]: c["property"] for c in changes},
        "callbacks": [c["param"] for c in changes if c["callback"]],
        "verified": True,
    }


def diff(bridge, source, scratch, pairs):
    changes = []
    for cell, view in pairs:

        def facts(lib):
            rows = call(bridge, "vhReadParams", lib, cell, view)
            return {(inst, kind, param): value for inst, kind, param, value in rows or []}

        before, after = facts(source), facts(scratch)
        for key in sorted(before.keys() | after.keys()):
            if key in before and key in after and before[key] == after[key]:
                continue
            inst, kind, param = key
            changes.append(
                {
                    "cell": cell,
                    "view": view,
                    "inst": inst,
                    "kind": kind,
                    "param": param,
                    "before": before.get(key),
                    "after": after.get(key),
                }
            )
    return {"changes": changes}
