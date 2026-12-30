"""DRC-aware, mirror-symmetric, redundant-via analog layout router & PCell terminal extractor.

Pure Python (zero numpy dependency). Consumes live OA terminal geometry (`vhLayoutTerminals`),
live metal obstacles (`vhLayoutObstacles`), and OA techfile spacing/width constraints
(`vhTechConstraints`) to route leaf PCells and hierarchical sub-blocks with zero PDK hardcoding.
"""

from __future__ import annotations

from collections import defaultdict
import math


def _snap(v: float, grid: float = 0.005) -> float:
    return round(round(float(v) / grid) * grid, 4)


def _norm_box(bb) -> list[float] | None:
    if not isinstance(bb, (list, tuple)):
        return None
    if len(bb) == 2 and isinstance(bb[0], (list, tuple)) and isinstance(bb[1], (list, tuple)):
        x1, y1 = float(bb[0][0]), float(bb[0][1])
        x2, y2 = float(bb[1][0]), float(bb[1][1])
        return [_snap(min(x1, x2)), _snap(min(y1, y2)), _snap(max(x1, x2)), _snap(max(y1, y2))]
    if len(bb) == 4:
        x1, y1, x2, y2 = (float(v) for v in bb)
        return [_snap(min(x1, x2)), _snap(min(y1, y2)), _snap(max(x1, x2)), _snap(max(y1, y2))]
    return None


def _rect_dist(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    dx = max(0.0, max(a[0] - b[2], b[0] - a[2]))
    dy = max(0.0, max(a[1] - b[3], b[1] - a[3]))
    if dx == 0.0 or dy == 0.0:
        return max(dx, dy)
    return math.hypot(dx, dy)


def _parse_int_param(params: dict[str, str], keys: tuple[str, ...], default: int = 1) -> int:
    for k in keys:
        if k in params:
            try:
                return max(1, int(round(float(str(params[k]).strip()))))
            except ValueError:
                pass
    return default


def extract_terminal_taps(raw_terminals, *, redundant_vias: bool = True) -> dict:
    """Convert raw `vhLayoutTerminals` payload into structured per-instance terminal taps & pads."""
    if not isinstance(raw_terminals, (list, tuple)) or len(raw_terminals) < 6:
        return {"lib": None, "cell": None, "view": None, "bbox": None, "instances": [], "pins": []}

    lib, cell, view, cv_bbox, inst_rows, top_pin_rows = raw_terminals[:6]
    instances_out: list[dict] = []

    for row in inst_rows or []:
        if not isinstance(row, (list, tuple)) or len(row) < 11:
            continue
        iname, ilib, icell, iview, xy, orient, raw_bb, is_block, t_rows, m_rows, p_rows = row[:11]
        bbox = _norm_box(raw_bb)
        params = {str(p[0]): str(p[1]) for p in (p_rows or []) if isinstance(p, (list, tuple)) and len(p) >= 2}
        nf = _parse_int_param(params, ("fingers", "nf"), default=1)

        # Group master metal bars by terminal net name
        bars_by_net: dict[str, list[tuple[str, list[float]]]] = defaultdict(list)
        for m in m_rows or []:
            if isinstance(m, (list, tuple)) and len(m) >= 3:
                nb = _norm_box(m[2])
                if nb is not None:
                    bars_by_net[str(m[0])].append((str(m[1]), nb))

        # Group master pin figures by terminal name
        pins_by_term: dict[str, list[tuple[str, str, list[float]]]] = defaultdict(list)
        term_dirs: dict[str, str] = {}
        for tr in t_rows or []:
            if not isinstance(tr, (list, tuple)) or len(tr) < 3:
                continue
            tname = str(tr[0])
            term_dirs[tname] = str(tr[1] or "inputOutput")
            for pb in tr[2] or []:
                if isinstance(pb, (list, tuple)) and len(pb) >= 3:
                    nb = _norm_box(pb[2])
                    if nb is not None:
                        pins_by_term[tname].append((str(pb[0]), str(pb[1]), nb))

        is_mos = (not is_block) and ({"G", "S", "D"} <= set(bars_by_net.keys()) or {"G", "S", "D"} <= set(pins_by_term.keys()))
        term_entries: dict[str, dict] = {}

        if is_mos and bars_by_net:
            # Gate ('G'): horizontal M1 bar along top/bottom of poly -> tap extending outward
            g_bars = [b for _lyr, b in bars_by_net.get("G", [])]
            if g_bars:
                g_bar = max(g_bars, key=lambda b: (b[2] - b[0]))
                gx = _snap((g_bar[0] + g_bar[2]) / 2.0)
                gy_bot = g_bar[1]
                gy_via = _snap(gy_bot + 0.15)
                use_dbl = redundant_vias and (g_bar[2] - g_bar[0]) >= 0.60
                rc_g = [1, 2] if use_dbl else [1, 1]
                hw_g = 0.24 if use_dbl else 0.15
                term_entries["G"] = {
                    "name": "G",
                    "layer": "M1",
                    "tap_xy": [gx, gy_via],
                    "via_rc": rc_g,
                    "m1_pad": [_snap(gx - hw_g), _snap(gy_bot), _snap(gx + hw_g), _snap(gy_via + 0.15)],
                    "m2_pad": [_snap(gx - hw_g), _snap(gy_via - 0.15), _snap(gx + hw_g), _snap(gy_via + 0.15)],
                    "bar_bbox": g_bar,
                }

            # Drain ('D'): multi-finger bottom horizontal bus vs single-finger vertical strip (lower end)
            d_bars = [b for _lyr, b in bars_by_net.get("D", [])]
            if d_bars:
                horiz_d = [b for b in d_bars if (b[2] - b[0]) > 0.55 and (b[3] - b[1]) < 0.55]
                if nf >= 2 and horiz_d:
                    d_bar = max(horiz_d, key=lambda b: (b[2] - b[0]))
                    dx = _snap((d_bar[0] + d_bar[2]) / 2.0)
                    dy_top = d_bar[3]
                    dy_via = _snap(dy_top - 0.15)
                    rc_d = [1, 2] if redundant_vias else [1, 1]
                    hw_d = 0.24 if redundant_vias else 0.15
                    term_entries["D"] = {
                        "name": "D",
                        "layer": "M1",
                        "tap_xy": [dx, dy_via],
                        "via_rc": rc_d,
                        "m1_pad": [_snap(dx - hw_d), _snap(dy_via - 0.15), _snap(dx + hw_d), _snap(dy_top)],
                        "m2_pad": [_snap(dx - hw_d), _snap(dy_via - 0.15), _snap(dx + hw_d), _snap(dy_via + 0.15)],
                        "bar_bbox": d_bar,
                    }
                else:
                    d_bar = max(d_bars, key=lambda b: (b[3] - b[1]))
                    dx = _snap((d_bar[0] + d_bar[2]) / 2.0)
                    h_bar = d_bar[3] - d_bar[1]
                    dy = _snap(d_bar[1] + min(0.30, max(0.16, h_bar * 0.22)))
                    rc_d = [2, 1] if (redundant_vias and h_bar >= 0.60) else [1, 1]
                    hh_d = 0.24 if rc_d == [2, 1] else 0.15
                    term_entries["D"] = {
                        "name": "D",
                        "layer": "M1",
                        "tap_xy": [dx, dy],
                        "via_rc": rc_d,
                        "m1_pad": [_snap(dx - 0.14), _snap(dy - hh_d), _snap(dx + 0.14), _snap(dy + hh_d)],
                        "m2_pad": [_snap(dx - 0.14), _snap(dy - hh_d), _snap(dx + 0.14), _snap(dy + hh_d)],
                        "bar_bbox": d_bar,
                    }

            # Source ('S'): middle vertical M1 finger (upper end on nf==1 for clean separation from D!)
            s_bars = [b for _lyr, b in bars_by_net.get("S", [])]
            if s_bars:
                v_fingers = sorted([b for b in s_bars if (b[3] - b[1]) > 0.65], key=lambda b: b[0])
                s_bar = v_fingers[len(v_fingers) // 2] if v_fingers else max(s_bars, key=lambda b: (b[3] - b[1]))
                sx = _snap((s_bar[0] + s_bar[2]) / 2.0)
                h_bar = s_bar[3] - s_bar[1]
                if nf == 1:
                    sy = _snap(s_bar[3] - min(0.30, max(0.16, h_bar * 0.22)))
                else:
                    sy = _snap((s_bar[1] + s_bar[3]) / 2.0 + 0.10)
                rc_s = [2, 1] if (redundant_vias and h_bar >= 0.60) else [1, 1]
                hh_s = 0.24 if rc_s == [2, 1] else 0.15
                term_entries["S"] = {
                    "name": "S",
                    "layer": "M1",
                    "tap_xy": [sx, sy],
                    "via_rc": rc_s,
                    "m1_pad": [_snap(sx - 0.14), _snap(sy - hh_s), _snap(sx + 0.14), _snap(sy + hh_s)],
                    "m2_pad": [_snap(sx - 0.14), _snap(sy - hh_s), _snap(sx + 0.14), _snap(sy + hh_s)],
                    "bar_bbox": s_bar,
                }

        # Populate remaining terminals (passives, hierarchical sub-block pins, bulk pins)
        for tname, plist in pins_by_term.items():
            if tname in term_entries or not plist:
                continue
            lyr, _purp, bb = plist[0]
            cx = _snap((bb[0] + bb[2]) / 2.0)
            cy = _snap((bb[1] + bb[3]) / 2.0)
            w = bb[2] - bb[0]
            h = bb[3] - bb[1]
            if is_block:
                rc = [1, 2] if (redundant_vias and w >= h and w >= 0.45) else ([2, 1] if (redundant_vias and h >= 0.45) else [1, 1])
                hw = max(0.15, min(0.24, w / 2.0)) if rc[1] == 2 else 0.15
                hh = max(0.15, min(0.24, h / 2.0)) if rc[0] == 2 else 0.15
                term_entries[tname] = {
                    "name": tname,
                    "direction": term_dirs.get(tname, "inputOutput"),
                    "layer": lyr,
                    "tap_xy": [cx, cy],
                    "via_rc": rc,
                    "m1_pad": [_snap(cx - hw), _snap(cy - hh), _snap(cx + hw), _snap(cy + hh)],
                    "m2_pad": [_snap(cx - hw), _snap(cy - hh), _snap(cx + hw), _snap(cy + hh)],
                    "bar_bbox": bb,
                }
            else:
                # Passive (e.g., resistor PLUS/MINUS): slightly offset left for clean double via if narrow
                vx = _snap(bb[0] - 0.08) if (w < 0.35 and lyr == "M1") else cx
                rc = [2, 1] if (redundant_vias and h >= 0.40) else [1, 1]
                hh = 0.24 if rc == [2, 1] else 0.15
                term_entries[tname] = {
                    "name": tname,
                    "direction": term_dirs.get(tname, "inputOutput"),
                    "layer": lyr,
                    "tap_xy": [vx, cy],
                    "via_rc": rc,
                    "m1_pad": [_snap(min(vx - 0.15, bb[0])), _snap(cy - hh), _snap(max(vx + 0.15, bb[2])), _snap(cy + hh)],
                    "m2_pad": [_snap(vx - 0.15), _snap(cy - hh), _snap(vx + 0.15), _snap(cy + hh)],
                    "bar_bbox": bb,
                }

        instances_out.append(
            {
                "name": str(iname),
                "lib": str(ilib),
                "cell": str(icell),
                "view": str(iview),
                "xy": [float(xy[0]), float(xy[1])] if isinstance(xy, (list, tuple)) and len(xy) >= 2 else [0.0, 0.0],
                "orient": str(orient or "R0"),
                "bbox": bbox,
                "is_block": bool(is_block),
                "params": params,
                "terminals": term_entries,
            }
        )

    top_pins: list[dict] = []
    for pr in top_pin_rows or []:
        if not isinstance(pr, (list, tuple)) or len(pr) < 3:
            continue
        pname, pdir, pboxes = str(pr[0]), str(pr[1] or "inputOutput"), pr[2] or []
        norm_p = []
        for pb in pboxes:
            if isinstance(pb, (list, tuple)) and len(pb) >= 3:
                nb = _norm_box(pb[2])
                if nb is not None:
                    norm_p.append({"layer": str(pb[0]), "purpose": str(pb[1]), "bbox": nb})
        if norm_p:
            b0 = norm_p[0]["bbox"]
            top_pins.append(
                {
                    "name": pname,
                    "direction": pdir,
                    "layer": norm_p[0]["layer"],
                    "bbox": b0,
                    "center": [_snap((b0[0] + b0[2]) / 2.0), _snap((b0[1] + b0[3]) / 2.0)],
                    "shapes": norm_p,
                }
            )

    return {
        "lib": str(lib) if lib else None,
        "cell": str(cell) if cell else None,
        "view": str(view) if view else None,
        "bbox": _norm_box(cv_bbox),
        "instances": instances_out,
        "pins": top_pins,
    }


def plan_layout_routes(
    raw_terminals,
    raw_obstacles,
    *,
    nets: dict[str, list] | None = None,
    symmetric_pairs: list[dict] | None = None,
    local_straps: list[str] | None = None,
    power_nets: list[str] | None = None,
    auto_connect_blocks: bool = False,
    tech_constraints: dict | None = None,
    redundant_vias: bool = True,
    m1_layer: str = "M1",
    m2_layer: str = "M2",
    m3_layer: str = "M3",
    via1_name: str = "M2_M1",
    via2_name: str = "M3_M2",
    m2_width: float | None = None,
    m3_width: float | None = None,
    min_spacing: float | None = None,
    route_pins: list[dict] | None = None,
) -> dict:
    """Plan DRC-aware, mirror-symmetric, redundant-via M2(H)/M3(V) analog layout interconnect.

    Returns a dict containing `route_ops` (ready for `vhApplyLayoutRoutes`), per-net summary,
    symmetry report, and pre-emission different-net spacing verification.
    """
    term_data = extract_terminal_taps(raw_terminals, redundant_vias=redundant_vias)
    inst_map = {inst["name"]: inst for inst in term_data["instances"]}
    pin_map = {p["name"]: p for p in term_data["pins"]}

    # Derive DRC spacing & widths from OA techfile constraints (PDK-agnostic)
    tc = tech_constraints or {}
    mw = tc.get("min_width") or {}
    ms = tc.get("min_spacing") or {}
    w_m2 = float(m2_width) if m2_width else max(0.28, float(mw.get(m2_layer, 0.10)) * 2.5)
    w_m3 = float(m3_width) if m3_width else max(0.30, float(mw.get(m3_layer, 0.10)) * 2.8)
    s_m2 = float(min_spacing) if min_spacing else max(0.16, float(ms.get(m2_layer, 0.10)) + 0.06)
    s_m3 = float(min_spacing) if min_spacing else max(0.16, float(ms.get(m3_layer, 0.10)) + 0.06)
    pitch_m2 = _snap(w_m2 + s_m2 + 0.12)
    pitch_m3 = _snap(w_m3 + s_m3 + 0.18)

    # Assemble netlist to route
    net_specs: dict[str, list] = {str(k): list(v) for k, v in (nets or {}).items() if v}
    if auto_connect_blocks:
        by_pin: dict[str, list[dict]] = defaultdict(list)
        for inst in term_data["instances"]:
            if inst["is_block"]:
                for tname in inst["terminals"]:
                    by_pin[tname].append({"inst": inst["name"], "term": tname})
        for pname, eps in by_pin.items():
            if len(eps) >= 2 and pname not in net_specs:
                net_specs[pname] = eps

    # Load existing metal obstacles (non-replaced nets & fixed metal)
    # List of (x1, y1, x2, y2, net_tag)
    occ: dict[str, list[tuple[float, float, float, float, str]]] = {m2_layer: [], m3_layer: []}
    if isinstance(raw_obstacles, (list, tuple)) and len(raw_obstacles) >= 2:
        for sh in raw_obstacles[1] or []:
            if isinstance(sh, (list, tuple)) and len(sh) >= 3:
                lyr = str(sh[0])
                bb = _norm_box(sh[1])
                rnet = str(sh[2] or "__FIXED__")
                if lyr in occ and bb is not None:
                    occ[lyr].append((bb[0], bb[1], bb[2], bb[3], rnet))

    route_ops: list[list] = []
    emitted_vias: set[tuple[str, float, float]] = set()
    power_set = {str(n) for n in (power_nets or [])}

    def is_clear(lyr: str, x1: float, y1: float, x2: float, y2: float, net: str) -> bool:
        box = (_snap(min(x1, x2)), _snap(min(y1, y2)), _snap(max(x1, x2)), _snap(max(y1, y2)))
        lim = s_m2 if lyr == m2_layer else s_m3
        for ox1, oy1, ox2, oy2, onet in occ[lyr]:
            if onet == net:
                continue
            if _rect_dist(box, (ox1, oy1, ox2, oy2)) < lim - 1e-6:
                return False
        return True

    def emit_rect(lyr: str, x1: float, y1: float, x2: float, y2: float, net: str):
        rx1, ry1, rx2, ry2 = _snap(min(x1, x2)), _snap(min(y1, y2)), _snap(max(x1, x2)), _snap(max(y1, y2))
        route_ops.append(["rect", lyr, "drawing", [rx1, ry1, rx2, ry2], net])
        if lyr in occ:
            occ[lyr].append((rx1, ry1, rx2, ry2, net))

    def emit_via(vname: str, x: float, y: float, rows: int, cols: int, net: str):
        key = (vname, _snap(x), _snap(y))
        if key in emitted_vias:
            return
        emitted_vias.add(key)
        route_ops.append(["via", vname, [key[1], key[2]], int(rows), int(cols), net])

    def emit_m2_h(y: float, x1: float, x2: float, net: str, w: float | None = None):
        hw = (w or w_m2) / 2.0
        emit_rect(m2_layer, min(x1, x2) - hw, y - hw, max(x1, x2) + hw, y + hw, net)

    def emit_m2_v(x: float, y1: float, y2: float, net: str, w: float | None = None):
        hw = (w or w_m2) / 2.0
        emit_rect(m2_layer, x - hw, min(y1, y2) - hw, x + hw, max(y1, y2) + hw, net)

    def emit_m3_v(x: float, y1: float, y2: float, net: str, w: float | None = None):
        hw = (w or w_m3) / 2.0
        emit_rect(m3_layer, x - hw, min(y1, y2) - hw, x + hw, max(y1, y2) + hw, net)

    def emit_via23(x: float, y: float, net: str, rc: tuple[int, int] | None = None):
        if rc is None:
            rc = (2, 2) if (net in power_set and redundant_vias) else ((1, 2) if redundant_vias else (1, 1))
        r, c = rc
        emit_via(via2_name, x, y, r, c, net)
        hwx = 0.24 if c >= 2 else 0.15
        hwy = 0.24 if r >= 2 else 0.15
        emit_rect(m2_layer, x - hwx, y - hwy, x + hwx, y + hwy, net)
        emit_rect(m3_layer, x - hwx, y - hwy, x + hwx, y + hwy, net)

    # Resolve endpoints for every net & reserve terminal M2 landing pads upfront so other nets avoid them!
    resolved_nets: dict[str, list[dict]] = {}
    failed_nets: dict[str, str] = {}
    tapped_keys: set[tuple[str, str]] = set()

    for net, eps in net_specs.items():
        pts: list[dict] = []
        for ep in eps:
            if isinstance(ep, dict) and "inst" in ep and "term" in ep:
                inst = inst_map.get(str(ep["inst"]))
                if not inst:
                    failed_nets[net] = f"Instance not found: {ep['inst']}"
                    continue
                td = inst["terminals"].get(str(ep["term"]))
                if not td:
                    failed_nets[net] = f"Terminal {ep['term']} not found on {ep['inst']}"
                    continue
                tx, ty = td["tap_xy"]
                lyr = td["layer"]
                rc = tuple(td["via_rc"])
                tkey = (str(ep["inst"]), str(ep["term"]))
                if tkey not in tapped_keys:
                    tapped_keys.add(tkey)
                    if lyr == m1_layer:
                        p1 = td["m1_pad"]
                        p2 = td["m2_pad"]
                        emit_rect(m1_layer, p1[0], p1[1], p1[2], p1[3], net)
                        emit_via(via1_name, tx, ty, rc[0], rc[1], net)
                        emit_rect(m2_layer, p2[0], p2[1], p2[2], p2[3], net)
                        pad_w = round(p2[2] - p2[0], 4)
                    elif lyr == m2_layer:
                        p2 = td["m2_pad"]
                        emit_rect(m2_layer, p2[0], p2[1], p2[2], p2[3], net)
                        pad_w = round(p2[2] - p2[0], 4)
                    else:
                        pad_w = w_m3
                else:
                    pad_w = w_m2
                pts.append({"x": tx, "y": ty, "layer": m2_layer if lyr == m1_layer else lyr, "pad_w": pad_w})
            elif isinstance(ep, dict) and "pin" in ep:
                pin = pin_map.get(str(ep["pin"]))
                if not pin:
                    failed_nets[net] = f"Pin not found: {ep['pin']}"
                    continue
                cx, cy = pin["center"]
                pts.append({"x": cx, "y": cy, "layer": pin["layer"], "pad_w": w_m2})
            elif isinstance(ep, dict) and "xy" in ep:
                xy = ep["xy"]
                lyr = str(ep.get("layer", m2_layer))
                x, y = _snap(xy[0]), _snap(xy[1])
                if lyr == m1_layer:
                    rc = (2, 2) if (net in power_set and redundant_vias) else ((1, 2) if redundant_vias else (1, 1))
                    hwx = 0.24 if rc[1] >= 2 else 0.15
                    hwy = 0.24 if rc[0] >= 2 else 0.15
                    emit_rect(m1_layer, x - hwx, y - hwy, x + hwx, y + hwy, net)
                    emit_via(via1_name, x, y, rc[0], rc[1], net)
                    emit_rect(m2_layer, x - hwx, y - hwy, x + hwx, y + hwy, net)
                    lyr = m2_layer
                pts.append({"x": x, "y": y, "layer": lyr, "pad_w": w_m2})
        if len(pts) >= 2:
            resolved_nets[net] = pts
        elif len(pts) == 1 and net not in failed_nets:
            resolved_nets[net] = pts

    # Track allocator helpers
    def find_clear_m3_col(x_pref: float, y1: float, y2: float, net: str, w: float) -> float | None:
        hw = max(w / 2.0, 0.24)
        lo_y, hi_y = min(y1, y2) - 0.20, max(y1, y2) + 0.20
        for step in range(0, 60):
            for sign in (0,) if step == 0 else (-1, 1):
                cand = _snap(x_pref + sign * step * pitch_m3)
                if is_clear(m3_layer, cand - hw, lo_y, cand + hw, hi_y, net):
                    return cand
        return None

    def find_clear_m2_y(y_pref: float, x1: float, x2: float, net: str, w: float) -> float | None:
        hw = max(w / 2.0, 0.16)
        lo_x, hi_x = min(x1, x2) - 0.24, max(x1, x2) + 0.24
        for step in range(0, 40):
            for sign in (0,) if step == 0 else (1, -1):
                cand = _snap(y_pref + sign * step * pitch_m2)
                if is_clear(m2_layer, lo_x, cand - hw, hi_x, cand + hw, net):
                    return cand
        return None

    def connect_endpoints_to_trunk(net: str, pts: list[dict], x_trunk: float, w_h: float, w_v: float):
        # Group points within 0.35 um in Y so same-row terminals share one clean horizontal M2 bar
        sorted_pts = sorted(pts, key=lambda p: (p["y"], p["x"]))
        bands: list[list[dict]] = []
        for p in sorted_pts:
            if bands and abs(p["y"] - bands[-1][0]["y"]) <= 0.35:
                bands[-1].append(p)
            else:
                bands.append([p])

        trunk_ys: list[float] = []
        for band in bands:
            y_avg = _snap(sum(p["y"] for p in band) / len(band))
            xs = [p["x"] for p in band] + [x_trunk]
            x_lo, x_hi = min(xs), max(xs)
            # Try routing directly on y_avg; if blocked by another net on M2, shift cleanly to clear track
            y_track = find_clear_m2_y(y_avg, x_lo, x_hi, net, w_h)
            if y_track is None:
                y_track = y_avg
            for p in band:
                if abs(p["y"] - y_track) > 0.01:
                    # Match stub width to endpoint pad_w so zero concave M2 step notches ever form!
                    stub_w = max(w_h, min(0.48, float(p.get("pad_w") or w_h)))
                    emit_m2_v(p["x"], p["y"], y_track, net, w=stub_w)
            if abs(x_hi - x_lo) > 0.01:
                emit_m2_h(y_track, x_lo, x_hi, net, w=w_h)
            if len(bands) >= 2 or any(p["layer"] == m3_layer for p in band):
                emit_via23(x_trunk, y_track, net)
            trunk_ys.append(y_track)

        if len(trunk_ys) >= 2:
            emit_m3_v(x_trunk, min(trunk_ys), max(trunk_ys), net, w=w_v)

    routed_nets: list[str] = []
    symmetry_report: list[dict] = []
    handled: set[str] = set()

    # ---- Pass 1: Mirror-Symmetric Differential / Folding Pairs ----
    for sp in symmetric_pairs or []:
        pair_nets = sp.get("nets") or []
        if len(pair_nets) != 2:
            continue
        na, nb = str(pair_nets[0]), str(pair_nets[1])
        if na not in resolved_nets or nb not in resolved_nets:
            continue
        pts_a, pts_b = resolved_nets[na], resolved_nets[nb]
        all_pts = pts_a + pts_b
        axis = float(sp["axis"]) if "axis" in sp else _snap(sum(p["x"] for p in all_pts) / len(all_pts))
        base_off = float(sp.get("trunk_offset", max(0.80, pitch_m3)))
        y_lo = min(p["y"] for p in all_pts) - 0.5
        y_hi = max(p["y"] for p in all_pts) + 0.5
        hw = max(w_m3 / 2.0, 0.24)

        chosen_off = None
        for step in range(0, 40):
            cand_off = _snap(base_off + step * pitch_m3)
            xa = _snap(axis - cand_off)
            xb = _snap(axis + cand_off)
            if is_clear(m3_layer, xa - hw, y_lo, xa + hw, y_hi, na) and is_clear(
                m3_layer, xb - hw, y_lo, xb + hw, y_hi, nb
            ):
                chosen_off = cand_off
                break
        if chosen_off is None:
            chosen_off = _snap(base_off)
        xa, xb = _snap(axis - chosen_off), _snap(axis + chosen_off)
        connect_endpoints_to_trunk(na, pts_a, xa, w_m2, w_m3)
        connect_endpoints_to_trunk(nb, pts_b, xb, w_m2, w_m3)
        handled.update((na, nb))
        routed_nets.extend((na, nb))
        symmetry_report.append(
            {"nets": [na, nb], "axis": _snap(axis), "trunks": [xa, xb], "offset_um": chosen_off, "mirrored": True}
        )

    # ---- Pass 2: Direct Local Straps ----
    for lnet in local_straps or []:
        net = str(lnet)
        if net in handled or net not in resolved_nets:
            continue
        pts = resolved_nets[net]
        xs = sorted(p["x"] for p in pts)
        x_pref = _snap(xs[len(xs) // 2])
        y_lo, y_hi = min(p["y"] for p in pts), max(p["y"] for p in pts)
        w_h = w_m2 * (1.25 if net in power_set else 1.0)
        w_v = w_m3 * (1.25 if net in power_set else 1.0)
        x_tr = find_clear_m3_col(x_pref, y_lo, y_hi, net, w_v)
        if x_tr is None:
            x_tr = x_pref
        connect_endpoints_to_trunk(net, pts, x_tr, w_h, w_v)
        handled.add(net)
        routed_nets.append(net)

    # ---- Pass 3: Remaining Multi-Pin Nets ----
    for net, pts in resolved_nets.items():
        if net in handled:
            continue
        xs = sorted(p["x"] for p in pts)
        x_pref = _snap(xs[len(xs) // 2])
        y_lo, y_hi = min(p["y"] for p in pts), max(p["y"] for p in pts)
        w_h = w_m2 * (1.35 if net in power_set else 1.0)
        w_v = w_m3 * (1.35 if net in power_set else 1.0)
        x_tr = find_clear_m3_col(x_pref, y_lo, y_hi, net, w_v)
        if x_tr is None:
            x_tr = x_pref
        connect_endpoints_to_trunk(net, pts, x_tr, w_h, w_v)
        handled.add(net)
        routed_nets.append(net)

    # Optional perimeter top-level pins
    for pd in route_pins or []:
        bb = _norm_box(pd["bbox"])
        if bb is not None:
            route_ops.append(
                [
                    "pin",
                    str(pd["name"]),
                    str(pd.get("direction", "inputOutput")),
                    str(pd.get("layer", m2_layer)),
                    str(pd.get("purpose", "pin")),
                    str(pd.get("label_purpose", "label")),
                    bb,
                    float(pd.get("label_height", 0.40)),
                ]
            )

    # Pre-emission different-net spacing audit across M2 & M3
    spacing_warnings: list[dict] = []
    for lyr, lim in ((m2_layer, float(ms.get(m2_layer, 0.10))), (m3_layer, float(ms.get(m3_layer, 0.10)))):
        rs = occ[lyr]
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                if rs[i][4] == rs[j][4]:
                    continue
                d = _rect_dist(rs[i][:4], rs[j][:4])
                if d < lim - 1e-6:
                    spacing_warnings.append(
                        {"layer": lyr, "dist_um": round(d, 4), "min_um": lim, "nets": [rs[i][4], rs[j][4]]}
                    )
                    if len(spacing_warnings) >= 20:
                        break
            if len(spacing_warnings) >= 20:
                break

    return {
        "route_ops": route_ops,
        "routed_nets": routed_nets,
        "failed_nets": failed_nets,
        "symmetry": symmetry_report,
        "spacing_warnings": spacing_warnings,
        "rules_used": {
            "m2_width": w_m2,
            "m3_width": w_m3,
            "m2_spacing": s_m2,
            "m3_spacing": s_m3,
            "redundant_vias": redundant_vias,
        },
    }
