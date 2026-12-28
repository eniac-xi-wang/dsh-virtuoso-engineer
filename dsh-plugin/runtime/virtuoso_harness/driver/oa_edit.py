"""Pass data to native OA operations. SKILL owns CDF, saving, layout/schematic ops, and undo."""

from virtuoso_bridge.virtuoso.layout import ops as layout_ops
from virtuoso_bridge.virtuoso.ops import q
from virtuoso_bridge.virtuoso.schematic import ops as sch_ops

from ..core.protocol import HarnessError
from .bridge_adapter import call

_EMPTY_VALUES = (None, "", "nil", False)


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
            updates = " ".join(
                f"vhChange(cv {q(op['name'])} {q(k)} {q(str(v))})" for k, v in params.items()
            )
            return f"progn({expr} {updates})"
        return expr

    if kind == "delete_inst":
        return (
            f"let((i) i = dbFindAnyInstByName(cv {q(op['name'])}) "
            f"unless(i vhFail(\"E_SANDBOX\" {q('Instance not found: ' + op['name'])})) "
            f"dbDeleteObject(i))"
        )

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
            updates = " ".join(
                f"vhChange(cv {q(op['name'])} {q(k)} {q(str(v))})" for k, v in params.items()
            )
            return f"progn({expr} {updates})"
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
    try:
        stmts = [_compile_op(item) for item in ops]
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise HarnessError("E_SANDBOX", f"Invalid structural patch op: {exc}") from exc
    script = "progn(" + " ".join(stmts) + " t)"
    result = call(bridge, "vhApplyOps", scratch, cell, view, script)
    return {
        "cell": cell,
        "view": view,
        "ops_applied": len(ops),
        "counter": result[3] if isinstance(result, list) and len(result) > 3 else None,
        "verified": True,
    }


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
