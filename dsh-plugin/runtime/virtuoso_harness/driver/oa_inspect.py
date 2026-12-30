"""Name raw OA fields without inferring device roles or topology."""

from fnmatch import fnmatchcase

from pathlib import Path

from virtuoso_bridge.virtuoso.ops import q

from ..core.protocol import HarnessError
from .bridge_adapter import call as vh_call
from .oa_netlist import export_netlist


def _rows(fields, values):
    return [dict(zip(fields.split(), row, strict=True)) for row in values or []]


def _box_overlaps(a, b):
    if not (isinstance(a, list) and len(a) == 2 and isinstance(b, list) and len(b) == 4):
        return True
    try:
        (ax0, ay0), (ax1, ay1) = a
        bx0, by0, bx1, by1 = b
        return not (ax1 < bx0 or ax0 > bx1 or ay1 < by0 or ay0 > by1)
    except (TypeError, ValueError):
        return True


def inspect_oa(bridge, method: str, params: dict, *, work_dir: Path | None = None) -> dict:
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
    if method == "inspect.netlist":
        view = params.get("view") or "schematic"
        base = work_dir or Path.cwd()
        out_raw = params.get("out")
        chk_raw = params.get("check_against")
        out_path = (base / Path(out_raw).expanduser()).resolve() if out_raw else None
        chk_path = (base / Path(chk_raw).expanduser()).resolve() if chk_raw else None
        return export_netlist(
            bridge,
            lib,
            cell,
            view,
            subckt=bool(params.get("subckt", True)),
            netlist_format=str(params.get("format") or "spectre"),
            out_path=out_path,
            check_against=chk_path,
            strict=bool(params.get("strict", False)),
        )
    if method == "inspect.cdf":
        inst = params.get("inst")
        values = call("vhCDF", lib, cell, inst, params.get("all"))
        return {
            "instance": inst,
            "parameters": _rows("name type value default editable display", values),
        }
    if method != "inspect.cell":
        raise HarnessError("E_CONN", f"Unknown method: {method}")

    view = params["view"]
    geo = bool(params.get("geo", False))
    layer_filter = None
    if raw_layers := params.get("layers"):
        layer_filter = {token.strip().lower() for token in str(raw_layers).split(",") if token.strip()}
    bbox_filter = None
    if raw_bbox := params.get("bbox"):
        parts = [float(x) for x in str(raw_bbox).split(",")]
        if len(parts) != 4 or parts[0] >= parts[2] or parts[1] >= parts[3]:
            raise HarnessError("E_SKILL", f"Expected bbox x1,y1,x2,y2: {raw_bbox}")
        bbox_filter = parts
        geo = True

    instances, terminals, nets, bbox = call("vhCell", lib, cell, view, geo)
    instances = _rows("name lib cell view terminals geometry", instances)
    for inst in instances:
        inst["terminals"] = _rows("name net", inst["terminals"])
        geometry = inst.pop("geometry")
        if geo and geometry:
            inst.update(zip(("xy", "orient", "bbox"), geometry, strict=True))
    if bbox_filter is not None:
        instances = [i for i in instances if _box_overlaps(i.get("bbox"), bbox_filter)]

    pins = _rows("name direction net count bboxes", terminals)
    if not geo:
        for pin in pins:
            del pin["bboxes"]
    data = {
        "instances": instances,
        "pins": pins,
        "nets": _rows("name sig_type bits global", nets),
    }
    if geo:
        data["bbox"] = bbox

    # For layout views (or when layer_filter is supplied), attach structured layer/via/mosaic summary.
    if view == "layout" or "layout" in view.lower() or layer_filter is not None:
        try:
            cv_type, layers, vias, mosaics, pr_box, lay_bbox = vh_call(
                bridge, "vhLayoutSummary", lib, cell, view
            )
            layer_rows = sorted(
                _rows("layer purpose count", layers),
                key=lambda item: (-item["count"], item["layer"] or "", item["purpose"] or ""),
            )
            if layer_filter is not None:
                layer_rows = [
                    r
                    for r in layer_rows
                    if (r["layer"] or "").lower() in layer_filter
                    or f"{r['layer']}/{r['purpose']}".lower() in layer_filter
                ]
            data["cellview_type"] = cv_type
            data["layers"] = layer_rows
            data["vias"] = sorted(
                _rows("name count", vias), key=lambda item: (-item["count"], item["name"] or "")
            )
            data["mosaics"] = _rows("name lib cell view rows cols bbox", mosaics)
            if pr_box:
                data["pr_boundary"] = pr_box
            if lay_bbox and "bbox" not in data:
                data["bbox"] = lay_bbox
        except HarnessError:
            pass

        if params.get("terminals"):
            from . import layout_router

            raw_terms = vh_call(bridge, "vhLayoutTerminals", lib, cell, view)
            term_info = layout_router.extract_terminal_taps(raw_terms)
            data["layout_terminals"] = term_info["instances"]
            data["layout_pin_geometry"] = term_info["pins"]

    return data
