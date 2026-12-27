"""Name raw OA fields without inferring device roles or topology."""

from fnmatch import fnmatchcase

from virtuoso_bridge.virtuoso.ops import q

from ..core.protocol import HarnessError


def _rows(fields, values):
    return [dict(zip(fields.split(), row, strict=True)) for row in values or []]


def inspect_oa(bridge, method: str, params: dict) -> dict:
    def call(name, *args):
        literals = [q(arg) if isinstance(arg, str) else ("t" if arg else "nil") for arg in args]
        return bridge.execute(f"{name}({' '.join(literals)})")

    if method == "inspect.libs":
        return {"libs": _rows("name tech_lib", call("vhLibs"))}
    lib = params["lib"]
    if method == "inspect.cells":
        rows = _rows("name views", call("vhCells", lib))
        return {"cells": [c for c in rows if fnmatchcase(c["name"], params.get("filter", "*"))]}
    cell = params["cell"]
    if method == "inspect.cdf":
        inst = params.get("inst")
        values = call("vhCDF", lib, cell, inst, params.get("all"))
        return {
            "instance": inst,
            "parameters": _rows("name type value default editable display", values),
        }
    if method != "inspect.cell":
        raise HarnessError("E_CONN", f"Unknown method: {method}")
    geo = params.get("geo", False)
    instances, terminals, nets, bbox = call("vhCell", lib, cell, params["view"], geo)
    instances = _rows("name lib cell view terminals geometry", instances)
    for inst in instances:
        inst["terminals"] = _rows("name net", inst["terminals"])
        geometry = inst.pop("geometry")
        if geo:
            inst.update(zip(("xy", "orient", "bbox"), geometry, strict=True))
    pins = _rows("name direction net count bboxes", terminals)
    if not geo:
        for pin in pins:
            del pin["bboxes"]
    data = {"instances": instances, "pins": pins, "nets": _rows("name sig_type bits global", nets)}
    if geo:
        data["bbox"] = bbox
    return data
