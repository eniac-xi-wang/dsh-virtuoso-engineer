"""Unified DRC/LVS/PEX verification manager:
- PDK-agnostic OA Techfile + KLayout Python pre-signoff DRC & LVS connectivity audit
- Foundry runset generators (Calibre SVRF/TVF, Assura RSF, PVS/Pegasus, KLayout CLI)
- DRC -> OA back-annotation (violation bbox -> overlapping OA instances & nets)
- Live Stage Verification Review Card generation with click-to-zoom coordinates
"""

import json
import os
import re
import secrets
import shutil
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from time import monotonic, sleep

from ..core.protocol import HarnessError
from ..driver import oa_netlist
from ..driver.bridge_adapter import call
from ..driver.oa_edit import parse_si_float
from . import verify_runner

_SKIP_DRC_LAYERS = re.compile(
    r"^(?:prboundary|boundary|text|label|logo|dummy|dum\d*|dm\d*.*|csr.*|srm|sealring.*|lmark|ref|border|outline)$",
    re.I,
)


def _extract_min_float(val) -> float | None:
    """Extract a baseline positive float rule value from scalar or nested OA constraint table."""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        f = float(val)
        return f if f > 0 else None
    if isinstance(val, list):
        # OA 2D spacing table looks like [[["width", "length"], 0.4], [[0.005, 0.005], 0.4, ...]]
        if len(val) >= 1 and isinstance(val[0], list) and len(val[0]) >= 2:
            head = val[0][1]
            if isinstance(head, (int, float)) and float(head) > 0:
                return float(head)
        nums = [float(x) for x in val if isinstance(x, (int, float)) and not isinstance(x, bool) and float(x) > 0]
        if nums:
            return min(nums)
    return None


def _extract_enclosure_pair(val) -> tuple[float, float] | None:
    """Return (min_enc, max_enc) from scalar or [e1, e2] OA extension/enclosure constraint."""
    if isinstance(val, (int, float)) and not isinstance(val, bool) and float(val) > 0:
        f = float(val)
        return (f, f)
    if isinstance(val, list):
        nums = [float(x) for x in val if isinstance(x, (int, float)) and not isinstance(x, bool) and float(x) >= 0]
        if len(nums) >= 2:
            return (min(nums[0], nums[1]), max(nums[0], nums[1]))
        if len(nums) == 1 and nums[0] > 0:
            return (nums[0], nums[0])
    return None


def parse_layermap(path: Path | None) -> dict[str, dict[str, tuple[int, int]]]:
    """Parse a Cadence Virtuoso .layermap file into {layer_name: {purpose: (gds_layer, gds_dt)}}."""
    mapping: dict[str, dict[str, tuple[int, int]]] = defaultdict(dict)
    if not path or not path.is_file():
        return {}
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        lname, purpose, gds_l, gds_dt = parts[0], parts[1], parts[2], parts[3]
        try:
            mapping[lname][purpose] = (int(gds_l), int(gds_dt))
        except ValueError:
            continue
    return dict(mapping)


def parse_tech_constraints(raw) -> dict:
    """Normalize vhTechConstraints(lib) output into geometric rules and via stack tuples."""
    if not isinstance(raw, list) or len(raw) < 3:
        return {"tech_lib": None, "min_width": {}, "min_spacing": {}, "min_area": {}, "min_enclosure": [], "vias": []}
    tech_lib, raw_rules, raw_vias = raw[0], raw[1] or [], raw[2] or []

    min_width: dict[str, float] = {}
    min_spacing: dict[str, float] = {}
    min_area: dict[str, float] = {}
    min_enclosure_map: dict[tuple[str, str], dict] = {}

    for row in raw_rules:
        if not isinstance(row, list) or len(row) < 3:
            continue
        def_name, layers, val = str(row[0]), row[1] or [], row[2]
        if not isinstance(layers, list) or not layers:
            continue
        l0 = str(layers[0])
        if _SKIP_DRC_LAYERS.match(l0):
            continue
        if def_name == "minWidth" and len(layers) == 1:
            f = _extract_min_float(val)
            if f is not None:
                min_width[l0] = min(min_width[l0], f) if l0 in min_width else f
        elif def_name in ("minSpacing", "viaSpacing") and len(layers) == 1:
            f = _extract_min_float(val)
            if f is not None:
                min_spacing[l0] = min(min_spacing[l0], f) if l0 in min_spacing else f
        elif def_name == "minArea" and len(layers) == 1:
            f = _extract_min_float(val)
            if f is not None:
                min_area[l0] = min(min_area[l0], f) if l0 in min_area else f
        elif def_name in ("minOppExtension", "minEnclosure", "minExtensionDistance") and len(layers) == 2:
            l1 = str(layers[1])
            if _SKIP_DRC_LAYERS.match(l1):
                continue
            pair = _extract_enclosure_pair(val)
            if pair is not None and (pair[0] > 0 or (def_name == "minOppExtension" and pair[1] > 0)):
                key = (l0, l1)
                cand = {"outer": l0, "inner": l1, "min_ext": pair[0], "opp_ext": pair[1], "def": def_name}
                prev = min_enclosure_map.get(key)
                # minOppExtension carries exact asymmetric (e_min, e_opp) semantics and supersedes generic minExtensionDistance
                if prev is None or (def_name == "minOppExtension" and prev.get("def") != "minOppExtension"):
                    min_enclosure_map[key] = cand

    min_enclosure = list(min_enclosure_map.values())

    vias = []
    for v in raw_vias:
        if isinstance(v, list) and len(v) >= 3:
            vias.append(
                {
                    "layer1": str(v[0]),
                    "layer2": str(v[1]),
                    "cut": str(v[2]),
                    "name": str(v[3]) if len(v) >= 4 else f"{v[1]}_{v[0]}",
                }
            )
    return {
        "tech_lib": str(tech_lib) if tech_lib else None,
        "min_width": min_width,
        "min_spacing": min_spacing,
        "min_area": min_area,
        "min_enclosure": min_enclosure,
        "vias": vias,
    }


def write_lyrdb(path: Path, top_cell: str, rules: list[dict]) -> Path:
    """Write a standard KLayout XML .lyrdb report database from normalized DRC rules."""
    root = ET.Element("report-database")
    ET.SubElement(root, "description").text = "Virtuoso Harness Pre-Signoff Geometric DRC (OA Techfile + KLayout)"
    ET.SubElement(root, "original-file").text = top_cell
    ET.SubElement(root, "generator").text = "virtuoso-harness-precheck"
    ET.SubElement(root, "top-cell").text = top_cell

    cats_el = ET.SubElement(root, "categories")
    for r in rules:
        cat = ET.SubElement(cats_el, "category")
        ET.SubElement(cat, "name").text = r["rule"]
        ET.SubElement(cat, "description").text = r.get("description") or r["rule"]

    cells_el = ET.SubElement(root, "cells")
    cell_el = ET.SubElement(cells_el, "cell")
    ET.SubElement(cell_el, "name").text = top_cell

    items_el = ET.SubElement(root, "items")
    for r in rules:
        for b in r.get("boxes") or []:
            if len(b) != 4:
                continue
            item = ET.SubElement(items_el, "item")
            ET.SubElement(item, "category").text = r["rule"]
            ET.SubElement(item, "cell").text = top_cell
            vals = ET.SubElement(item, "values")
            ET.SubElement(vals, "value").text = f"box: ({b[0]:.4f},{b[1]:.4f};{b[2]:.4f},{b[3]:.4f})"

    path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def _edge_pair_box_um(ep, dbu: float) -> list[float]:
    bb = ep.bbox()
    x0, y0, x1, y1 = bb.left * dbu, bb.bottom * dbu, bb.right * dbu, bb.top * dbu
    if abs(x1 - x0) < 1e-6:
        x0 -= 0.02
        x1 += 0.02
    if abs(y1 - y0) < 1e-6:
        y0 -= 0.02
        y1 += 0.02
    return [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


def _poly_box_um(poly, dbu: float) -> list[float]:
    bb = poly.bbox()
    return [round(bb.left * dbu, 4), round(bb.bottom * dbu, 4), round(bb.right * dbu, 4), round(bb.top * dbu, 4)]


def run_precheck_drc(
    gds_path: Path,
    top_cell: str,
    layermap_path: Path | None,
    tech_constraints: dict,
    run_dir: Path,
    *,
    layers_filter: list[str] | None = None,
    max_boxes_per_rule: int = 12,
    max_total_boxes: int = 40,
) -> dict:
    """Run PDK-agnostic geometric pre-signoff DRC using OA techfile rules + klayout.db.Region."""
    try:
        import klayout.db as db
    except ImportError as exc:
        raise HarnessError(
            "E_SIM",
            "klayout Python module is not installed in the daemon environment; cannot run pre-signoff DRC.",
        ) from exc

    lmap = parse_layermap(layermap_path)
    if not lmap:
        raise HarnessError("E_SIM", "No OA .layermap file available to map techfile rules to GDSII layers")

    layout = db.Layout()
    layout.read(str(gds_path))
    cell = layout.cell(top_cell) if top_cell else None
    if cell is None:
        tops = layout.top_cells()
        if not tops:
            raise HarnessError("E_SIM", f"GDS file has no top cell: {gds_path}")
        cell = tops[0]
        top_cell = cell.name
    dbu = float(layout.dbu or 0.001)

    # Index existing GDS layers
    gds_index: dict[tuple[int, int], int] = {}
    for idx in layout.layer_indexes():
        info = layout.get_info(idx)
        gds_index[(info.layer, info.datatype)] = idx

    # Build merged flattened Regions only for OA drawing layers present in the layout
    allowed = {x.strip() for x in (layers_filter or []) if x.strip()}
    regions: dict[str, object] = {}
    for lname, purposes in lmap.items():
        if _SKIP_DRC_LAYERS.match(lname):
            continue
        if allowed and lname not in allowed:
            continue
        pair = purposes.get("drawing")
        if not pair or pair not in gds_index:
            continue
        r = db.Region(cell.begin_shapes_rec(gds_index[pair]))
        if not r.is_empty():
            r.merge()
            regions[lname] = r

    cut_layers = {v["cut"] for v in tech_constraints.get("vias") or []}
    rule_results = []
    checks_run = 0

    # 1. Minimum Width checks
    for lname, min_w in sorted((tech_constraints.get("min_width") or {}).items()):
        reg = regions.get(lname)
        if reg is None:
            continue
        val_dbu = int(round(min_w / dbu))
        if val_dbu <= 0:
            continue
        checks_run += 1
        ep_res = reg.width_check(val_dbu)
        cnt = ep_res.count()
        if cnt > 0:
            boxes = [_edge_pair_box_um(ep, dbu) for ep in list(ep_res.each())[:max_boxes_per_rule]]
            rule_results.append(
                {
                    "rule": f"{lname}.minWidth",
                    "kind": "minWidth",
                    "layer": lname,
                    "limit_um": round(min_w, 4),
                    "description": f"{lname} minimum width >= {min_w:g} um",
                    "count": cnt,
                    "boxes": boxes,
                }
            )

    # 2. Minimum Spacing checks (single-layer)
    for lname, min_s in sorted((tech_constraints.get("min_spacing") or {}).items()):
        reg = regions.get(lname)
        if reg is None:
            continue
        val_dbu = int(round(min_s / dbu))
        if val_dbu <= 0:
            continue
        checks_run += 1
        ep_res = reg.space_check(val_dbu)
        cnt = ep_res.count()
        if cnt > 0:
            boxes = [_edge_pair_box_um(ep, dbu) for ep in list(ep_res.each())[:max_boxes_per_rule]]
            rule_results.append(
                {
                    "rule": f"{lname}.minSpacing",
                    "kind": "minSpacing",
                    "layer": lname,
                    "limit_um": round(min_s, 4),
                    "description": f"{lname} minimum spacing >= {min_s:g} um",
                    "count": cnt,
                    "boxes": boxes,
                }
            )

    # 3. Minimum Area checks
    for lname, min_a in sorted((tech_constraints.get("min_area") or {}).items()):
        reg = regions.get(lname)
        if reg is None or lname in cut_layers:
            continue
        min_a_dbu2 = int(round(min_a / (dbu * dbu)))
        if min_a_dbu2 <= 0:
            continue
        checks_run += 1
        bad = [p for p in reg.each() if p.area() < min_a_dbu2]
        if bad:
            boxes = [_poly_box_um(p, dbu) for p in bad[:max_boxes_per_rule]]
            rule_results.append(
                {
                    "rule": f"{lname}.minArea",
                    "kind": "minArea",
                    "layer": lname,
                    "limit_um2": round(min_a, 5),
                    "description": f"{lname} minimum area >= {min_a:g} um^2",
                    "count": len(bad),
                    "boxes": boxes,
                }
            )

    # 4. Metal/Layer Enclosure over Via/Cut checks (only when inner is a cut/via layer to avoid false positives)
    for enc in tech_constraints.get("min_enclosure") or []:
        outer_name = enc["outer"]
        inner_name = enc["inner"]
        min_ext = float(enc.get("min_ext") or 0.0)
        opp_ext = float(enc.get("opp_ext") or min_ext)
        enc_def = str(enc.get("def") or "minEnclosure")
        if inner_name not in cut_layers:
            continue
        outer_r = regions.get(outer_name)
        inner_r = regions.get(inner_name)
        if outer_r is None or inner_r is None:
            continue
        # Select full cut polygons overlapping this outer layer so hanging cuts are caught cleanly
        relevant_cuts = inner_r.overlapping(outer_r)
        if relevant_cuts.is_empty():
            continue
        min_dbu = int(round(min_ext / dbu))
        opp_dbu = int(round(opp_ext / dbu))
        if min_dbu <= 0 and opp_dbu <= 0:
            continue
        checks_run += 1
        outer_merged = outer_r.merged()
        outside = relevant_cuts - outer_merged
        boxes: list[list[float]] = []
        cnt = outside.count()
        for p in list(outside.each())[:max_boxes_per_rule]:
            boxes.append(_poly_box_um(p, dbu))

        if enc_def == "minOppExtension" and opp_dbu > min_dbu:
            # OA minOppExtension [e_min, e_opp]: all 4 sides >= e_min AND >=1 opposite pair >= e_opp
            if min_dbu > 0:
                ep_min = relevant_cuts.enclosed_check(outer_merged, min_dbu)
                cnt += ep_min.count()
                if len(boxes) < max_boxes_per_rule:
                    for ep in list(ep_min.each())[: max_boxes_per_rule - len(boxes)]:
                        boxes.append(_edge_pair_box_um(ep, dbu))
            fail_x = relevant_cuts.overlapping(relevant_cuts - outer_merged.sized(-opp_dbu, 0, 2))
            fail_y = relevant_cuts.overlapping(relevant_cuts - outer_merged.sized(0, -opp_dbu, 2))
            fail_opp = fail_x & fail_y
            cnt += fail_opp.count()
            if len(boxes) < max_boxes_per_rule:
                for p in list(fail_opp.each())[: max_boxes_per_rule - len(boxes)]:
                    boxes.append(_poly_box_um(p, dbu))
            desc = f"{outer_name} encloses {inner_name} >= {min_ext:g} um (opposite sides >= {opp_ext:g} um)"
        else:
            ep_res = relevant_cuts.enclosed_check(outer_merged, max(min_dbu, opp_dbu))
            cnt += ep_res.count()
            if len(boxes) < max_boxes_per_rule:
                for ep in list(ep_res.each())[: max_boxes_per_rule - len(boxes)]:
                    boxes.append(_edge_pair_box_um(ep, dbu))
            desc = f"{outer_name} encloses {inner_name} >= {max(min_ext, opp_ext):g} um"

        if cnt > 0:
            rule_results.append(
                {
                    "rule": f"{outer_name}.{inner_name}.minEnc",
                    "kind": "minEnclosure",
                    "layer": f"{outer_name}/{inner_name}",
                    "limit_um": round(max(min_ext, opp_ext), 4),
                    "description": desc,
                    "count": cnt,
                    "boxes": boxes,
                }
            )

    rule_results.sort(key=lambda r: (-r["count"], r["rule"]))
    total_violations = sum(r["count"] for r in rule_results)
    flat_boxes = []
    for r in rule_results:
        for b in r["boxes"]:
            if len(flat_boxes) < max_total_boxes:
                flat_boxes.append(b)

    run_dir.mkdir(parents=True, exist_ok=True)
    lyrdb_path = write_lyrdb(run_dir / "drc.lyrdb", top_cell, rule_results)
    json_path = run_dir / "drc.precheck.json"
    report_payload = {
        "engine": "precheck",
        "mode": "drc",
        "signoff_grade": "pre-signoff",
        "disclaimer": (
            "Pre-signoff geometric DRC derived from OA techfile foundry constraints + KLayout Region. "
            "Does NOT replace foundry Calibre/Assura/PVS signoff (density, antenna, latch-up, complex derived rules)."
        ),
        "tech_lib": tech_constraints.get("tech_lib"),
        "top_cell": top_cell,
        "layers_checked": sorted(regions.keys()),
        "checks_executed": checks_run,
        "clean": total_violations == 0,
        "total_violations": total_violations,
        "rules": rule_results[:30],
        "boxes": flat_boxes,
        "report_path": str(json_path),
        "lyrdb_path": str(lyrdb_path),
    }
    json_path.write_text(json.dumps(report_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return report_payload


def _normalize_pin_label(text: str) -> str:
    return text.strip()


def run_precheck_lvs(
    gds_path: Path,
    top_cell: str,
    layermap_path: Path | None,
    tech_constraints: dict,
    run_dir: Path,
    *,
    oa_schematic: dict | None = None,
    oa_layout_summary: dict | None = None,
    oa_layout_pins: list | None = None,
) -> dict:
    """Run PDK-agnostic pre-signoff connectivity (short/open) & OA schematic/layout parity check."""
    try:
        import klayout.db as db
    except ImportError as exc:
        raise HarnessError(
            "E_SIM",
            "klayout Python module is not installed in the daemon environment; cannot run pre-signoff LVS.",
        ) from exc

    lmap = parse_layermap(layermap_path)
    if not lmap:
        raise HarnessError("E_SIM", "No OA .layermap file available to map via stack to GDSII layers")

    layout = db.Layout()
    layout.read(str(gds_path))
    cell = layout.cell(top_cell) if top_cell else None
    if cell is None:
        tops = layout.top_cells()
        if not tops:
            raise HarnessError("E_SIM", f"GDS file has no top cell: {gds_path}")
        cell = tops[0]
        top_cell = cell.name
    dbu = float(layout.dbu or 0.001)

    gds_index: dict[tuple[int, int], int] = {}
    for idx in layout.layer_indexes():
        info = layout.get_info(idx)
        gds_index[(info.layer, info.datatype)] = idx

    # Identify conductive routing & via stack layers from OA techfile viaDefs.
    # Avoid connecting through active/OD/PO diffusion without transistor channel split (which would short S/D!).
    # Connect metal-to-metal through vias (e.g. M1-VIA1-M2-VIA2-M3...) so shorts/opens on routing fabric are exact!
    vias = tech_constraints.get("vias") or []
    # Heuristic: layers that appear as layer1 of a via whose cut is CO/CONT are FEOL (OD/PO);
    # keep all metal-to-metal vias (and M1 itself) in the routing fabric graph.
    feol_names = {"OD", "DIFF", "NDIFF", "PDIFF", "ACTIVE", "RX", "PO", "POLY", "PC", "NW", "PW", "SUB"}
    routing_vias = [
        v for v in vias if v["layer1"].upper() not in feol_names and v["layer2"].upper() not in feol_names
    ]
    routing_layers: set[str] = set()
    for v in routing_vias:
        routing_layers.add(v["layer1"])
        routing_layers.add(v["layer2"])
    # Also ensure M1 (layer2 of FEOL contact vias) is always included even for single-metal cells
    for v in vias:
        if v["layer1"].upper() in feol_names and v["layer2"].upper() not in feol_names:
            routing_layers.add(v["layer2"])

    l2n = db.LayoutToNetlist(db.RecursiveShapeIterator(layout, cell, list(layout.layer_indexes())))
    poly_layers: dict[str, object] = {}
    text_layers: dict[str, list] = defaultdict(list)

    for lname in sorted(routing_layers):
        purposes = lmap.get(lname) or {}
        draw_pair = purposes.get("drawing")
        if draw_pair and draw_pair in gds_index:
            pl = l2n.make_polygon_layer(gds_index[draw_pair], f"{lname}_draw")
            l2n.connect(pl, pl)
            poly_layers[lname] = pl
            # If the PDK maps pin shapes onto a separate GDS layer/datatype, connect them to drawing metal
            pin_pair = purposes.get("pin")
            if pin_pair and pin_pair != draw_pair and pin_pair in gds_index:
                pin_pl = l2n.make_polygon_layer(gds_index[pin_pair], f"{lname}_pin_poly")
                l2n.connect(pin_pl, pin_pl)
                l2n.connect(pl, pin_pl)
            # Attach text/pin labels on drawing, pin, label, net, text purposes of this metal layer
            for p_name in ("pin", "label", "text", "net", "drawing"):
                t_pair = purposes.get(p_name)
                if t_pair and t_pair in gds_index:
                    tl = l2n.make_text_layer(gds_index[t_pair], f"{lname}_{p_name}_txt")
                    text_layers[lname].append(tl)
                    l2n.connect(pl, tl)

    cut_poly_layers: dict[str, object] = {}
    connected_pairs = []
    for v in routing_vias:
        l1, l2, cut = v["layer1"], v["layer2"], v["cut"]
        if l1 not in poly_layers or l2 not in poly_layers:
            continue
        cut_pair = (lmap.get(cut) or {}).get("drawing")
        if not cut_pair or cut_pair not in gds_index:
            continue
        if cut not in cut_poly_layers:
            cut_poly_layers[cut] = l2n.make_polygon_layer(gds_index[cut_pair], f"{cut}_cut")
        l2n.connect(poly_layers[l1], cut_poly_layers[cut])
        l2n.connect(cut_poly_layers[cut], poly_layers[l2])
        connected_pairs.append(f"{l1}-{cut}-{l2}")

    # Extract connected routing nets
    l2n.extract_netlist()
    nl = l2n.netlist()

    shorts = []
    label_to_clusters: dict[str, list[dict]] = defaultdict(list)
    cluster_names: dict[int, dict[str, list[list[float]]]] = defaultdict(lambda: defaultdict(list))
    cluster_count = 0

    top_circuit = nl.circuit_by_name(top_cell) if nl else None
    if top_circuit is None and nl:
        circuits = list(nl.each_circuit())
        top_circuit = circuits[0] if circuits else None

    if top_circuit is not None:
        cluster_count = sum(1 for _ in top_circuit.each_net())

        # 1. Primary: probe OA layout pins, net-tagged shapes, and clean top-level labels directly on the L2N graph
        if oa_layout_pins:
            for item in oa_layout_pins:
                if not isinstance(item, list) or len(item) < 4:
                    continue
                net_name = _normalize_pin_label(str(item[0]))
                lyr_name = str(item[1])
                try:
                    x_um, y_um = float(item[2]), float(item[3])
                except (TypeError, ValueError):
                    continue
                if not net_name:
                    continue
                pt = db.DPoint(x_um, y_um)
                probed = None
                if lyr_name in poly_layers:
                    probed = l2n.probe_net(poly_layers[lyr_name], pt)
                if probed is None:
                    # Fallback for labels placed on generic `text` layer: probe routing layers top-down
                    for pl in poly_layers.values():
                        probed = l2n.probe_net(pl, pt)
                        if probed is not None:
                            break
                if probed is not None:
                    cid = int(probed.cluster_id)
                    cluster_names[cid][net_name].append(
                        [round(x_um - 0.15, 4), round(y_um - 0.15, 4), round(x_um + 0.15, 4), round(y_um + 0.15, 4)]
                    )

        # 2. Secondary fallback: GDS text labels attached on metal pin/label/net layers
        if not cluster_names:
            for net in top_circuit.each_net():
                cid = int(net.cluster_id)
                for lname, tlist in text_layers.items():
                    for tl in tlist:
                        shapes = l2n.shapes_of_net(net, tl, True)
                        for sh in shapes.each():
                            if sh.is_text():
                                txt = _normalize_pin_label(sh.text.string)
                                if not txt:
                                    continue
                                pt = sh.text.trans.disp
                                x_um, y_um = round(pt.x * dbu, 4), round(pt.y * dbu, 4)
                                cluster_names[cid][txt].append(
                                    [round(x_um - 0.15, 4), round(y_um - 0.15, 4), round(x_um + 0.15, 4), round(y_um + 0.15, 4)]
                                )

        for cid, names_on_cluster in sorted(cluster_names.items()):
            distinct = sorted(names_on_cluster.keys())
            if len(distinct) > 1:
                shorts.append(
                    {
                        "nets": distinct,
                        "bbox": names_on_cluster[distinct[0]][0],
                        "cluster_id": cid,
                    }
                )
            for nm in distinct:
                label_to_clusters[nm].append({"cluster_id": cid, "bbox": names_on_cluster[nm][0]})

    opens = []
    for nm, clusters in sorted(label_to_clusters.items()):
        if len(clusters) > 1:
            opens.append(
                {
                    "net": nm,
                    "island_count": len(clusters),
                    "boxes": [c["bbox"] for c in clusters[:8]],
                }
            )

    # Schematic vs. Layout parity audit (pins & device totals)
    parity = None
    if oa_schematic:
        schem_pins = sorted(set(oa_schematic.get("pins") or []))
        lay_labels = sorted(label_to_clusters.keys())
        lay_label_set = set(lay_labels)
        lay_label_ci = {x.lower() for x in lay_labels}
        missing_pins = [p for p in schem_pins if p not in lay_label_set and p.lower() not in lay_label_ci]

        # Compare device counts / aggregate W by master cell if OA layout summary was provided
        schem_cells = oa_schematic.get("cells") or {}
        top_sc = schem_cells.get(oa_schematic.get("cell"), {})
        schem_insts = top_sc.get("instances") or []
        schem_by_cell: dict[str, dict] = defaultdict(lambda: {"count": 0, "total_w_um": 0.0})
        for inst in schem_insts:
            master_cell = str(inst.get("master", "")).split("/")[-1]
            p = inst.get("params") or {}
            w = parse_si_float(p.get("w") or p.get("wf") or p.get("fw"))
            nf = parse_si_float(p.get("nf") or p.get("fingers") or "1") or 1.0
            m = parse_si_float(p.get("m") or p.get("simM") or "1") or 1.0
            schem_by_cell[master_cell]["count"] += 1
            if w is not None:
                # If w looks like per-finger width and nf>1, check if w is already total or per-finger
                schem_by_cell[master_cell]["total_w_um"] += round(w * 1e6 * nf * m, 4)

        lay_by_cell: dict[str, dict] = defaultdict(lambda: {"count": 0})
        if oa_layout_summary:
            for inst in oa_layout_summary.get("instances") or []:
                mc = str(inst.get("cell") or inst.get("master", "")).split("/")[-1]
                # Skip pure tap/via/subckt helpers unless present in schematic
                if mc in schem_by_cell:
                    lay_by_cell[mc]["count"] += 1

        device_parity = []
        for mc, sinfo in sorted(schem_by_cell.items()):
            lcnt = lay_by_cell.get(mc, {}).get("count", 0)
            device_parity.append(
                {
                    "master": mc,
                    "schematic_instances": sinfo["count"],
                    "layout_instances": lcnt,
                    "note": (
                        "split-finger/parallel"
                        if lcnt > sinfo["count"]
                        else ("missing" if lcnt == 0 and sinfo["count"] > 0 else "ok")
                    ),
                }
            )
        missing_device_types = [d["master"] for d in device_parity if d["note"] == "missing"]
        parity = {
            "schematic_pins": schem_pins,
            "layout_labeled_nets": lay_labels,
            "missing_pins_in_layout": missing_pins,
            "device_parity": device_parity,
            "missing_device_types": missing_device_types,
            "pin_parity_ok": len(missing_pins) == 0,
        }

    clean = (
        len(shorts) == 0
        and len(opens) == 0
        and (parity is None or (parity["pin_parity_ok"] and not parity["missing_device_types"]))
    )
    status = "PRECHECK_MATCH" if clean else "PRECHECK_MISMATCH"

    summary_lines = [
        f"STATUS: {status} (Pre-Signoff Connectivity & Parity Audit)",
        f"Routing fabric checked: {', '.join(sorted(poly_layers.keys())) or 'none'} "
        f"(vias: {', '.join(connected_pairs) or 'none'})",
        f"Extracted routing clusters: {cluster_count}, Labeled nets: {len(label_to_clusters)}",
        f"Shorts: {len(shorts)}, Opens/Split nets: {len(opens)}",
    ]
    for s in shorts[:10]:
        summary_lines.append(f"SHORT: {' <-> '.join(s['nets'])} at {s['bbox']}")
    for o in opens[:10]:
        summary_lines.append(f"OPEN: net '{o['net']}' split across {o['island_count']} islands at {o['boxes'][0]}")
    if parity:
        if parity["missing_pins_in_layout"]:
            summary_lines.append(f"MISSING PINS IN LAYOUT: {', '.join(parity['missing_pins_in_layout'])}")
        if parity["missing_device_types"]:
            summary_lines.append(f"MISSING DEVICE TYPES: {', '.join(parity['missing_device_types'])}")

    run_dir.mkdir(parents=True, exist_ok=True)
    rep_txt = run_dir / "lvs.report"
    rep_txt.write_text("\n".join(summary_lines) + "\n", encoding="utf-8")
    rep_json = run_dir / "lvs.precheck.json"

    boxes = [s["bbox"] for s in shorts[:15]] + [o["boxes"][0] for o in opens[:15] if o.get("boxes")]
    payload = {
        "engine": "precheck",
        "mode": "lvs",
        "signoff_grade": "pre-signoff",
        "disclaimer": (
            "Pre-signoff routing connectivity (short/open) and OA pin/device parity audit via KLayout LayoutToNetlist. "
            "Does NOT replace foundry Calibre/Assura/PVS device-extraction LVS signoff."
        ),
        "tech_lib": tech_constraints.get("tech_lib"),
        "top_cell": top_cell,
        "clean": clean,
        "status": status,
        "routing_layers": sorted(poly_layers.keys()),
        "via_connections": connected_pairs,
        "labeled_net_count": len(label_to_clusters),
        "short_count": len(shorts),
        "open_count": len(opens),
        "shorts": shorts[:20],
        "opens": opens[:20],
        "parity": parity,
        "boxes": boxes[:30],
        "summary_lines": summary_lines,
        "report_path": str(rep_txt),
        "json_path": str(rep_json),
    }
    rep_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def _symlink_deck_siblings(deck_path: Path, run_dir: Path) -> None:
    """Symlink sibling files/dirs next to the foundry deck so relative INCLUDE statements resolve."""
    parent = deck_path.parent
    if not parent.is_dir():
        return
    for entry in parent.iterdir():
        if entry.resolve() == deck_path.resolve():
            continue
        dst = run_dir / entry.name
        if dst.exists() or dst.is_symlink():
            continue
        try:
            dst.symlink_to(entry)
        except OSError:
            pass


def _patch_calibre_deck(
    deck_text: str,
    *,
    mode: str,
    gds_path: Path,
    top_cell: str,
    run_dir: Path,
    source_netlist: Path | None = None,
    defines: list[str] | None = None,
) -> tuple[str, bool]:
    """Patch placeholder IO directives in a Calibre SVRF or #!tvf deck for run-local execution."""
    lines = deck_text.splitlines()
    is_tvf = bool(lines and lines[0].strip().lower().startswith("#!tvf"))

    replacements: list[tuple[re.Pattern, str]] = [
        (re.compile(r"^(\s*LAYOUT\s+PATH\s+).*$", re.I), f'LAYOUT PATH "{gds_path}"'),
        (re.compile(r"^(\s*LAYOUT\s+PRIMARY\s+).*$", re.I), f'LAYOUT PRIMARY "{top_cell}"'),
        (re.compile(r"^(\s*LAYOUT\s+SYSTEM\s+).*$", re.I), "LAYOUT SYSTEM GDSII"),
    ]
    if mode == "drc":
        replacements.extend(
            [
                (
                    re.compile(r"^(\s*DRC\s+RESULTS\s+DATABASE\s+).*$", re.I),
                    f'DRC RESULTS DATABASE "{run_dir / "drc.results"}" ASCII',
                ),
                (
                    re.compile(r"^(\s*DRC\s+SUMMARY\s+REPORT\s+).*$", re.I),
                    f'DRC SUMMARY REPORT "{run_dir / "drc.summary"}"',
                ),
            ]
        )
    elif mode in ("lvs", "pex"):
        if source_netlist is not None:
            replacements.extend(
                [
                    (re.compile(r"^(\s*SOURCE\s+PATH\s+).*$", re.I), f'SOURCE PATH "{source_netlist}"'),
                    (re.compile(r"^(\s*SOURCE\s+PRIMARY\s+).*$", re.I), f'SOURCE PRIMARY "{top_cell}"'),
                    (re.compile(r"^(\s*SOURCE\s+SYSTEM\s+).*$", re.I), "SOURCE SYSTEM SPICE"),
                ]
            )
        replacements.append(
            (re.compile(r"^(\s*LVS\s+REPORT\s+)(?!MAXIMUM|OPTION).*$", re.I), f'LVS REPORT "{run_dir / "lvs.report"}"')
        )
        if mode == "pex":
            pex_out = run_dir / f"{top_cell}.pex.netlist"
            replacements.append(
                (
                    re.compile(r"^(\s*PEX\s+NETLIST\s+)(?!SIMPLE).*$", re.I),
                    f'PEX NETLIST "{pex_out}" HSPICE LAYOUTNAMES RCNAMED',
                )
            )

    matched_keys: set[int] = set()
    out_lines = []
    for line in lines:
        replaced = False
        for idx, (pat, repl) in enumerate(replacements):
            if pat.match(line):
                out_lines.append(repl)
                matched_keys.add(idx)
                replaced = True
                break
        if not replaced:
            out_lines.append(line)

    # Inject any directives that weren't already present in the deck
    missing = [repl for idx, (_, repl) in enumerate(replacements) if idx not in matched_keys]
    define_lines = []
    for d in defines or []:
        tok = d.strip()
        if not tok:
            continue
        if "=" in tok:
            k, v = tok.split("=", 1)
            define_lines.append(f"#DEFINE {k.strip()} {v.strip()}")
        else:
            define_lines.append(f"#DEFINE {tok}")

    header_inject = define_lines + missing
    if header_inject:
        if is_tvf:
            # Insert right after the first `tvf::VERBATIM {` block opener if present
            inserted = False
            for i, line in enumerate(out_lines):
                if "tvf::VERBATIM" in line and "{" in line:
                    out_lines = out_lines[: i + 1] + header_inject + out_lines[i + 1 :]
                    inserted = True
                    break
            if not inserted:
                out_lines = [out_lines[0], "tvf::VERBATIM {", *header_inject, "}", *out_lines[1:]]
        else:
            out_lines = header_inject + [""] + out_lines

    return "\n".join(out_lines) + "\n", is_tvf


def generate_foundry_runset(
    mode: str,
    engine: str,
    *,
    deck_path: Path,
    gds_path: Path,
    top_cell: str,
    run_dir: Path,
    source_netlist: Path | None = None,
    defines: list[str] | None = None,
    xcell: Path | None = None,
    extra_args: list[str] | None = None,
) -> dict:
    """Generate a reproducible runset + launcher script for Calibre, Assura, PVS/Pegasus, or KLayout CLI."""
    mode = mode.lower()
    engine = engine.lower()
    run_dir.mkdir(parents=True, exist_ok=True)
    if not deck_path.is_file():
        raise HarnessError("E_SIM", f"Rule deck file not found: {deck_path}")

    extra = " ".join(extra_args or [])
    if engine == "calibre":
        _symlink_deck_siblings(deck_path, run_dir)
        raw_text = deck_path.read_text(encoding="utf-8", errors="replace")
        patched, is_tvf = _patch_calibre_deck(
            raw_text,
            mode=mode,
            gds_path=gds_path,
            top_cell=top_cell,
            run_dir=run_dir,
            source_netlist=source_netlist,
            defines=defines,
        )
        runset_file = run_dir / f"calibre_{mode}.{'tvf' if is_tvf else 'svrf'}"
        runset_file.write_text(patched, encoding="utf-8")
        cal_bin = os.getenv(
            {"drc": "VH_DRC_CMD", "lvs": "VH_LVS_CMD", "pex": "VH_PEX_CMD"}[mode],
            shutil.which("calibre") or "calibre",
        )
        if mode == "drc":
            cmd_line = f'"{cal_bin}" -drc -hier -turbo "{runset_file}" {extra}'.strip()
        elif mode == "lvs":
            cmd_line = f'"{cal_bin}" -lvs -hier -turbo -spice "{run_dir / "layout.spi"}" "{runset_file}" {extra}'.strip()
        else:
            xcell_arg = f'-xcell "{xcell}" ' if xcell else ""
            cmd_line = (
                f'"{cal_bin}" -xrc -pdb -rcc -turbo {xcell_arg}"{runset_file}" {extra}\n'
                f'"{cal_bin}" -xrc -fmt -all "{runset_file}"'
            ).strip()
        script = run_dir / f"run_{mode}.sh"
        script.write_text(
            f"#!/usr/bin/env bash\nset -euo pipefail\ncd \"{run_dir}\"\n{cmd_line}\n",
            encoding="utf-8",
        )
        script.chmod(0o755)
        return {
            "engine": "calibre",
            "mode": mode,
            "signoff_grade": "foundry-signoff",
            "runset_path": str(runset_file),
            "script_path": str(script),
            "deck_is_tvf": is_tvf,
            "gds_path": str(gds_path),
            "source_netlist": str(source_netlist) if source_netlist else None,
        }

    if engine == "assura":
        rsf_lines = [
            "avParameters(",
            f'  ?inputLayout ( "gds2" "{gds_path}" )',
            f'  ?cellName "{top_cell}"',
            f'  ?rulesFile "{deck_path}"',
            f'  ?workingDirectory "{run_dir}"',
            f'  ?runName "{top_cell}_{mode}"',
            "  ?avrpt t",
            ")",
        ]
        if mode in ("lvs", "pex") and source_netlist is not None:
            rsf_lines.extend(
                [
                    "avCompareRules(",
                    f'  schematic( netlist( spice "{source_netlist}" ) )',
                    ")",
                ]
            )
        runset_file = run_dir / f"assura_{mode}.rsf"
        runset_file.write_text("\n".join(rsf_lines) + "\n", encoding="utf-8")
        assura_bin = shutil.which("assura") or "assura"
        script = run_dir / f"run_{mode}.sh"
        script.write_text(
            f'#!/usr/bin/env bash\nset -euo pipefail\ncd "{run_dir}"\n"{assura_bin}" "{runset_file}" {extra}\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
        return {
            "engine": "assura",
            "mode": mode,
            "signoff_grade": "foundry-signoff",
            "runset_path": str(runset_file),
            "script_path": str(script),
            "gds_path": str(gds_path),
            "source_netlist": str(source_netlist) if source_netlist else None,
        }

    if engine in ("pvs", "pegasus"):
        tool = shutil.which(engine) or engine
        flags = [f"-{mode}", "-gds", f'"{gds_path}"', "-top_cell", f'"{top_cell}"', "-run_dir", f'"{run_dir}"']
        if mode in ("lvs", "pex") and source_netlist is not None:
            flags.extend(["-source_cdl", f'"{source_netlist}"', "-source_top_cell", f'"{top_cell}"'])
        flags.append(f'"{deck_path}"')
        script = run_dir / f"run_{mode}.sh"
        script.write_text(
            f'#!/usr/bin/env bash\nset -euo pipefail\ncd "{run_dir}"\n"{tool}" {" ".join(flags)} {extra}\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
        return {
            "engine": engine,
            "mode": mode,
            "signoff_grade": "foundry-signoff",
            "runset_path": str(deck_path),
            "script_path": str(script),
            "gds_path": str(gds_path),
            "source_netlist": str(source_netlist) if source_netlist else None,
        }

    if engine == "klayout":
        kl_bin = shutil.which("klayout") or "klayout"
        rep_out = run_dir / ("drc.lyrdb" if mode == "drc" else "lvs.lvsdb")
        flags = [
            "-b",
            "-r",
            f'"{deck_path}"',
            "-rd",
            f'input="{gds_path}"',
            "-rd",
            f'top="{top_cell}"',
            "-rd",
            f'report="{rep_out}"',
        ]
        if mode == "lvs" and source_netlist is not None:
            flags.extend(["-rd", f'schematic="{source_netlist}"'])
        script = run_dir / f"run_{mode}.sh"
        script.write_text(
            f'#!/usr/bin/env bash\nset -euo pipefail\ncd "{run_dir}"\n"{kl_bin}" {" ".join(flags)} {extra}\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
        return {
            "engine": "klayout",
            "mode": mode,
            "signoff_grade": "klayout-deck",
            "runset_path": str(deck_path),
            "script_path": str(script),
            "gds_path": str(gds_path),
            "source_netlist": str(source_netlist) if source_netlist else None,
        }

    raise HarnessError("E_SIM", f"Unsupported verification engine: {engine!r}")


def annotate_drc_violations(
    bridge,
    lib: str,
    cell: str,
    view: str,
    drc_summary: dict,
    *,
    max_items: int = 25,
) -> list[dict]:
    """Back-annotate DRC violation boxes onto OA layout instances, nets, and layers via vhQueryRegion."""
    annotated = []
    seen_boxes: set[tuple[float, float, float, float]] = set()
    for rule in drc_summary.get("rules") or []:
        rname = rule.get("rule") or "DRC"
        rcount = int(rule.get("count") or 0)
        for box in rule.get("boxes") or []:
            if len(annotated) >= max_items:
                break
            if not isinstance(box, list) or len(box) != 4:
                continue
            key = tuple(round(float(v), 3) for v in box)
            if key in seen_boxes:
                continue
            seen_boxes.add(key)
            insts: list[str] = []
            nets: list[str] = []
            layers: list[str] = []
            try:
                pad = 0.25
                raw = call(
                    bridge,
                    "vhQueryRegion",
                    lib,
                    cell,
                    view,
                    round(key[0] - pad, 4),
                    round(key[1] - pad, 4),
                    round(key[2] + pad, 4),
                    round(key[3] + pad, 4),
                )
                if isinstance(raw, list) and len(raw) >= 3:
                    for item in raw[0] or []:
                        if isinstance(item, list) and item:
                            insts.append(f"{item[0]} ({item[1]})" if len(item) > 1 and item[1] else str(item[0]))
                        elif item:
                            insts.append(str(item))
                    nets = [str(n) for n in (raw[1] or []) if n]
                    layers = [str(l) for l in (raw[2] or []) if l]
            except Exception:
                pass
            annotated.append(
                {
                    "rule": rname,
                    "rule_total": rcount,
                    "bbox": list(key),
                    "insts": insts[:6],
                    "primary_inst": insts[0].split(" ", 1)[0] if insts else "",
                    "nets": nets[:6],
                    "layers": layers[:6],
                }
            )
    return annotated


def build_verify_review_card(
    result: dict,
    *,
    lib: str,
    cell: str,
    view: str,
    title: str | None = None,
) -> dict:
    """Build a Live Stage Review Card for DRC, LVS, or PEX with clickable zoom-to-violation rows."""
    mode = str(result.get("mode") or "drc").upper()
    engine = str(result.get("engine") or "precheck")
    grade = str(result.get("signoff_grade") or "pre-signoff")
    is_foundry = grade == "foundry-signoff"
    grade_label = "FOUNDRY SIGNOFF" if is_foundry else "PRE-SIGNOFF (Techfile + KLayout)"

    report = result.get("report") or {}
    clean = report.get("clean")
    overall = "pass" if clean is True else ("fail" if clean is False else "info")
    if not is_foundry and overall == "pass":
        # Clearly indicate pre-signoff pass with a note, keeping pass pill for clean precheck
        pass

    specs = [
        {
            "name": "Mode / Engine",
            "target": grade_label,
            "measured": f"{mode} · {engine}",
            "margin": "",
            "status": "info",
        }
    ]
    tables = []
    notes = []
    if not is_foundry:
        notes.append(
            report.get("disclaimer")
            or "Pre-signoff check only (OA techfile + KLayout). Run Calibre/Assura/PVS for foundry tapeout signoff."
        )

    if mode == "DRC":
        total_v = report.get("total_violations")
        rules = report.get("rules") or []
        specs.append(
            {
                "name": "Total DRC Violations",
                "target": "== 0",
                "measured": str(total_v) if total_v is not None else "N/A",
                "margin": "CLEAN" if total_v == 0 else f"{len(rules)} rule(s)",
                "status": "pass" if total_v == 0 else ("fail" if total_v else "info"),
            }
        )
        if report.get("checks_executed") is not None:
            specs.append(
                {
                    "name": "Techfile Checks",
                    "target": f"{len(report.get('layers_checked') or [])} layer(s)",
                    "measured": str(report["checks_executed"]),
                    "margin": report.get("tech_lib") or "",
                    "status": "info",
                }
            )
        annotated = result.get("annotated_violations") or []
        if annotated:
            tables.append(
                {
                    "title": f"DRC Violations with OA Back-Annotation ({len(annotated)} shown)",
                    "columns": ["Rule", "Count", "Hit Instances", "Hit Nets", "Location (µm)"],
                    "focus_column": 0,
                    "rows": [
                        {
                            "cells": [
                                item["rule"],
                                str(item["rule_total"]),
                                ", ".join(item["insts"]) or "—",
                                ", ".join(item["nets"]) or "—",
                                f"[{item['bbox'][0]:.2f}, {item['bbox'][1]:.2f}, {item['bbox'][2]:.2f}, {item['bbox'][3]:.2f}]",
                            ],
                            "status": "fail",
                            "focus_bbox": item["bbox"],
                            "focus_inst": item.get("primary_inst") or "",
                        }
                        for item in annotated
                    ],
                }
            )
        elif rules:
            tables.append(
                {
                    "title": f"DRC Rule Summary ({len(rules)} rule(s))",
                    "columns": ["Rule", "Violations", "Sample Location (µm)"],
                    "focus_column": 0,
                    "rows": [
                        {
                            "cells": [
                                r["rule"],
                                str(r["count"]),
                                (
                                    f"[{r['boxes'][0][0]:.2f}, {r['boxes'][0][1]:.2f}, "
                                    f"{r['boxes'][0][2]:.2f}, {r['boxes'][0][3]:.2f}]"
                                    if r.get("boxes")
                                    else "—"
                                ),
                            ],
                            "status": "fail",
                            **({"focus_bbox": r["boxes"][0]} if r.get("boxes") else {}),
                        }
                        for r in rules[:25]
                    ],
                }
            )

    elif mode == "LVS":
        st_txt = report.get("status") or ("MATCH" if clean else "MISMATCH")
        specs.append(
            {
                "name": "LVS Status",
                "target": "MATCH",
                "measured": str(st_txt),
                "margin": "",
                "status": "pass" if clean else "fail",
            }
        )
        if "short_count" in report:
            specs.append(
                {
                    "name": "Shorts / Opens",
                    "target": "0 / 0",
                    "measured": f"{report['short_count']} / {report['open_count']}",
                    "margin": f"{report.get('labeled_net_count', 0)} labeled net(s)",
                    "status": "pass" if (report["short_count"] == 0 and report["open_count"] == 0) else "fail",
                }
            )
        diag_rows = []
        for s in report.get("shorts") or []:
            diag_rows.append(
                {
                    "cells": [
                        "SHORT",
                        " <-> ".join(s["nets"]),
                        f"[{s['bbox'][0]:.2f}, {s['bbox'][1]:.2f}]",
                    ],
                    "status": "fail",
                    "focus_bbox": s["bbox"],
                }
            )
        for o in report.get("opens") or []:
            b = (o.get("boxes") or [None])[0]
            diag_rows.append(
                {
                    "cells": [
                        "OPEN",
                        f"{o['net']} ({o['island_count']} islands)",
                        f"[{b[0]:.2f}, {b[1]:.2f}]" if b else "—",
                    ],
                    "status": "fail",
                    **({"focus_bbox": b} if b else {}),
                }
            )
        if diag_rows:
            tables.append(
                {
                    "title": "Connectivity Issues (Click to Zoom in Virtuoso)",
                    "columns": ["Type", "Nets / Detail", "Location (µm)"],
                    "focus_column": 0,
                    "rows": diag_rows[:25],
                }
            )
        parity = report.get("parity") or {}
        if parity.get("device_parity"):
            tables.append(
                {
                    "title": "OA Schematic vs. Layout Device Parity",
                    "columns": ["Master Cell", "Schematic Insts", "Layout Insts", "Status"],
                    "rows": [
                        {
                            "cells": [
                                d["master"],
                                str(d["schematic_instances"]),
                                str(d["layout_instances"]),
                                d["note"].upper(),
                            ],
                            "status": "fail" if d["note"] == "missing" else "pass",
                        }
                        for d in parity["device_parity"]
                    ],
                }
            )
        if parity.get("missing_pins_in_layout"):
            notes.append(f"Missing pins in layout labels: {', '.join(parity['missing_pins_in_layout'])}")

    elif mode == "PEX":
        specs.append(
            {
                "name": "Parasitic R / C",
                "target": "Extracted",
                "measured": f"{report.get('parasitic_r_count', 0)} R / {report.get('parasitic_c_count', 0)} C",
                "margin": report.get("format") or "",
                "status": "pass" if report.get("netlist_path") else "warn",
            }
        )

    if result.get("generate_only"):
        overall = "info"
        notes.append(f"Runset generated at {result.get('runset', {}).get('runset_path')} (not executed).")

    summary_text = (
        f"{lib}/{cell}/{view} · {mode} ({engine}, {grade_label})"
        + (f" · {report.get('total_violations')} violation(s)" if mode == "DRC" and report.get("total_violations") is not None else "")
        + (f" · {report.get('status')}" if mode == "LVS" and report.get("status") else "")
    )
    return {
        "title": title or f"{mode} Verification — {cell}",
        "subtitle": f"{lib}/{cell}/{view} · {grade_label}",
        "status": overall,
        "summary": summary_text,
        "specs": specs,
        "tables": tables,
        "notes": notes,
        "focus_lib": lib,
        "focus_cell": cell,
        "focus_view": view,
    }


def _detect_foundry_engine(mode: str) -> str | None:
    env_key = {"drc": "VH_DRC_CMD", "lvs": "VH_LVS_CMD", "pex": "VH_PEX_CMD"}[mode]
    if os.getenv(env_key):
        val = os.getenv(env_key, "").lower()
        for name in ("calibre", "assura", "pegasus", "pvs", "klayout"):
            if name in val:
                return name
        return "calibre"
    order = (
        ("calibre", "pegasus", "pvs", "assura", "klayout")
        if mode in ("drc", "lvs")
        else ("calibre", "quantus", "qrc", "assura")
    )
    for name in order:
        if shutil.which(name):
            return name
    return None


def run_verify(
    bridge,
    layouts,
    jobs,
    work_dir: Path,
    state_dir: Path,
    *,
    lib: str,
    cell: str,
    view: str = "layout",
    schem_view: str = "schematic",
    mode: str = "drc",
    engine: str = "auto",
    deck: str | None = None,
    defines: list[str] | None = None,
    layers: list[str] | None = None,
    xcell: str | None = None,
    generate_only: bool = False,
    wait: bool = True,
    timeout: float = 300.0,
    out_card: Path | None = None,
) -> dict:
    """Orchestrate a complete DRC, LVS, or PEX verification run from OA layout/schematic."""
    mode = (mode or "drc").lower()
    if mode not in ("drc", "lvs", "pex"):
        raise HarnessError("E_SIM", f"Unsupported verify mode: {mode!r} (expected drc, lvs, or pex)")
    requested = (engine or "auto").lower()
    if requested not in ("auto", "calibre", "assura", "pvs", "pegasus", "klayout", "precheck"):
        raise HarnessError("E_SIM", f"Unsupported verify engine: {engine!r}")

    # Resolve run directory under active project/state
    run_tag = f"{mode}_{re.sub(r'[^A-Za-z0-9_.-]+', '_', cell)}_{secrets.token_hex(4)}"
    run_dir = state_dir / "verify" / run_tag
    run_dir.mkdir(parents=True, exist_ok=True)

    # 1. Export real GDSII from OA layout via LayoutCache (reusing strmout + PDK layermap)
    source_path, cds_path, default_map = call(bridge, "vhLayoutSource", [lib, cell, view])
    layermap_path = layouts._file(os.getenv("VH_LAYER_MAP") or default_map)
    key = ((lib, cell, view), (Path(source_path), Path(cds_path), layermap_path))
    entry = layouts.entries.get(key)
    if entry is None or not entry.current():
        from . import streamout

        entry = streamout._export(bridge, layouts.state, (lib, cell, view), Path(source_path), Path(cds_path), layermap_path)
        layouts.entries[key] = entry
    gds_dst = run_dir / f"{cell}.gds"
    shutil.copy2(entry.gds, gds_dst)

    # 2. Export SPICE/CDL source netlist from OA schematic when running LVS or PEX
    oa_schem = None
    source_netlist_path = None
    if mode in ("lvs", "pex"):
        try:
            source_netlist_path = run_dir / f"{cell}.cdl"
            oa_schem = oa_netlist.export_netlist(
                bridge,
                lib,
                cell,
                schem_view,
                subckt=True,
                netlist_format="spice",
                out_path=source_netlist_path,
            )
        except HarnessError:
            source_netlist_path = None
            oa_schem = None

    # 3. Choose verification engine
    deck_path = (work_dir / Path(deck).expanduser()).resolve() if deck else None
    selected = requested
    if selected == "auto":
        detected = _detect_foundry_engine(mode)
        if deck_path and detected:
            selected = detected
        elif deck_path and generate_only:
            # Infer engine from deck filename/content
            dlow = deck_path.name.lower()
            selected = "assura" if "assura" in dlow else ("klayout" if dlow.endswith(".lydrc") else "calibre")
        elif mode in ("drc", "lvs"):
            selected = "precheck"
        else:
            raise HarnessError(
                "E_SIM",
                "PEX requires a foundry extractor (calibre/quantus/qrc/assura) and --deck, or pass --generate-only with --engine calibre --deck <path>.",
            )

    # 4A. Built-in OA Techfile + KLayout Pre-Signoff Engine
    if selected == "precheck":
        if mode == "pex":
            raise HarnessError("E_SIM", "Pre-signoff engine supports DRC and LVS; PEX requires a foundry extractor.")
        raw_tc = call(bridge, "vhTechConstraints", lib)
        tc = parse_tech_constraints(raw_tc)
        if mode == "drc":
            report = run_precheck_drc(
                gds_dst,
                entry.top,
                layermap_path,
                tc,
                run_dir,
                layers_filter=layers,
            )
            annotated = annotate_drc_violations(bridge, lib, cell, view, report)
            res = {
                "mode": mode,
                "engine": "precheck",
                "signoff_grade": "pre-signoff",
                "lib": lib,
                "cell": cell,
                "view": view,
                "run_dir": str(run_dir),
                "gds_path": str(gds_dst),
                "layermap_path": str(layermap_path) if layermap_path else None,
                "report": report,
                "annotated_violations": annotated,
                "drc_report_path": report.get("report_path"),
            }
        else:
            # Also pull OA layout instance summary and pins/labels for connectivity & device parity
            oa_lay = None
            try:
                raw_lay = call(bridge, "vhCell", lib, cell, view, False)
                if isinstance(raw_lay, list) and len(raw_lay) >= 1:
                    oa_lay = {
                        "instances": [
                            {"name": r[0], "lib": r[1], "cell": r[2], "view": r[3]}
                            for r in (raw_lay[0] or [])
                            if isinstance(r, list) and len(r) >= 4
                        ]
                    }
            except Exception:
                oa_lay = None
            oa_pins = None
            try:
                oa_pins = call(bridge, "vhLayoutPins", lib, cell, view)
            except Exception:
                oa_pins = None
            report = run_precheck_lvs(
                gds_dst,
                entry.top,
                layermap_path,
                tc,
                run_dir,
                oa_schematic=oa_schem,
                oa_layout_summary=oa_lay,
                oa_layout_pins=oa_pins,
            )
            res = {
                "mode": mode,
                "engine": "precheck",
                "signoff_grade": "pre-signoff",
                "lib": lib,
                "cell": cell,
                "view": view,
                "schem_view": schem_view,
                "run_dir": str(run_dir),
                "gds_path": str(gds_dst),
                "source_netlist_path": str(source_netlist_path) if source_netlist_path else None,
                "report": report,
            }
        card = build_verify_review_card(res, lib=lib, cell=cell, view=view)
        res["card"] = card
        if out_card is not None:
            out_card.parent.mkdir(parents=True, exist_ok=True)
            out_card.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
            res["card_path"] = str(out_card)
        return res

    # 4B. Foundry Engine (Calibre / Assura / PVS / Pegasus / KLayout CLI)
    if deck_path is None:
        raise HarnessError("E_SIM", f"Engine '{selected}' requires --deck <rule_deck_path>")
    xcell_path = (work_dir / Path(xcell).expanduser()).resolve() if xcell else None
    runset = generate_foundry_runset(
        mode,
        selected,
        deck_path=deck_path,
        gds_path=gds_dst,
        top_cell=entry.top,
        run_dir=run_dir,
        source_netlist=source_netlist_path,
        defines=defines,
        xcell=xcell_path,
    )
    if generate_only:
        res = {
            "mode": mode,
            "engine": selected,
            "signoff_grade": runset["signoff_grade"],
            "generate_only": True,
            "lib": lib,
            "cell": cell,
            "view": view,
            "run_dir": str(run_dir),
            "runset": runset,
            "report": {},
        }
        card = build_verify_review_card(res, lib=lib, cell=cell, view=view)
        res["card"] = card
        if out_card is not None:
            out_card.parent.mkdir(parents=True, exist_ok=True)
            out_card.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
            res["card_path"] = str(out_card)
        return res

    # Submit the generated site script through JobQueue
    submitted = jobs.submit(runset["script_path"], detach=True, args=(), engine=mode)
    run_id = submitted["run_id"]
    if not wait:
        return {
            "mode": mode,
            "engine": selected,
            "signoff_grade": runset["signoff_grade"],
            "waited": False,
            "run_id": run_id,
            "run_dir": str(run_dir),
            "runset": runset,
        }

    deadline = monotonic() + max(5.0, float(timeout))
    st = jobs.status(run_id)
    while st["state"] in ("queued", "running") and monotonic() < deadline:
        sleep(0.4)
        st = jobs.status(run_id)

    job_dir = jobs.root / run_id
    # Foundry script writes reports inside run_dir (cwd of run.sh); check both run_dir and job_dir
    report = verify_runner.summarize(mode, run_dir, job_dir / "run.log") or st.get("verification") or {}
    annotated = (
        annotate_drc_violations(bridge, lib, cell, view, report)
        if mode == "drc" and report.get("rules")
        else []
    )
    res = {
        "mode": mode,
        "engine": selected,
        "signoff_grade": runset["signoff_grade"],
        "waited": True,
        "run_id": run_id,
        "job_state": st["state"],
        "error": st.get("diagnostic") or st.get("error"),
        "lib": lib,
        "cell": cell,
        "view": view,
        "run_dir": str(run_dir),
        "runset": runset,
        "report": report,
        "annotated_violations": annotated,
        "drc_report_path": report.get("report_path") if mode == "drc" else None,
    }
    card = build_verify_review_card(res, lib=lib, cell=cell, view=view)
    res["card"] = card
    if out_card is not None:
        out_card.parent.mkdir(parents=True, exist_ok=True)
        out_card.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
        res["card_path"] = str(out_card)
    return res
