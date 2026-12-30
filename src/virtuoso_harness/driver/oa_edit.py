"""Pass data to native OA operations. SKILL owns CDF, saving, layout/schematic ops, and undo."""

import math
import re

from virtuoso_bridge.virtuoso.layout import ops as layout_ops
from virtuoso_bridge.virtuoso.ops import q
from virtuoso_bridge.virtuoso.schematic import ops as sch_ops

from ..core.protocol import HarnessError
from .bridge_adapter import call

_EMPTY_VALUES = (None, "", "nil", False)

_SI_SCALES = {
    "a": 1e-18,
    "f": 1e-15,
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "µ": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "meg": 1e6,
    "MEG": 1e6,
    "Meg": 1e6,
    "g": 1e9,
    "G": 1e9,
    "t": 1e12,
    "T": 1e12,
}

_SI_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(meg|MEG|Meg|[afpnuµmkKMGTg])?(?:[A-Za-zΩ]*)?\s*$"
)


def parse_si_float(value) -> float | None:
    """Parse Cadence/SPICE engineering strings like '72.0u', '700n', '1.5K', '2.5meg'."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        v = float(text)
        return v if math.isfinite(v) else None
    except ValueError:
        pass
    m = _SI_RE.match(text)
    if not m:
        return None
    base = float(m.group(1))
    suffix = m.group(2)
    scale = _SI_SCALES.get(suffix, 1.0) if suffix else 1.0
    out = base * scale
    return out if math.isfinite(out) else None


def values_equivalent(a, b, *, rel_tol: float = 1e-5, abs_tol: float = 1e-18) -> bool:
    """Return True if two CDF / Spectre parameter values match literally or numerically."""
    if a == b:
        return True
    if isinstance(a, str) and isinstance(b, str) and a.strip() == b.strip():
        return True
    na = parse_si_float(a)
    nb = parse_si_float(b)
    if na is not None and nb is not None:
        return abs(na - nb) <= max(abs_tol, rel_tol * max(abs(na), abs(nb)))
    return False


def _skill_list(items) -> str:
    parts = []
    for item in items:
        if item is None or item is False:
            parts.append("nil")
        elif item is True:
            parts.append("t")
        elif isinstance(item, str):
            parts.append(q(item))
        elif isinstance(item, (int, float)):
            parts.append(f"{item:g}")
        elif isinstance(item, (list, tuple)):
            parts.append(_skill_list(item))
        else:
            parts.append(q(str(item)))
    return "list(" + " ".join(parts) + ")" if parts else "nil"


def _skill_param_pairs(params: dict | None) -> str:
    if not params:
        return "nil"
    return _skill_list([[str(k), str(v)] for k, v in params.items()])


def _skill_pcell_params(params: dict | None) -> str:
    if not params:
        return "nil"
    entries = []
    for k, v in params.items():
        key = q(str(k))
        if isinstance(v, (list, tuple)) and len(v) == 2:
            ptype, pval = str(v[0]), v[1]
            if ptype == "boolean":
                entries.append(f'list({key} "boolean" {"t" if pval else "nil"})')
            elif ptype in ("int", "integer"):
                entries.append(f'list({key} "int" {int(pval)})')
            elif ptype == "float":
                entries.append(f'list({key} "float" {float(pval):g})')
            else:
                entries.append(f'list({key} {q(ptype)} {q(str(pval))})')
        elif isinstance(v, bool):
            entries.append(f'list({key} "boolean" {"t" if v else "nil"})')
        elif isinstance(v, int):
            entries.append(f'list({key} "int" {v})')
        elif isinstance(v, float):
            entries.append(f'list({key} "float" {v:g})')
        else:
            entries.append(f'list({key} "string" {q(str(v))})')
    return "list(" + " ".join(entries) + ")"


def _split_wire_tjunctions(ops: list[dict], *, tol: float = 1e-4) -> list[dict]:
    """Split orthogonal schematic add_wire segments at interior T-junction vertices so Cadence creates solder dots."""
    anchors: list[tuple[float, float]] = []
    has_wires = False
    for op in ops:
        kind = op.get("op")
        if kind == "add_wire":
            has_wires = True
            for pt in op.get("points") or []:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    anchors.append((float(pt[0]), float(pt[1])))
        elif kind == "add_pin":
            xy = op.get("xy")
            if isinstance(xy, (list, tuple)) and len(xy) >= 2:
                anchors.append((float(xy[0]), float(xy[1])))
    if not has_wires or not anchors:
        return ops

    out: list[dict] = []
    for op in ops:
        if op.get("op") != "add_wire" or op.get("split_tjunctions") is False:
            out.append(op)
            continue
        pts = [(float(p[0]), float(p[1])) for p in (op.get("points") or [])]
        if len(pts) < 2:
            out.append(op)
            continue
        sub_segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
        did_split = False
        for a, b in zip(pts, pts[1:]):
            ax, ay = a
            bx, by = b
            if abs(ax - bx) <= tol and abs(ay - by) > tol:
                lo, hi = (ay, by) if ay < by else (by, ay)
                mids = sorted(
                    {
                        round(py, 6)
                        for px, py in anchors
                        if abs(px - ax) <= tol and (lo + tol) < py < (hi - tol)
                    },
                    reverse=(ay > by),
                )
                if mids:
                    did_split = True
                    chain = [a, *[(ax, my) for my in mids], b]
                    sub_segs.extend(zip(chain, chain[1:]))
                    continue
            elif abs(ay - by) <= tol and abs(ax - bx) > tol:
                lo, hi = (ax, bx) if ax < bx else (bx, ax)
                mids = sorted(
                    {
                        round(px, 6)
                        for px, py in anchors
                        if abs(py - ay) <= tol and (lo + tol) < px < (hi - tol)
                    },
                    reverse=(ax > bx),
                )
                if mids:
                    did_split = True
                    chain = [a, *[(mx, ay) for mx in mids], b]
                    sub_segs.extend(zip(chain, chain[1:]))
                    continue
            sub_segs.append((a, b))
        if not did_split:
            out.append(op)
            continue
        mid_idx = len(sub_segs) // 2
        for idx, (s0, s1) in enumerate(sub_segs):
            sub_op = {"op": "add_wire", "points": [[s0[0], s0[1]], [s1[0], s1[1]]]}
            if idx == mid_idx and op.get("label"):
                sub_op["label"] = op["label"]
                if "height" in op:
                    sub_op["height"] = op["height"]
            out.append(sub_op)
    return out


def edit(bridge, scratch, path, groups, *, patch):
    rows = call(bridge, "vhBatch", scratch, path, scratch, groups)
    changes = []
    for cell, view, values in rows:
        for inst, param, before, expected, after, prop, callback in values:
            if not values_equivalent(after, expected):
                raise HarnessError(
                    "E_CDF_VERIFY",
                    f"Readback mismatch for {cell}/{inst}/{param}: expected {expected!r}, got {after!r}",
                )
            changes.append(
                {
                    "cell": cell,
                    "view": view,
                    "inst": inst,
                    "param": param,
                    "before": before,
                    "requested": expected,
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


def _compile_op(op: dict) -> str:
    """Compile one declarative schematic or layout patch op into a SKILL statement using cv."""
    kind = op.get("op")
    if not isinstance(kind, str) or not kind:
        raise HarnessError("E_SANDBOX", "Each patch op requires a non-empty 'op' field")

    # ---- Schematic ops ----
    if kind == "add_inst":
        xy = op.get("xy", [0.0, 0.0])
        expr = sch_ops.schematic_create_inst_by_master_name(
            op["lib"],
            op["cell"],
            op.get("view", "symbol"),
            op["name"],
            float(xy[0]),
            float(xy[1]),
            op.get("orient", "R0"),
        )
        params = op.get("params") or {}
        if params:
            return f"progn({expr} vhApplyParams(cv {q(op['name'])} {_skill_param_pairs(params)}))"
        return expr

    if kind == "delete_inst":
        return (
            f"let((i) i = dbFindAnyInstByName(cv {q(op['name'])}) "
            f"unless(i vhFail(\"E_SANDBOX\" {q('Instance not found: ' + op['name'])})) "
            f"dbDeleteObject(i))"
        )

    if kind == "delete_insts":
        names = [str(n) for n in op["names"]]
        if not names:
            raise ValueError("delete_insts requires non-empty names list")
        return f"vhDeleteInsts(cv {_skill_list(names)})"

    if kind == "move_inst":
        orient = q(str(op["orient"])) if op.get("orient") else "nil"
        if "dxy" in op:
            dx, dy = float(op["dxy"][0]), float(op["dxy"][1])
            return f"vhMoveInstDelta(cv {q(op['name'])} {dx:g} {dy:g} {orient})"
        xy = op["xy"]
        return f"vhMoveInst(cv {q(op['name'])} list({float(xy[0]):g} {float(xy[1]):g}) {orient})"

    if kind == "rotate_inst":
        return f"vhMoveInst(cv {q(op['name'])} nil {q(str(op['orient']))})"

    if kind == "copy_inst":
        src = str(op.get("src") or op["from"])
        dst = str(op.get("dst") or op["name"])
        xy = op.get("xy")
        xy_expr = f"list({float(xy[0]):g} {float(xy[1]):g})" if xy is not None else "nil"
        orient = q(str(op["orient"])) if op.get("orient") else "nil"
        return f"vhCopyInst(cv {q(src)} {q(dst)} {xy_expr} {orient})"

    if kind == "move_group":
        names = [str(n) for n in op["names"]]
        if not names:
            raise ValueError("move_group requires non-empty names list")
        dxy = op["dxy"]
        return f"vhMoveGroup(cv {_skill_list(names)} {float(dxy[0]):g} {float(dxy[1]):g})"

    if kind == "copy_group":
        names = [str(n) for n in op["names"]]
        if not names:
            raise ValueError("copy_group requires non-empty names list")
        dxy = op["dxy"]
        prefix = str(op.get("prefix", "copy_"))
        return f"vhCopyGroup(cv {_skill_list(names)} {float(dxy[0]):g} {float(dxy[1]):g} {q(prefix)})"

    if kind == "delete_shapes":
        layer = q(str(op["layer"])) if op.get("layer") else "nil"
        purpose = q(str(op["purpose"])) if op.get("purpose") else "nil"
        bbox = op.get("bbox")
        bbox_expr = _skill_list([float(v) for v in bbox]) if bbox is not None else "nil"
        include_vias = "t" if op.get("include_vias", False) else "nil"
        return f"vhDeleteShapes(cv {layer} {purpose} {bbox_expr} {include_vias})"

    if kind == "set_display":
        sp = op.get("show_params", "keep")
        st = op.get("show_term_labels", "keep")
        sp_expr = q("keep") if sp == "keep" else ("t" if sp else "nil")
        st_expr = q("keep") if st == "keep" else ("t" if st else "nil")
        return f"vhSetDisplay(cv~>libName cv~>cellName cv~>viewName {sp_expr} {st_expr})"

    if kind == "add_pin":
        xy = op.get("xy", [0.0, 0.0])
        return sch_ops.schematic_create_pin(
            op["name"],
            float(xy[0]),
            float(xy[1]),
            op.get("orient", "R0"),
            direction=op.get("direction", "inputOutput"),
        )

    if kind == "add_wire":
        pts = [(float(p[0]), float(p[1])) for p in op["points"]]
        wire_expr = sch_ops.schematic_create_wire(pts)
        label = op.get("label")
        if label:
            mid = pts[len(pts) // 2]
            lbl_expr = sch_ops.schematic_create_wire_label(
                mid[0],
                mid[1],
                label,
                "centerCenter",
                "R0",
                height=float(op.get("height", 0.0625)),
            )
            return f"progn({wire_expr} {lbl_expr})"
        return wire_expr

    if kind == "wire_terms":
        src_inst, src_term = op["from"]
        dst_inst, dst_term = op["to"]
        if op.get("label"):
            return sch_ops.schematic_wire_instance_terms_labeled(
                src_inst,
                src_term,
                dst_inst,
                dst_term,
                op["label"],
                route_style=op.get("route_style", "route"),
            )
        return sch_ops.schematic_create_wire_between_instance_terms(
            src_inst,
            src_term,
            dst_inst,
            dst_term,
            route_style=op.get("route_style", "route"),
        )

    if kind == "label_term":
        ext = float(op["stub_length"]) if "stub_length" in op else None
        return sch_ops.schematic_label_instance_term(
            op["inst"],
            op["term"],
            op["net"],
            extension_length=ext,
        )

    # ---- Layout ops (Analog Back-end) ----
    if kind == "place_inst":
        xy = op.get("xy", [0.0, 0.0])
        pcell_params = op.get("pcell_params") or {}
        if pcell_params:
            expr = (
                f"dbCreateParamInstByMasterName(cv {q(op['lib'])} {q(op['cell'])} "
                f"{q(op.get('view', 'layout'))} {q(op['name'])} "
                f"list({float(xy[0]):g} {float(xy[1]):g}) {q(op.get('orient', 'R0'))} "
                f"1 {_skill_pcell_params(pcell_params)})"
            )
        else:
            expr = layout_ops.layout_create_param_inst(
                op["lib"],
                op["cell"],
                op.get("view", "layout"),
                op["name"],
                float(xy[0]),
                float(xy[1]),
                op.get("orient", "R0"),
            )
        params = op.get("params") or {}
        if params:
            return f"progn({expr} vhApplyParams(cv {q(op['name'])} {_skill_param_pairs(params)}))"
        return expr

    if kind == "place_mosaic":
        xy = op.get("xy", [0.0, 0.0])
        return layout_ops.layout_create_simple_mosaic(
            op["lib"],
            op["cell"],
            origin=(float(xy[0]), float(xy[1])),
            orientation=op.get("orient", "R0"),
            rows=int(op["rows"]),
            cols=int(op["cols"]),
            row_pitch=float(op["dy"]),
            col_pitch=float(op["dx"]),
            view=op.get("view", "layout"),
            instance_name=op.get("name"),
        )

    # ---- P1.2 Analog Layout Primitives ----
    if kind == "place_matched_pair":
        names = op.get("names")
        if isinstance(names, (list, tuple)) and len(names) == 2:
            base_a, base_b = str(names[0]), str(names[1])
        else:
            base_a, base_b = str(op["name_a"]), str(op["name_b"])
        xy = op.get("xy", [0.0, 0.0])
        pattern = str(op.get("pattern", "interdigitated"))
        if pattern not in ("interdigitated", "common_centroid"):
            raise ValueError(f"Unsupported matched pair pattern: {pattern}")
        units = int(op.get("units", op.get("fingers", 2)))
        rows = int(op.get("rows", 1))
        spacing = float(op.get("spacing", 0.25))
        dummies = "t" if op.get("dummies", False) else "nil"
        orient = str(op.get("orient", "R0"))
        params_common = op.get("params") or {}
        params_a = {**params_common, **(op.get("params_a") or {})}
        params_b = {**params_common, **(op.get("params_b") or {})}
        return (
            f"vhPlaceMatchedPair(cv {q(op['lib'])} {q(op['cell'])} {q(op.get('view', 'layout'))} "
            f"{q(base_a)} {q(base_b)} list({float(xy[0]):g} {float(xy[1]):g}) "
            f"{q(pattern)} {units} {_skill_param_pairs(params_a)} {_skill_param_pairs(params_b)} "
            f"{spacing:g} {dummies} {q(orient)} {rows})"
        )

    if kind == "bus_multifinger":
        insts = [str(n) for n in op["instances"]]
        if not insts:
            raise ValueError("bus_multifinger requires non-empty instances list")
        nets = op.get("nets") or {}
        net_s = str(nets.get("S") or nets.get("s") or op.get("net_s") or "")
        net_d = str(nets.get("D") or nets.get("d") or op.get("net_d") or "")
        net_g = str(nets.get("G") or nets.get("g") or op.get("net_g") or "")
        bus_layer = str(op.get("bus_layer", "M2"))
        strap_layer = str(op.get("strap_layer", "M1"))
        bus_width = float(op.get("bus_width", op.get("width", 0.2)))
        via_name = str(op.get("via_name", "VIA1"))
        pitch_offset = float(op.get("pitch_offset", 0.45))
        return (
            f"vhBusMultifinger(cv {_skill_list(insts)} {q(net_s)} {q(net_d)} {q(net_g)} "
            f"{q(bus_layer)} {q(strap_layer)} {bus_width:g} {q(via_name)} {pitch_offset:g})"
        )

    if kind == "add_guard_ring":
        bbox = op.get("bbox")
        insts = op.get("instances")
        bbox_expr = _skill_list([float(v) for v in bbox]) if bbox is not None else "nil"
        insts_expr = _skill_list([str(n) for n in insts]) if insts else "nil"
        if op.get("via_name"):
            via_name = str(op["via_name"])
            rows = int(op.get("rows", 3))
            via_pitch = float(op.get("via_pitch", 0.20))
            enclosure = float(op.get("enclosure", 1.2))
            sides = op.get("sides")
            sides_expr = _skill_list([str(s).lower() for s in sides]) if sides else "nil"
            well_layer = str(op.get("well_layer", ""))
            well_enc = float(op.get("well_enclosure", 0.80))
            net_name = str(op.get("net", ""))
            tag_name = str(op.get("tag", via_name))
            return (
                f"vhAddViaGuardRing(cv {bbox_expr} {insts_expr} {q(via_name)} {rows} {via_pitch:g} "
                f"{enclosure:g} {sides_expr} {q(well_layer)} {well_enc:g} {q(net_name)} {q(tag_name)})"
            )
        ring_type = str(op.get("ring_type", "p")).lower()
        default_imp = "PP" if ring_type.startswith("p") else "NP"
        od_layer = str(op.get("od_layer", "OD"))
        imp_layer = str(op.get("imp_layer", default_imp))
        m1_layer = str(op.get("m1_layer", "M1"))
        cont_layer = str(op.get("cont_layer", "CO"))
        width = float(op.get("width", 0.4))
        enclosure = float(op.get("enclosure", 0.6))
        c_size = float(op.get("contact_size", 0.12))
        c_space = float(op.get("contact_space", 0.32))
        net_name = str(op.get("net", ""))
        return (
            f"vhAddGuardRing(cv {bbox_expr} {insts_expr} {q(od_layer)} {q(imp_layer)} "
            f"{q(m1_layer)} {q(cont_layer)} {width:g} {enclosure:g} {c_size:g} {c_space:g} {q(net_name)})"
        )

    if kind == "abut_row":
        insts = [str(n) for n in op["instances"]]
        if not insts:
            raise ValueError("abut_row requires non-empty instances list")
        gap = float(op.get("gap", 0.0))
        align = str(op.get("align", "bottom")).lower()
        sym_axis = f"{float(op['symmetric_axis']):g}" if op.get("symmetric_axis") is not None else "nil"
        share_diff = "t" if op.get("share_diffusion", False) else "nil"
        return f"vhAbutRow(cv {_skill_list(insts)} {gap:g} {q(align)} {sym_axis} {share_diff})"

    if kind == "place_block":
        align_to = op.get("align_to") or {}
        if align_to and align_to.get("inst"):
            return (
                f"vhPlaceBlockAligned(cv {q(op['lib'])} {q(op['cell'])} {q(op.get('view', 'layout'))} "
                f"{q(op['name'])} {q(str(align_to['inst']))} {q(str(align_to.get('side', 'right')).lower())} "
                f"{float(align_to.get('gap', 2.0)):g} {q(op.get('orient', 'R0'))})"
            )
        xy = op.get("xy", [0.0, 0.0])
        return layout_ops.layout_create_param_inst(
            op["lib"],
            op["cell"],
            op.get("view", "layout"),
            op["name"],
            float(xy[0]),
            float(xy[1]),
            op.get("orient", "R0"),
        )

    if kind == "ripup_nets":
        nets = [str(n) for n in (op.get("nets") or [])]
        if not nets:
            raise ValueError("ripup_nets requires non-empty nets list")
        return f"vhRipupNets(cv {_skill_list(nets)})"

    if kind == "eco_update_inst":
        updates = op.get("pcell_params") or op.get("params") or {}
        if not updates:
            raise ValueError("eco_update_inst requires non-empty pcell_params/params dict")
        return f"vhEcoUpdateInst(cv {q(op['name'])} {_skill_param_pairs(updates)})"

    if kind == "add_well_tap":
        xy = op["xy"]
        count = int(op.get("count", 1))
        dx = float(op.get("dx", 0.0))
        dy = float(op.get("dy", 0.0))
        lib = str(op.get("lib", ""))
        cell = str(op.get("cell", ""))
        view = str(op.get("view", "layout"))
        orient = str(op.get("orient", "R0"))
        params = op.get("params") or {}
        tap_type = str(op.get("tap_type", "p")).lower()
        od_layer = str(op.get("od_layer", "OD"))
        imp_layer = str(op.get("imp_layer", "PP" if tap_type.startswith("p") else "NP"))
        m1_layer = str(op.get("m1_layer", "M1"))
        cont_layer = str(op.get("cont_layer", "CO"))
        well_layer = str(op.get("well_layer", "" if tap_type.startswith("p") else "NW"))
        tap_size = float(op.get("size", 0.48))
        net_name = str(op.get("net", ""))
        return (
            f"vhAddWellTap(cv {q(lib)} {q(cell)} {q(view)} list({float(xy[0]):g} {float(xy[1]):g}) "
            f"{count} {dx:g} {dy:g} {q(orient)} {_skill_param_pairs(params)} "
            f"{q(od_layer)} {q(imp_layer)} {q(m1_layer)} {q(cont_layer)} {q(well_layer)} "
            f"{tap_size:g} {q(net_name)})"
        )

    if kind == "route_bus":
        raw_segs = op.get("segments")
        if raw_segs:
            segs = [
                [
                    str(s["layer"]),
                    [float(s["from"][0]), float(s["from"][1])],
                    [float(s["to"][0]), float(s["to"][1])],
                    float(s.get("width", op.get("width", 0.2))),
                ]
                for s in raw_segs
            ]
        else:
            pts = op["points"]
            if len(pts) < 2:
                raise ValueError("route_bus requires at least 2 points or explicit segments")
            layers = op.get("layers")
            default_layer = str(op.get("layer", "M1"))
            default_w = float(op.get("width", 0.2))
            segs = []
            for idx in range(len(pts) - 1):
                lyr = str(layers[idx]) if isinstance(layers, list) and idx < len(layers) else default_layer
                segs.append(
                    [
                        lyr,
                        [float(pts[idx][0]), float(pts[idx][1])],
                        [float(pts[idx + 1][0]), float(pts[idx + 1][1])],
                        default_w,
                    ]
                )
        via_map_raw = op.get("via_map") or {}
        via_pairs = []
        if isinstance(via_map_raw, dict):
            for k, v in via_map_raw.items():
                a, sep, b = str(k).partition("-")
                if not sep:
                    a, sep, b = str(k).partition("/")
                if sep:
                    via_pairs.append([a.strip(), b.strip(), str(v)])
        elif isinstance(via_map_raw, list):
            for item in via_map_raw:
                via_pairs.append([str(item[0]), str(item[1]), str(item[2])])
        net_name = str(op.get("net", ""))
        return f"vhRouteBus(cv {_skill_list(segs)} {_skill_list(via_pairs)} {q(net_name)})"

    if kind == "rect":
        x1, y1, x2, y2 = (float(v) for v in op["bbox"])
        return layout_ops.layout_create_rect(
            op["layer"], op.get("purpose", "drawing"), x1, y1, x2, y2
        )

    if kind == "path":
        pts = [(float(p[0]), float(p[1])) for p in op["points"]]
        return layout_ops.layout_create_path(
            op["layer"], op.get("purpose", "drawing"), pts, float(op["width"])
        )

    if kind == "polygon":
        pts = [(float(p[0]), float(p[1])) for p in op["points"]]
        return layout_ops.layout_create_polygon(op["layer"], op.get("purpose", "drawing"), pts)

    if kind == "via":
        xy = op["xy"]
        via_params_expr = "nil"
        if "rows" in op or "cols" in op:
            parts = []
            if "rows" in op:
                parts.append(f'list("cutRows" {int(op["rows"])})')
            if "cols" in op:
                parts.append(f'list("cutColumns" {int(op["cols"])})')
            via_params_expr = "list(" + " ".join(parts) + ")"
        return layout_ops.layout_create_via_by_name(
            op["via_name"],
            float(xy[0]),
            float(xy[1]),
            op.get("orient", "R0"),
            via_params_expr=via_params_expr,
        )

    if kind == "label":
        xy = op["xy"]
        return layout_ops.layout_create_label(
            op["layer"],
            op.get("purpose", "label"),
            float(xy[0]),
            float(xy[1]),
            op["text"],
            "centerCenter",
            op.get("orient", "R0"),
            "stick",
            float(op.get("height", 0.2)),
        )

    if kind == "pin":
        x1, y1, x2, y2 = (float(v) for v in op["bbox"])
        layer = op["layer"]
        purpose = op.get("purpose", "pin")
        pin_name = op["name"]
        direction = op.get("direction", "inputOutput")
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        h = float(op.get("label_height", max(0.05, min(abs(x2 - x1), abs(y2 - y1)) * 0.5)))
        return (
            f"let((net term fig) "
            f"net = dbMakeNet(cv {q(pin_name)}) "
            f"term = dbCreateTerm(net {q(pin_name)} {q(direction)}) "
            f"fig = dbCreateRect(cv list({q(layer)} {q(purpose)}) list(list({x1:g} {y1:g}) list({x2:g} {y2:g}))) "
            f"dbCreatePin(net fig {q(pin_name)}) "
            f"dbCreateLabel(cv list({q(layer)} {q(op.get('label_purpose', 'label'))}) "
            f"list({cx:g} {cy:g}) {q(pin_name)} \"centerCenter\" \"R0\" \"stick\" {h:g}))"
        )

    if kind == "clear_routing":
        layers = op.get("layers")
        if layers:
            stmts = [
                layout_ops.layout_delete_shapes_on_layer(str(item[0]), str(item[1]), cv_expr="cv")
                for item in layers
            ]
            return "progn(" + " ".join(stmts) + " t)"
        return layout_ops.layout_clear_routing(cv_expr="cv")

    raise HarnessError("E_SANDBOX", f"Unsupported structural patch op: {kind}")


def apply_ops(bridge, scratch: str, cell: str, view: str, ops: list[dict]) -> dict:
    if not ops:
        raise HarnessError("E_SANDBOX", "Empty structural ops list")
    regular_batch: list[dict] = []
    total_applied = 0
    last_counter = None
    routing_summary = None
    layout_routing_summary = None
    eco_summary = None

    def _flush_regular():
        nonlocal total_applied, last_counter
        if not regular_batch:
            return
        expanded = _split_wire_tjunctions(regular_batch)
        try:
            stmts = [_compile_op(item) for item in expanded]
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            raise HarnessError("E_SANDBOX", f"Invalid structural patch op: {exc}") from exc
        script = "progn(" + " ".join(stmts) + " t)"
        res = call(bridge, "vhApplyOps", scratch, cell, view, script)
        total_applied += len(regular_batch)
        if isinstance(res, list) and len(res) > 3:
            last_counter = res[3]
        regular_batch.clear()

    def _run_layout_route(item: dict) -> dict:
        nonlocal last_counter
        from . import layout_router
        from ..oob import verify_pipeline

        replace_nets = [str(n) for n in (item.get("replace_nets") or [])]
        if item.get("replace_existing") and not replace_nets and isinstance(item.get("nets"), dict):
            replace_nets = [str(n) for n in item["nets"].keys()]
        if replace_nets:
            call(
                bridge,
                "vhApplyOps",
                scratch,
                cell,
                view,
                f"vhRipupNets(cv {_skill_list(replace_nets)})",
            )

        raw_terms = call(bridge, "vhLayoutTerminals", scratch, cell, view)
        raw_obs = call(bridge, "vhLayoutObstacles", scratch, cell, view, replace_nets)
        tc = {}
        try:
            tc = verify_pipeline.parse_tech_constraints(call(bridge, "vhTechConstraints", scratch))
        except HarnessError:
            tc = {}

        plan = layout_router.plan_layout_routes(
            raw_terms,
            raw_obs,
            nets=item.get("nets"),
            symmetric_pairs=item.get("symmetric_pairs"),
            local_straps=item.get("local_straps"),
            power_nets=item.get("power_nets"),
            auto_connect_blocks=bool(item.get("auto_connect_blocks", False)),
            tech_constraints=tc,
            redundant_vias=bool(item.get("redundant_vias", True)),
            m1_layer=str(item.get("m1_layer", "M1")),
            m2_layer=str(item.get("m2_layer", "M2")),
            m3_layer=str(item.get("m3_layer", "M3")),
            via1_name=str(item.get("via1_name", "M2_M1")),
            via2_name=str(item.get("via2_name", "M3_M2")),
            m2_width=item.get("m2_width"),
            m3_width=item.get("m3_width"),
            min_spacing=item.get("min_spacing"),
            route_pins=item.get("pins"),
        )
        rects_created = 0
        vias_created = 0
        if plan["route_ops"]:
            apply_res = call(bridge, "vhApplyLayoutRoutes", scratch, cell, view, plan["route_ops"])
            if isinstance(apply_res, list) and len(apply_res) >= 6:
                last_counter = apply_res[3]
                rects_created = int(apply_res[4] or 0)
                vias_created = int(apply_res[5] or 0)
        return {
            "routed_nets": plan["routed_nets"],
            "failed_nets": plan["failed_nets"],
            "symmetry": plan["symmetry"],
            "spacing_warnings": plan["spacing_warnings"],
            "rules_used": plan["rules_used"],
            "rects_created": rects_created,
            "vias_created": vias_created,
        }

    for item in ops:
        kind = str(item.get("op") or "").strip().lower()
        if kind == "auto_route":
            _flush_regular()
            from . import schematic_router

            geo_raw = call(bridge, "vhSchematicGeo", scratch, cell, view)
            plan = schematic_router.plan_schematic_routes(
                geo_raw,
                nets_filter=item.get("nets"),
                skip_nets=item.get("skip_nets"),
                grid=float(item.get("grid", 0.125)),
            )
            route_specs = [
                [r["net"], r["segments"], r["label_xy"]] for r in (plan.get("routes") or [])
            ]
            wires_created = 0
            labels_created = 0
            if route_specs:
                apply_res = call(
                    bridge,
                    "vhApplyRoutedWires",
                    scratch,
                    cell,
                    view,
                    route_specs,
                    bool(item.get("replace_existing_wires", True)),
                    bool(item.get("keep_labels", True)),
                )
                if isinstance(apply_res, list) and len(apply_res) >= 6:
                    last_counter = apply_res[3]
                    wires_created = int(apply_res[4] or 0)
                    labels_created = int(apply_res[5] or 0)
            total_applied += 1
            routing_summary = {
                "step": plan["step"],
                "routed_nets": plan["routed_nets"],
                "skipped_nets": plan["skipped_nets"],
                "failed_nets": plan["failed_nets"],
                "wires_created": wires_created,
                "labels_created": labels_created,
            }
        elif kind == "layout_route":
            _flush_regular()
            layout_routing_summary = _run_layout_route(item)
            total_applied += 1
        elif kind == "eco_sync":
            _flush_regular()
            from . import layout_router, oa_netlist

            src_view = str(item.get("source_view", "schematic"))
            apply_changes = bool(item.get("apply", True))
            do_reroute = bool(item.get("reroute", False))
            nl = oa_netlist.export_netlist(bridge, scratch, cell, src_view, subckt=True)
            sch_top = (nl.get("cells") or {}).get(cell) or {}
            sch_insts = {inst["name"]: inst for inst in (sch_top.get("instances") or [])}

            raw_terms = call(bridge, "vhLayoutTerminals", scratch, cell, view)
            term_info = layout_router.extract_terminal_taps(raw_terms)
            lay_insts = {inst["name"]: inst for inst in term_info["instances"]}

            # Map schematic device -> matching layout unit(s) (exact or <NAME>_A/_B/_0 split units)
            sch_to_lay: dict[str, list[str]] = {}
            matched_lay: set[str] = set()
            for sname in sorted(sch_insts):
                if sname in lay_insts:
                    sch_to_lay[sname] = [sname]
                    matched_lay.add(sname)
                else:
                    prefix = sname + "_"
                    units = sorted(
                        ln for ln in lay_insts if ln.startswith(prefix) and ln not in matched_lay
                    )
                    if units:
                        sch_to_lay[sname] = units
                        matched_lay.update(units)

            added_in_sch = sorted(s for s in sch_insts if s not in sch_to_lay)
            extra_in_lay = sorted(
                ln for ln, lrec in lay_insts.items() if ln not in matched_lay and not lrec.get("is_block")
            )
            resized: list[dict] = []
            affected_nets: set[str] = set()
            eco_stmts: list[str] = []

            for sname, units in sch_to_lay.items():
                sp = sch_insts[sname].get("params") or {}
                s_nodes = sch_insts[sname].get("nodes") or []
                n_units = len(units)
                sch_l = sp.get("l")
                sch_nf_raw = sp.get("nf") or sp.get("fingers") or "1"
                try:
                    sch_nf_tot = max(1, int(round(float(str(sch_nf_raw)))))
                except ValueError:
                    sch_nf_tot = 1
                per_unit_nf = max(1, sch_nf_tot // n_units) if (sch_nf_tot % n_units == 0) else None

                for uname in units:
                    lp = lay_insts[uname].get("params") or {}
                    updates = {}
                    before = {}
                    if sch_l and "l" in lp and not values_equivalent(lp["l"], sch_l):
                        updates["l"] = str(sch_l)
                        before["l"] = lp["l"]
                    if per_unit_nf is not None and "fingers" in lp:
                        try:
                            cur_f = int(round(float(str(lp["fingers"]))))
                        except ValueError:
                            cur_f = None
                        if cur_f is not None and cur_f != per_unit_nf:
                            updates["fingers"] = str(per_unit_nf)
                            before["fingers"] = lp["fingers"]
                    if updates:
                        resized.append(
                            {"layout_inst": uname, "schematic_inst": sname, "before": before, "after": updates}
                        )
                        affected_nets.update(str(n) for n in s_nodes if n)
                        if apply_changes:
                            eco_stmts.append(f"vhEcoUpdateInst(cv {q(uname)} {_skill_param_pairs(updates)})")

            if eco_stmts and apply_changes:
                res = call(bridge, "vhApplyOps", scratch, cell, view, "progn(" + " ".join(eco_stmts) + " t)")
                if isinstance(res, list) and len(res) > 3:
                    last_counter = res[3]

            eco_reroute_res = None
            if do_reroute and affected_nets and isinstance(item.get("nets"), dict):
                sub_nets = {k: v for k, v in item["nets"].items() if k in affected_nets}
                if sub_nets:
                    eco_reroute_res = _run_layout_route(
                        {**item, "nets": sub_nets, "replace_nets": sorted(sub_nets.keys())}
                    )

            eco_summary = {
                "source_view": src_view,
                "applied": apply_changes,
                "resized": resized,
                "added_in_schematic": added_in_sch,
                "extra_in_layout": extra_in_lay,
                "affected_nets": sorted(affected_nets),
                "in_sync": not (resized or added_in_sch or extra_in_lay),
                **({"reroute": eco_reroute_res} if eco_reroute_res is not None else {}),
            }
            total_applied += 1
        else:
            regular_batch.append(item)

    _flush_regular()
    out = {
        "cell": cell,
        "view": view,
        "ops_applied": total_applied,
        "counter": last_counter,
        "verified": True,
    }
    if routing_summary is not None:
        out["routing"] = routing_summary
    if layout_routing_summary is not None:
        out["layout_routing"] = layout_routing_summary
    if eco_summary is not None:
        out["eco"] = eco_summary
    return out


def _is_default_noise(value, default) -> bool:
    if value in _EMPTY_VALUES:
        return True
    if default is not None and value == default:
        return True
    return False


def _topology_diff(bridge, source: str, scratch: str, cell: str, view: str, src_exists: bool):
    after_raw = call(bridge, "vhTopology", scratch, cell, view)
    before_raw = call(bridge, "vhTopology", source, cell, view) if src_exists else None

    def parse(raw):
        if not raw:
            return None, {}, {}, {}, {}, None
        cv_type, insts, terms, nets, layers, bbox = raw
        inst_map = {
            row[0]: {
                "lib": row[1],
                "cell": row[2],
                "view": row[3],
                "terminals": {t[0]: t[1] for t in (row[4] or [])},
            }
            for row in (insts or [])
        }
        term_map = {
            row[0]: {"direction": row[1], "net": row[2], "pins": row[3]} for row in (terms or [])
        }
        net_map = {row[0]: row[1] for row in (nets or [])}
        layer_map = {f"{row[0]}/{row[1]}": row[2] for row in (layers or [])}
        return cv_type, inst_map, term_map, net_map, layer_map, bbox

    b_type, b_insts, b_terms, b_nets, b_layers, b_bbox = parse(before_raw)
    a_type, a_insts, a_terms, a_nets, a_layers, a_bbox = parse(after_raw)

    added_insts = [
        {"name": k, "lib": v["lib"], "cell": v["cell"], "view": v["view"]}
        for k, v in sorted(a_insts.items())
        if k not in b_insts
    ]
    removed_insts = [
        {"name": k, "lib": v["lib"], "cell": v["cell"], "view": v["view"]}
        for k, v in sorted(b_insts.items())
        if k not in a_insts
    ]
    master_changes = []
    conn_changes = []
    for k in sorted(a_insts.keys() & b_insts.keys()):
        bi, ai = b_insts[k], a_insts[k]
        if (bi["lib"], bi["cell"], bi["view"]) != (ai["lib"], ai["cell"], ai["view"]):
            master_changes.append(
                {
                    "name": k,
                    "before": f"{bi['lib']}/{bi['cell']}/{bi['view']}",
                    "after": f"{ai['lib']}/{ai['cell']}/{ai['view']}",
                }
            )
        if bi["terminals"] != ai["terminals"]:
            conn_changes.append({"inst": k, "before": bi["terminals"], "after": ai["terminals"]})

    added_nets = sorted(set(a_nets) - set(b_nets))
    removed_nets = sorted(set(b_nets) - set(a_nets))
    pin_changes = []
    for p in sorted(set(a_terms) | set(b_terms)):
        if b_terms.get(p) != a_terms.get(p):
            pin_changes.append({"pin": p, "before": b_terms.get(p), "after": a_terms.get(p)})

    summary = {
        "cell": cell,
        "view": view,
        "cellview_type": a_type or b_type,
        "new_view": not src_exists,
        "instances": {
            "added": added_insts,
            "removed": removed_insts,
            "changed_master": master_changes,
        },
        "connectivity": {
            "added_nets": added_nets,
            "removed_nets": removed_nets,
            "pin_changes": pin_changes,
            "term_changes": conn_changes,
        },
    }
    if (a_type or b_type) == "maskLayout":
        deltas = []
        for lpp in sorted(set(a_layers) | set(b_layers)):
            bc, ac = b_layers.get(lpp, 0), a_layers.get(lpp, 0)
            if bc != ac:
                deltas.append({"layer": lpp, "before": bc, "after": ac, "delta": ac - bc})
        summary["layout"] = {
            "layer_deltas": deltas,
            "bbox_before": b_bbox,
            "bbox_after": a_bbox,
        }
    return summary, set(b_insts.keys()), set(a_insts.keys())


def diff(bridge, source, scratch, pairs, *, include_all: bool = False):
    changes = []
    views = []
    suppressed_defaults = 0
    for item in pairs:
        if len(item) == 3:
            cell, view, src_exists = item
        else:
            cell, view = item
            src_exists = True

        topo, b_insts, a_insts = _topology_diff(bridge, source, scratch, cell, view, src_exists)
        views.append(topo)

        def facts(lib):
            rows = call(bridge, "vhReadParamsExt", lib, cell, view)
            return {
                (inst, kind, param): (value, default)
                for inst, kind, param, value, default in (rows or [])
            }

        before = facts(source) if src_exists else {}
        after = facts(scratch)
        for key in sorted(before.keys() | after.keys()):
            b_pair = before.get(key)
            a_pair = after.get(key)
            b_val = b_pair[0] if b_pair else None
            a_val = a_pair[0] if a_pair else None
            if b_pair is not None and a_pair is not None and b_val == a_val:
                continue
            inst, kind, param = key
            if not include_all:
                # Suppress empty / default CDF parameter noise on added or removed instances.
                if inst not in b_insts and a_pair is not None and _is_default_noise(a_val, a_pair[1]):
                    suppressed_defaults += 1
                    continue
                if inst not in a_insts and b_pair is not None and _is_default_noise(b_val, b_pair[1]):
                    suppressed_defaults += 1
                    continue
            changes.append(
                {
                    "cell": cell,
                    "view": view,
                    "inst": inst,
                    "kind": kind,
                    "param": param,
                    "before": b_val,
                    "after": a_val,
                }
            )
    return {
        "views": views,
        "changes": changes,
        "suppressed_defaults": suppressed_defaults,
    }


def capture_fingerprint(bridge, lib: str, pairs: list[tuple[str, str]]) -> dict:
    """Capture a lightweight OA topology + non-default parameter fingerprint for fast branch compare."""
    views_map = {}
    for cell, view in pairs:
        key = f"{cell}/{view}"
        try:
            raw_topo = call(bridge, "vhTopology", lib, cell, view)
            raw_params = call(bridge, "vhReadParamsExt", lib, cell, view) or []
        except HarnessError:
            continue
        cv_type, insts, terms, nets, layers, bbox = raw_topo
        inst_map = {
            row[0]: {
                "lib": row[1],
                "cell": row[2],
                "view": row[3],
                "terminals": {t[0]: t[1] for t in (row[4] or [])},
            }
            for row in (insts or [])
        }
        param_map = {}
        for inst, kind, param, val, default in raw_params:
            if _is_default_noise(val, default):
                continue
            param_map.setdefault(inst, {})[f"{kind}:{param}"] = val
        views_map[key] = {
            "cell": cell,
            "view": view,
            "cellview_type": cv_type,
            "instances": inst_map,
            "terminals": {r[0]: r[1] for r in (terms or [])},
            "nets": sorted(r[0] for r in (nets or [])),
            "layers": {f"{r[0]}/{r[1]}": r[2] for r in (layers or [])},
            "bbox": bbox,
            "params": param_map,
        }
    return {"views": views_map}


def diff_fingerprints(
    fp_a: dict,
    fp_b: dict,
    *,
    label_a: str,
    label_b: str,
    cell_filter: set[str] | None = None,
    view_filter: str | None = None,
) -> dict:
    """Compare two branch fingerprints without mounting or modifying live OA libraries."""
    views_a = (fp_a or {}).get("views") or {}
    views_b = (fp_b or {}).get("views") or {}

    def _keep(key: str) -> bool:
        c, _, v = key.partition("/")
        if cell_filter and c not in cell_filter:
            return False
        if view_filter and v != view_filter:
            return False
        return True

    keys_a = {k for k in views_a if _keep(k)}
    keys_b = {k for k in views_b if _keep(k)}
    only_a = sorted(keys_a - keys_b)
    only_b = sorted(keys_b - keys_a)
    view_diffs = []
    param_diffs = []

    for key in sorted(keys_a & keys_b):
        va, vb = views_a[key], views_b[key]
        ia, ib = va.get("instances") or {}, vb.get("instances") or {}
        added_insts = sorted(set(ib) - set(ia))
        removed_insts = sorted(set(ia) - set(ib))
        nets_a, nets_b = set(va.get("nets") or []), set(vb.get("nets") or [])
        added_nets = sorted(nets_b - nets_a)
        removed_nets = sorted(nets_a - nets_b)

        pa, pb = va.get("params") or {}, vb.get("params") or {}
        local_pdiffs = []
        for inst in sorted(set(pa) | set(pb)):
            ma, mb = pa.get(inst) or {}, pb.get(inst) or {}
            for pkey in sorted(set(ma) | set(mb)):
                val_a, val_b = ma.get(pkey), mb.get(pkey)
                if not values_equivalent(val_a, val_b):
                    kind, _, pname = pkey.partition(":")
                    entry = {
                        "cell": va["cell"],
                        "view": va["view"],
                        "inst": inst,
                        "kind": kind,
                        "param": pname,
                        "a": val_a,
                        "b": val_b,
                    }
                    local_pdiffs.append(entry)
                    param_diffs.append(entry)

        if added_insts or removed_insts or added_nets or removed_nets or local_pdiffs:
            view_diffs.append(
                {
                    "cell": va["cell"],
                    "view": va["view"],
                    "added_instances": added_insts,
                    "removed_instances": removed_insts,
                    "added_nets": added_nets,
                    "removed_nets": removed_nets,
                    "param_change_count": len(local_pdiffs),
                }
            )

    return {
        "branch_a": label_a,
        "branch_b": label_b,
        "only_in_a": only_a,
        "only_in_b": only_b,
        "views": view_diffs,
        "changes": param_diffs,
        "identical": not (only_a or only_b or view_diffs or param_diffs),
    }
