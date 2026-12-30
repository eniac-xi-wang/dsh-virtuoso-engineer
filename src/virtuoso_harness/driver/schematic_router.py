"""Obstacle-avoiding orthogonal A* schematic auto-router for Cadence Virtuoso OA schematics.

Enforces strict Cadence schematic electrical safety:
- Never shorts distinct nets (forbids collinear overlaps, bends on another net, or touching another net's pins).
- Permits clean 90-degree straight-through crossings only when necessary (with crossing penalty).
- Routes multi-pin nets incrementally (Steiner-like shared trunks with clean T-junctions).
- Skips power/ground nets by default so supply rails stay clean labelled stubs.
"""

import heapq
import math
from collections import defaultdict

DEFAULT_SKIP_NETS = frozenset(
    {"vdd", "vdd!", "avdd", "dvdd", "vsup", "vss", "vss!", "gnd", "gnd!", "agnd", "dgnd"}
)
_PIN_CELLS = frozenset({"ipin", "opin", "iopin"})

# Direction encodings: 0=none/start, 1=horizontal, 2=vertical
_DIR_NONE = 0
_DIR_H = 1
_DIR_V = 2


def _snap_grid(val: float, step: float) -> int:
    return int(round(val / step))


def _dist_sq(a: tuple[float, float], b: tuple[float, float]) -> float:
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def _simplify_polyline(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Remove duplicate and collinear intermediate points from an orthogonal polyline."""
    if len(pts) <= 2:
        return pts
    dedup = [pts[0]]
    for p in pts[1:]:
        if abs(p[0] - dedup[-1][0]) > 1e-6 or abs(p[1] - dedup[-1][1]) > 1e-6:
            dedup.append(p)
    if len(dedup) <= 2:
        return dedup
    out = [dedup[0]]
    for i in range(1, len(dedup) - 1):
        ax, ay = out[-1]
        bx, by = dedup[i]
        cx, cy = dedup[i + 1]
        same_x = abs(ax - bx) < 1e-6 and abs(bx - cx) < 1e-6
        same_y = abs(ay - by) < 1e-6 and abs(by - cy) < 1e-6
        if not (same_x or same_y):
            out.append((bx, by))
    out.append(dedup[-1])
    return out


def _pick_label_anchor(segments: list[list[tuple[float, float]]]) -> tuple[float, float] | None:
    """Choose the midpoint of the longest straight wire segment for clean net label placement."""
    best_len = -1.0
    best_pt = None
    for poly in segments:
        for i in range(len(poly) - 1):
            x0, y0 = poly[i]
            x1, y1 = poly[i + 1]
            seg_len = math.hypot(x1 - x0, y1 - y0)
            if seg_len > best_len:
                best_len = seg_len
                best_pt = (round((x0 + x1) / 2.0, 4), round((y0 + y1) / 2.0, 4))
    return best_pt


def _extract_scene(geo_raw) -> tuple[dict[str, list[dict]], list[tuple[float, float, float, float]]]:
    """Parse vhSchematicGeo raw output into net->terminals and tight instance body obstacle boxes."""
    if not isinstance(geo_raw, list) or len(geo_raw) < 6:
        return {}, []
    _cv_type, _cv_bbox, inst_rows, _wire_rows, _label_rows, pin_rows = geo_raw

    nets: dict[str, list[dict]] = defaultdict(list)
    obstacles: list[tuple[float, float, float, float]] = []

    for row in inst_rows or []:
        if not isinstance(row, list) or len(row) < 8:
            continue
        iname, ilib, icell, _iview, _xy, _orient, _bbox, terms = row[:8]
        if str(ilib) == "basic" and str(icell) in _PIN_CELLS:
            continue
        t_pts = []
        for trow in terms or []:
            if not isinstance(trow, list) or len(trow) < 3:
                continue
            tname, nname, center = trow[0], trow[1], trow[2]
            if not isinstance(center, list) or len(center) < 2:
                continue
            px, py = float(center[0]), float(center[1])
            t_pts.append((px, py))
            if nname and str(nname).strip():
                nets[str(nname).strip()].append(
                    {"x": px, "y": py, "kind": "instTerm", "inst": str(iname), "term": str(tname)}
                )
        # Tight symbol body from actual terminal extents (avoids Cadence's inflated CDF text bbox)
        if len(t_pts) >= 2:
            xs = [p[0] for p in t_pts]
            ys = [p[1] for p in t_pts]
            x0, x1 = min(xs), max(xs)
            y0, y1 = min(ys), max(ys)
            if (x1 - x0) > 0.05 and (y1 - y0) > 0.05:
                obstacles.append((x0, y0, x1, y1))
            elif (x1 - x0) > 0.05:
                obstacles.append((x0, y0 - 0.125, x1, y1 + 0.125))
            elif (y1 - y0) > 0.05:
                obstacles.append((x0 - 0.125, y0, x1 + 0.125, y1))

    for prow in pin_rows or []:
        if not isinstance(prow, list) or len(prow) < 4:
            continue
        pname, _pdir, nname, center = prow[0], prow[1], prow[2], prow[3]
        if not isinstance(center, list) or len(center) < 2:
            continue
        net_key = str(nname or pname or "").strip()
        if net_key:
            nets[net_key].append({"x": float(center[0]), "y": float(center[1]), "kind": "pin", "pin": str(pname)})

    return dict(nets), obstacles


def plan_schematic_routes(
    geo_raw,
    *,
    nets_filter: list[str] | None = None,
    skip_nets: list[str] | None = None,
    grid: float = 0.125,
    max_expansions: int = 35000,
) -> dict:
    """Compute collision-free orthogonal Manhattan wire polylines for schematic signal nets."""
    step = float(grid or 0.125)
    if step <= 0.01 or step > 2.0:
        step = 0.125

    nets_map, raw_obstacles = _extract_scene(geo_raw)
    if skip_nets is None:
        skip_set = set(DEFAULT_SKIP_NETS)
    else:
        skip_set = {s.strip().lower() for s in skip_nets if s.strip()}
    allow_set = {s.strip() for s in (nets_filter or []) if s.strip()}

    # Auto-refine step to 0.0625 if terminals sit on half-grid multiples of 0.125
    all_pts = [(t["x"], t["y"]) for tlist in nets_map.values() for t in tlist]
    if all_pts and step > 0.0625:
        off_grid = sum(
            1 for x, y in all_pts if abs(x / step - round(x / step)) > 0.08 or abs(y / step - round(y / step)) > 0.08
        )
        if off_grid > 0:
            step = 0.0625

    if not all_pts:
        return {"step": step, "routed_nets": [], "skipped_nets": [], "failed_nets": [], "routes": []}

    # Routing grid bounds with generous margin around the entire schematic
    g_xs = [_snap_grid(x, step) for x, _ in all_pts]
    g_ys = [_snap_grid(y, step) for _, y in all_pts]
    margin = max(8, int(round(1.5 / step)))
    min_gx, max_gx = min(g_xs) - margin, max(g_xs) + margin
    min_gy, max_gy = min(g_ys) - margin, max(g_ys) + margin

    # Pin occupancy table (strictly owned by each pin's net)
    pin_owner: dict[tuple[int, int], set[str]] = defaultdict(set)
    for nname, tlist in nets_map.items():
        for t in tlist:
            pin_owner[(_snap_grid(t["x"], step), _snap_grid(t["y"], step))].add(nname)

    # Strict interior obstacle cells for symbol bodies (keep outer perimeter pins accessible!)
    body_cells: set[tuple[int, int]] = set()
    for x0, y0, x1, y1 in raw_obstacles:
        gx0 = _snap_grid(x0, step)
        gx1 = _snap_grid(x1, step)
        gy0 = _snap_grid(y0, step)
        gy1 = _snap_grid(y1, step)
        # Mark strict interior (excluding boundary pins)
        for gx in range(gx0 + 1, gx1):
            for gy in range(gy0 + 1, gy1):
                if (gx, gy) not in pin_owner:
                    body_cells.add((gx, gy))

    # Select and sort nets to route (shortest HPWL first for clean local channels)
    to_route: list[tuple[float, str, list[dict]]] = []
    skipped_nets: list[str] = []
    for nname, tlist in sorted(nets_map.items()):
        # Deduplicate coincident terminals
        uniq = []
        seen_xy = set()
        for t in tlist:
            k = (round(t["x"], 4), round(t["y"], 4))
            if k not in seen_xy:
                seen_xy.add(k)
                uniq.append(t)
        if allow_set and nname not in allow_set:
            skipped_nets.append(nname)
            continue
        if not allow_set and nname.lower() in skip_set:
            skipped_nets.append(nname)
            continue
        if len(uniq) < 2:
            skipped_nets.append(nname)
            continue
        xs = [t["x"] for t in uniq]
        ys = [t["y"] for t in uniq]
        hpwl = (max(xs) - min(xs)) + (max(ys) - min(ys))
        to_route.append((hpwl, nname, uniq))
    to_route.sort(key=lambda item: (item[0], item[1]))

    # Track wire ownership per grid cell to enforce ZERO shorts
    h_owner: dict[tuple[int, int], str] = {}
    v_owner: dict[tuple[int, int], str] = {}
    corner_owner: dict[tuple[int, int], str] = {}

    def _can_use_cell(gx: int, gy: int, move_dir: int, net_name: str, is_target: bool) -> tuple[bool, float]:
        if gx < min_gx or gx > max_gx or gy < min_gy or gy > max_gy:
            return False, 0.0
        owners = pin_owner.get((gx, gy))
        if owners and (net_name not in owners or len(owners) > 1):
            return False, 0.0
        if not is_target and (gx, gy) in body_cells:
            return False, 0.0
        co = corner_owner.get((gx, gy))
        if co is not None and co != net_name:
            return False, 0.0
        ho = h_owner.get((gx, gy))
        vo = v_owner.get((gx, gy))
        if move_dir == _DIR_H:
            if ho is not None and ho != net_name:
                return False, 0.0
            if vo is not None and vo != net_name:
                # Straight-through perpendicular crossing is electrically safe, add mild penalty
                return True, 12.0
        elif move_dir == _DIR_V:
            if vo is not None and vo != net_name:
                return False, 0.0
            if ho is not None and ho != net_name:
                return True, 12.0
        return True, 0.0

    def _astar(start: tuple[int, int], targets: set[tuple[int, int]], net_name: str) -> list[tuple[int, int]] | None:
        if start in targets:
            return [start]
        target_list = list(targets)

        def h_est(p: tuple[int, int]) -> float:
            px, py = p
            return min(abs(px - tx) + abs(py - ty) for tx, ty in target_list)

        # PQ entry: (f, g, gx, gy, prev_dir)
        pq: list[tuple[float, float, int, int, int]] = [(h_est(start), 0.0, start[0], start[1], _DIR_NONE)]
        best_g: dict[tuple[int, int, int], float] = {(start[0], start[1], _DIR_NONE): 0.0}
        parent: dict[tuple[int, int, int], tuple[int, int, int] | None] = {(start[0], start[1], _DIR_NONE): None}
        expansions = 0

        while pq and expansions < max_expansions:
            _f, g, gx, gy, pdir = heapq.heappop(pq)
            state = (gx, gy, pdir)
            if g > best_g.get(state, 1e18) + 1e-9:
                continue
            if (gx, gy) in targets:
                path = []
                cur = state
                while cur is not None:
                    path.append((cur[0], cur[1]))
                    cur = parent[cur]
                path.reverse()
                return path
            expansions += 1

            # Check if we are allowed to bend at (gx, gy)
            other_on_cell = (
                (h_owner.get((gx, gy)) not in (None, net_name))
                or (v_owner.get((gx, gy)) not in (None, net_name))
            )

            for dx, dy, ndir in ((1, 0, _DIR_H), (-1, 0, _DIR_H), (0, 1, _DIR_V), (0, -1, _DIR_V)):
                # Never bend on a cell occupied by another net's perpendicular wire (would create a short!)
                if pdir != _DIR_NONE and ndir != pdir and other_on_cell:
                    continue
                nx, ny = gx + dx, gy + dy
                is_tgt = (nx, ny) in targets
                ok, extra_cost = _can_use_cell(nx, ny, ndir, net_name, is_tgt)
                if not ok:
                    continue
                # If arriving at a target on another net's crossing wire, disallow endpoint on foreign wire
                if is_tgt and (
                    (h_owner.get((nx, ny)) not in (None, net_name))
                    or (v_owner.get((nx, ny)) not in (None, net_name))
                ):
                    continue
                step_cost = 1.0 + extra_cost
                if pdir != _DIR_NONE and ndir != pdir:
                    step_cost += 2.5
                # Free reuse along existing segments of our own net encourages clean shared trunks
                if (ndir == _DIR_H and h_owner.get((nx, ny)) == net_name) or (
                    ndir == _DIR_V and v_owner.get((nx, ny)) == net_name
                ):
                    step_cost = 0.25
                ng = g + step_cost
                nstate = (nx, ny, ndir)
                if ng + 1e-9 < best_g.get(nstate, 1e18):
                    best_g[nstate] = ng
                    parent[nstate] = state
                    heapq.heappush(pq, (ng + h_est((nx, ny)), ng, nx, ny, ndir))
        return None

    routes_out = []
    routed_nets = []
    failed_nets = []

    for _hpwl, nname, terminals in to_route:
        grid_terms = [(_snap_grid(t["x"], step), _snap_grid(t["y"], step), t["x"], t["y"]) for t in terminals]
        tree_cells: set[tuple[int, int]] = {(grid_terms[0][0], grid_terms[0][1])}
        remaining = list(grid_terms[1:])
        net_grid_paths: list[list[tuple[int, int]]] = []
        ok_all = True

        while remaining:
            # Pick nearest remaining terminal to current net tree
            best_idx = 0
            best_d = 1e18
            for idx, (gx, gy, _, _) in enumerate(remaining):
                d = min(abs(gx - tx) + abs(gy - ty) for tx, ty in tree_cells)
                if d < best_d:
                    best_d = d
                    best_idx = idx
            gx, gy, _, _ = remaining.pop(best_idx)
            path = _astar((gx, gy), tree_cells, nname)
            if path is None:
                ok_all = False
                break
            net_grid_paths.append(path)
            for cell_pt in path:
                tree_cells.add(cell_pt)

        if not ok_all or not net_grid_paths:
            failed_nets.append(nname)
            continue

        # Commit wire ownership to global grid tables
        polylines: list[list[tuple[float, float]]] = []
        for path in net_grid_paths:
            if len(path) >= 1:
                corner_owner[path[0]] = nname
                corner_owner[path[-1]] = nname
            for i in range(len(path) - 1):
                ax, ay = path[i]
                bx, by = path[i + 1]
                if ay == by:
                    h_owner[(ax, ay)] = nname
                    h_owner[(bx, by)] = nname
                else:
                    v_owner[(ax, ay)] = nname
                    v_owner[(bx, by)] = nname
                if 0 < i < len(path) - 1:
                    px, py = path[i - 1]
                    if (px == ax) != (ax == bx):
                        corner_owner[(ax, ay)] = nname

            world_pts = [(round(gx * step, 4), round(gy * step, 4)) for gx, gy in path]
            poly = _simplify_polyline(world_pts)
            if len(poly) >= 2:
                polylines.append(poly)

        # Add exact sub-grid pin snap stubs if any terminal wasn't exactly on a grid vertex
        for gx, gy, wx, wy in grid_terms:
            sx, sy = round(gx * step, 4), round(gy * step, 4)
            if abs(wx - sx) > 1e-4 or abs(wy - sy) > 1e-4:
                stub = _simplify_polyline([(round(wx, 4), round(wy, 4)), (round(wx, 4), sy), (sx, sy)])
                if len(stub) >= 2:
                    polylines.append(stub)

        label_xy = _pick_label_anchor(polylines)
        routes_out.append(
            {
                "net": nname,
                "terminal_count": len(terminals),
                "segments": [[[p[0], p[1]] for p in poly] for poly in polylines],
                "label_xy": [label_xy[0], label_xy[1]] if label_xy else None,
            }
        )
        routed_nets.append(nname)

    return {
        "step": step,
        "routed_nets": routed_nets,
        "skipped_nets": sorted(skipped_nets),
        "failed_nets": sorted(failed_nets),
        "routes": routes_out,
    }
