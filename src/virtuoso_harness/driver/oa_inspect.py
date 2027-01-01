"""Name raw OA fields without inferring device roles or topology."""

import re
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


def _flat_box(raw) -> list[float] | None:
    if not isinstance(raw, list):
        return None
    if len(raw) == 2 and isinstance(raw[0], list) and isinstance(raw[1], list):
        try:
            x1, y1 = float(raw[0][0]), float(raw[0][1])
            x2, y2 = float(raw[1][0]), float(raw[1][1])
            return [round(min(x1, x2), 4), round(min(y1, y2), 4), round(max(x1, x2), 4), round(max(y1, y2), 4)]
        except (TypeError, ValueError, IndexError):
            return None
    if len(raw) == 4:
        try:
            vals = [float(v) for v in raw]
            return [
                round(min(vals[0], vals[2]), 4),
                round(min(vals[1], vals[3]), 4),
                round(max(vals[0], vals[2]), 4),
                round(max(vals[1], vals[3]), 4),
            ]
        except (TypeError, ValueError):
            return None
    return None


def _union_boxes(boxes: list[list[float]]) -> list[float] | None:
    valid = [b for b in boxes if isinstance(b, list) and len(b) == 4]
    if not valid:
        return None
    return [
        round(min(b[0] for b in valid), 4),
        round(min(b[1] for b in valid), 4),
        round(max(b[2] for b in valid), 4),
        round(max(b[3] for b in valid), 4),
    ]


def _kv_dict(pairs) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in pairs or []:
        if isinstance(row, list) and len(row) >= 2 and row[0]:
            out[str(row[0])] = "" if row[1] is None else str(row[1])
    return out


def _parse_bbox_arg(raw_bbox) -> list[float]:
    if isinstance(raw_bbox, list) and len(raw_bbox) == 4:
        parts = [float(x) for x in raw_bbox]
    elif isinstance(raw_bbox, str) and raw_bbox.strip():
        try:
            parts = [float(x.strip()) for x in raw_bbox.split(",")]
        except ValueError as exc:
            raise HarnessError("E_SKILL", f"Expected bbox x1,y1,x2,y2: {raw_bbox}") from exc
    else:
        raise HarnessError("E_SKILL", f"Expected bbox x1,y1,x2,y2: {raw_bbox}")
    if len(parts) != 4:
        raise HarnessError("E_SKILL", f"Expected 4 bbox coordinates: {raw_bbox}")
    x1, y1, x2, y2 = min(parts[0], parts[2]), min(parts[1], parts[3]), max(parts[0], parts[2]), max(parts[1], parts[3])
    if x1 == x2 or y1 == y2:
        raise HarnessError("E_SKILL", f"Degenerate bbox with zero area: {raw_bbox}")
    return [x1, y1, x2, y2]


def _strip_hier_name(name: str) -> str:
    clean = str(name or "").strip()
    if not clean:
        return ""
    # Strip Spectre/SPICE subckt hierarchy prefix (e.g. XDUT.MNCASR -> MNCASR, /I0/MNINP -> MNINP)
    for sep in (".", "/"):
        if sep in clean:
            parts = [p for p in clean.split(sep) if p]
            if parts:
                clean = parts[-1]
    return clean


def _match_split_name(lay_name: str, sch_names: set[str], sch_lower: dict[str, str]) -> str | None:
    if lay_name in sch_names:
        return lay_name
    low = lay_name.lower()
    if low in sch_lower:
        return sch_lower[low]
    # Split finger / unit suffix patterns: MNINP_A, MNINP_B, MNINP_u0, MNINP_f1, MNINP.1
    m = re.match(r"^(.+?)(?:_[A-Za-z0-9]+|\.[0-9]+)$", lay_name)
    while m:
        base = m.group(1)
        if base in sch_names:
            return base
        if base.lower() in sch_lower:
            return sch_lower[base.lower()]
        m = re.match(r"^(.+?)(?:_[A-Za-z0-9]+|\.[0-9]+)$", base)
    return None


def _inspect_region(bridge, lib: str, cell: str, view: str, raw_bbox) -> dict:
    x1, y1, x2, y2 = _parse_bbox_arg(raw_bbox)
    raw = vh_call(bridge, "vhQueryRegionRich", lib, cell, view, x1, y1, x2, y2)
    raw_insts, raw_nets, raw_layers, raw_labels = raw if isinstance(raw, list) and len(raw) == 4 else ([], [], [], [])
    insts = []
    for row in raw_insts or []:
        if not isinstance(row, list) or len(row) < 8:
            continue
        name, ilib, icell, orient, bbox, sch_inst, terms, params = row[:8]
        insts.append(
            {
                "name": str(name or ""),
                "lib": str(ilib or ""),
                "cell": str(icell or ""),
                "orient": str(orient or ""),
                "bbox": _flat_box(bbox),
                **({"sch_inst": str(sch_inst)} if sch_inst else {}),
                "terminals": _kv_dict(terms),
                "params": _kv_dict(params),
            }
        )
    nets = [str(n) for n in (raw_nets or []) if n]
    seen_nets = set(nets)
    # In layout views without VXL binding, enrich matched instances & nets from sibling schematic via 1:N mapping
    if insts and ("layout" in str(view or "").lower()) and any(not i.get("terminals") for i in insts):
        try:
            cp_raw = vh_call(bridge, "vhCrossProbeMap", lib, cell)
            if isinstance(cp_raw, list) and len(cp_raw) >= 3 and cp_raw[0]:
                sch_map: dict[str, dict] = {}
                for srow in cp_raw[2] or []:
                    if isinstance(srow, list) and len(srow) >= 5 and srow[0]:
                        sch_map[str(srow[0])] = _kv_dict(srow[4])
                sch_names = set(sch_map.keys())
                sch_lower = {k.lower(): k for k in sch_names}
                for inst in insts:
                    if inst.get("terminals"):
                        continue
                    s_name = inst.get("sch_inst") or _match_split_name(inst["name"], sch_names, sch_lower)
                    if s_name and s_name in sch_map:
                        inst["sch_inst"] = s_name
                        inst["terminals"] = sch_map[s_name]
                        for net_name in sch_map[s_name].values():
                            if net_name and net_name not in seen_nets:
                                seen_nets.add(net_name)
                                nets.append(net_name)
        except HarnessError:
            pass

    return {
        "lib": lib,
        "cell": cell,
        "view": view,
        "bbox": [round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)],
        "instances": insts,
        "nets": nets,
        "layers": [str(l) for l in (raw_layers or []) if l],
        "labels": [str(l) for l in (raw_labels or []) if l],
    }


def _inspect_crossprobe(bridge, lib: str, cell: str, *, inst: str | None = None, net: str | None = None) -> dict:
    raw = vh_call(bridge, "vhCrossProbeMap", lib, cell)
    if not isinstance(raw, list) or len(raw) < 6:
        raise HarnessError("E_SKILL", f"Invalid cross-probe payload for {lib}/{cell}")
    has_sch, has_lay, raw_sch_insts, raw_lay_insts, raw_sch_nets, raw_lay_net_shapes = raw[:6]

    sch_insts: dict[str, dict] = {}
    for row in raw_sch_insts or []:
        if not isinstance(row, list) or len(row) < 6:
            continue
        nm, ilib, icell, bbox, terms, params = row[:6]
        if not nm:
            continue
        sch_insts[str(nm)] = {
            "name": str(nm),
            "lib": str(ilib or ""),
            "cell": str(icell or ""),
            "bbox": _flat_box(bbox),
            "terminals": _kv_dict(terms),
            "params": _kv_dict(params),
        }

    sch_names = set(sch_insts.keys())
    sch_lower = {k.lower(): k for k in sch_names}

    lay_insts: dict[str, dict] = {}
    sch_to_lay: dict[str, list[str]] = {k: [] for k in sch_insts}
    lay_to_sch: dict[str, str] = {}

    for row in raw_lay_insts or []:
        if not isinstance(row, list) or len(row) < 6:
            continue
        nm, ilib, icell, bbox, sch_prop, orient = row[:6]
        if not nm:
            continue
        sname = str(nm)
        lay_insts[sname] = {
            "name": sname,
            "lib": str(ilib or ""),
            "cell": str(icell or ""),
            "bbox": _flat_box(bbox),
            "orient": str(orient or ""),
            **({"sch_inst": str(sch_prop)} if sch_prop else {}),
        }
        matched_sch = None
        if sch_prop and str(sch_prop) in sch_names:
            matched_sch = str(sch_prop)
        elif sch_prop and str(sch_prop).lower() in sch_lower:
            matched_sch = sch_lower[str(sch_prop).lower()]
        else:
            matched_sch = _match_split_name(sname, sch_names, sch_lower)
        if matched_sch:
            lay_to_sch[sname] = matched_sch
            sch_to_lay.setdefault(matched_sch, []).append(sname)

    sch_nets: dict[str, list[list[float]]] = {}
    for row in raw_sch_nets or []:
        if isinstance(row, list) and len(row) >= 2 and row[0]:
            boxes = [b for b in (_flat_box(x) for x in (row[1] or [])) if b]
            sch_nets[str(row[0])] = boxes

    lay_nets: dict[str, list[dict]] = {}
    for row in raw_lay_net_shapes or []:
        if isinstance(row, list) and len(row) >= 3 and row[0]:
            fb = _flat_box(row[1])
            if fb:
                lay_nets.setdefault(str(row[0]), []).append({"bbox": fb, "layer": str(row[2] or "")})

    # Build targeted resolution if inst or net was supplied
    query = None
    if inst:
        raw_q = str(inst).strip()
        leaf = _strip_hier_name(raw_q)
        lay_lower = {k.lower(): k for k in lay_insts}
        resolved_sch = None
        resolved_lays: list[str] = []
        if leaf in sch_insts:
            resolved_sch = leaf
            resolved_lays = list(sch_to_lay.get(leaf, []))
        elif leaf.lower() in sch_lower:
            resolved_sch = sch_lower[leaf.lower()]
            resolved_lays = list(sch_to_lay.get(resolved_sch, []))
        elif leaf in lay_insts:
            resolved_lays = [leaf]
            resolved_sch = lay_to_sch.get(leaf)
            if resolved_sch:
                resolved_lays = list(sch_to_lay.get(resolved_sch, [leaf]))
        elif leaf.lower() in lay_lower:
            exact_lay = lay_lower[leaf.lower()]
            resolved_sch = lay_to_sch.get(exact_lay)
            resolved_lays = list(sch_to_lay.get(resolved_sch, [exact_lay])) if resolved_sch else [exact_lay]
        else:
            # Try prefix match on layout units even if schematic view is missing
            resolved_lays = [
                ln for ln in lay_insts if ln == leaf or ln.startswith(f"{leaf}_") or ln.startswith(f"{leaf}.")
            ]

        sch_entry = sch_insts.get(resolved_sch) if resolved_sch else None
        lay_entries = [lay_insts[ln] for ln in resolved_lays if ln in lay_insts]
        lay_union = _union_boxes([e["bbox"] for e in lay_entries if e.get("bbox")])
        connected_nets = sorted({n for n in (sch_entry.get("terminals", {}).values() if sch_entry else []) if n})
        query = {
            "kind": "inst",
            "input": raw_q,
            "normalized": leaf,
            "schematic_inst": sch_entry,
            "layout_insts": lay_entries,
            "layout_union_bbox": lay_union,
            "connected_nets": connected_nets,
            "matched": bool(sch_entry or lay_entries),
        }
    elif net:
        raw_n = str(net).strip()
        sch_net_lower = {k.lower(): k for k in sch_nets}
        lay_net_lower = {k.lower(): k for k in lay_nets}
        resolved_net = (
            raw_n
            if raw_n in sch_nets or raw_n in lay_nets
            else sch_net_lower.get(raw_n.lower()) or lay_net_lower.get(raw_n.lower()) or raw_n
        )
        connected_sch = [
            nm
            for nm, info in sch_insts.items()
            if any(tn == resolved_net for tn in info.get("terminals", {}).values())
        ]
        connected_lay = sorted({ln for sn in connected_sch for ln in sch_to_lay.get(sn, [])})
        sch_boxes = sch_nets.get(resolved_net, [])
        lay_shapes = lay_nets.get(resolved_net, [])
        query = {
            "kind": "net",
            "input": raw_n,
            "net": resolved_net,
            "schematic_boxes": sch_boxes,
            "schematic_union_bbox": _union_boxes(sch_boxes),
            "layout_shapes": lay_shapes[:120],
            "layout_shape_count": len(lay_shapes),
            "layout_layers": sorted({s["layer"] for s in lay_shapes if s.get("layer")}),
            "layout_union_bbox": _union_boxes([s["bbox"] for s in lay_shapes]),
            "connected_schematic_insts": connected_sch,
            "connected_layout_insts": connected_lay,
            "matched": bool(sch_boxes or lay_shapes or connected_sch),
        }

    result = {
        "lib": lib,
        "cell": cell,
        "has_schematic": bool(has_sch),
        "has_layout": bool(has_lay),
        "schematic_count": len(sch_insts),
        "layout_count": len(lay_insts),
    }
    if query is not None:
        result["query"] = query
    else:
        result["sch_to_lay"] = sch_to_lay
        result["lay_to_sch"] = lay_to_sch
        result["schematic_nets"] = sorted(sch_nets.keys())
        result["layout_nets"] = sorted(lay_nets.keys())
    return result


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
    if method == "inspect.region":
        return _inspect_region(bridge, lib, cell, params.get("view") or "layout", params.get("bbox"))
    if method == "inspect.crossprobe":
        return _inspect_crossprobe(
            bridge,
            lib,
            cell,
            inst=params.get("inst"),
            net=params.get("net"),
        )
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
