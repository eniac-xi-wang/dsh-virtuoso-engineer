"""Native OA Schematic -> Spectre netlist exporter and OA-vs-Spectre consistency auditor."""

import hashlib
import json
import re
from pathlib import Path

from ..core.protocol import HarnessError
from .bridge_adapter import call
from .oa_edit import values_equivalent

_CORE_PARAMS = frozenset({"w", "l", "r", "c", "nf", "m", "vdc", "idc", "ac", "mag", "phase", "dc", "val0", "val1"})
_SKIP_CELLS = frozenset({"noConn", "gnd", "vdd", "vss", "iopin", "ipin", "opin"})
_EMPTY_STRS = {"", "nil", "none", "null"}
_TB_SOURCE_MODELS = frozenset(
    {
        "vsource",
        "isource",
        "vdc",
        "vac",
        "vpulse",
        "vsin",
        "vpwl",
        "vexp",
        "idc",
        "ipulse",
        "isin",
        "ipwl",
        "port",
        "iprobe",
        "balun",
        "ideal_balun",
        "vcvs",
        "vccs",
        "ccvs",
        "cccs",
        "switch",
        "relay",
        "xfmr",
        "mind",
        "tline",
        "mtline",
        "nport",
    }
)
_TB_PASSIVE_MODELS = frozenset({"capacitor", "cap", "c", "resistor", "res", "r", "inductor", "ind", "l"})
_IMPLICIT_ONE_PARAMS = frozenset({"m", "nf", "fingers", "simm", "mult"})
_DERIVED_OMITTABLE_PARAMS = frozenset(
    {
        "ad",
        "as",
        "pd",
        "ps",
        "nrd",
        "nrs",
        "sa",
        "sb",
        "sd",
        "sca",
        "scb",
        "scc",
        "sc",
        "ab",
        "ls",
        "ld",
        "geo",
        "rgeo",
        "minr",
        "delvto",
        "mulu0",
        "dtemp",
        "trise",
    }
)


def _clean_net(name: str | None, fallback: str, *, local_pins: set[str] | None = None) -> str:
    if not name:
        return fallback
    clean = name.strip()
    if local_pins and clean in local_pins:
        return clean
    if clean.lower() == "gnd!":
        return "0"
    return clean


def _normalize_cell_record(raw) -> dict:
    lib, cell, view, terms, nets, insts = raw
    parsed_insts = []
    for row in insts or []:
        iname, ilib, icell, iview, is_sub, it_pairs, sim_info, cdf_rows, prop_rows = row
        si_dict = None
        if sim_info:
            comp, t_order, i_params, p_map, other_params = sim_info
            si_dict = {
                "component_name": comp,
                "term_order": list(t_order or []),
                "inst_parameters": list(i_params or []),
                "prop_mapping": {k: v for k, v in (p_map or []) if k and v},
                "other_parameters": list(other_params or []),
            }
        cdf_map = {}
        cdf_defaults = {}
        for pname, pval, pdef in cdf_rows or []:
            cdf_map[str(pname)] = pval
            cdf_defaults[str(pname)] = pdef
        prop_map = {str(pname): pval for pname, pval in (prop_rows or [])}
        parsed_insts.append(
            {
                "name": str(iname),
                "lib": str(ilib),
                "cell": str(icell),
                "view": str(iview),
                "is_subckt": bool(is_sub),
                "terminals": {str(tn): (str(nn) if nn else None) for tn, nn in (it_pairs or [])},
                "sim_info": si_dict,
                "cdf": cdf_map,
                "cdf_defaults": cdf_defaults,
                "props": prop_map,
            }
        )
    return {
        "lib": str(lib),
        "cell": str(cell),
        "view": str(view),
        "terminals": [
            {"name": str(t[0]), "direction": str(t[1] or ""), "net": str(t[2] or t[0])}
            for t in (terms or [])
        ],
        "nets": [
            {"name": str(n[0]), "sig_type": str(n[1] or ""), "global": bool(n[2])}
            for n in (nets or [])
        ],
        "instances": parsed_insts,
    }


def _resolve_model(inst: dict) -> str:
    if inst["is_subckt"]:
        return inst["cell"]
    si = inst.get("sim_info") or {}
    comp = si.get("component_name")
    if comp and str(comp).lower() not in _EMPTY_STRS:
        return str(comp)
    for key in si.get("other_parameters") or ("model",):
        val = inst["cdf"].get(key) or inst["props"].get(key)
        if val is not None and str(val).strip() and str(val).strip().lower() not in _EMPTY_STRS:
            return str(val).strip()
    val = inst["cdf"].get("model") or inst["props"].get("model")
    if val is not None and str(val).strip() and str(val).strip().lower() not in _EMPTY_STRS:
        return str(val).strip()
    return inst["cell"]


def _resolve_nodes(
    inst: dict, subckt_terms: dict[str, list[str]], *, local_pins: set[str] | None = None
) -> list[str]:
    terms = inst["terminals"]
    terms_ci = {k.lower(): v for k, v in terms.items()}
    if inst["is_subckt"]:
        order = subckt_terms.get(f"{inst['lib']}/{inst['cell']}", sorted(terms.keys()))
    else:
        si = inst.get("sim_info") or {}
        order = si.get("term_order") or sorted(terms.keys())
    nodes = []
    for tname in order:
        net = terms.get(tname)
        if net is None:
            net = terms_ci.get(str(tname).lower())
        nodes.append(_clean_net(net, f"nc_{inst['name']}_{tname}", local_pins=local_pins))
    return nodes


def _resolve_params(inst: dict) -> dict[str, str]:
    if inst["is_subckt"]:
        # Pass non-default scalar CDF/OA params on hierarchical instances if any exist.
        out = {}
        for k, v in sorted(inst["cdf"].items()):
            if v is None or str(v).strip().lower() in _EMPTY_STRS:
                continue
            if v == inst["cdf_defaults"].get(k):
                continue
            out[k] = str(v).strip()
        return out

    si = inst.get("sim_info") or {}
    inst_params = si.get("inst_parameters") or []
    prop_map = si.get("prop_mapping") or {}
    cdf = inst["cdf"]
    cdf_def = inst["cdf_defaults"]
    props = inst["props"]

    resolved = {}
    candidates = list(inst_params) if inst_params else sorted(set(cdf) | set(props))
    for sp_name in candidates:
        if sp_name in ("model",):
            continue
        mapped = prop_map.get(sp_name)
        val = None
        default = None
        if mapped and mapped in cdf and str(cdf[mapped]).strip().lower() not in _EMPTY_STRS:
            val = cdf[mapped]
            default = cdf_def.get(mapped)
        elif sp_name in cdf and str(cdf[sp_name]).strip().lower() not in _EMPTY_STRS:
            val = cdf[sp_name]
            default = cdf_def.get(sp_name)
        elif mapped and mapped in props and str(props[mapped]).strip().lower() not in _EMPTY_STRS:
            val = props[mapped]
        elif sp_name in props and str(props[sp_name]).strip().lower() not in _EMPTY_STRS:
            val = props[sp_name]
        if val is None:
            continue
        sval = str(val).strip()
        if not sval or sval.lower() in _EMPTY_STRS:
            continue
        # Skip noisy default parameters unless they are core electrical parameters
        if sp_name not in _CORE_PARAMS and default is not None and values_equivalent(sval, default):
            continue
        resolved[sp_name] = sval
    return resolved


def _fmt_spectre_val(val: str) -> str:
    if re.search(r"\s", val) and not (val.startswith('"') and val.endswith('"')):
        return f'"{val}"'
    return val


def _topo_order(cells_by_key: dict[str, dict], top_key: str) -> list[str]:
    visited = set()
    order = []

    def dfs(key: str):
        if key in visited or key not in cells_by_key:
            return
        visited.add(key)
        cell = cells_by_key[key]
        for inst in cell["instances"]:
            if inst["is_subckt"]:
                child_key = f"{inst['lib']}/{inst['cell']}/schematic"
                dfs(child_key)
        order.append(key)

    dfs(top_key)
    for k in sorted(cells_by_key):
        dfs(k)
    return order


def format_spectre_netlist(raw_export, *, subckt: bool = True) -> dict:
    """Convert raw vhExportNetlistData output into Spectre netlist text + canonical metadata."""
    top_lib, top_cell, top_view, raw_cells = raw_export
    cells_by_key = {}
    for item in raw_cells or []:
        rec = _normalize_cell_record(item)
        cells_by_key[f"{rec['lib']}/{rec['cell']}/{rec['view']}"] = rec

    top_key = f"{top_lib}/{top_cell}/{top_view}"
    if top_key not in cells_by_key:
        raise HarnessError("E_SANDBOX", f"Missing top cell {top_key} in netlist export")

    subckt_terms = {
        f"{rec['lib']}/{rec['cell']}": [t["name"] for t in rec["terminals"]]
        for rec in cells_by_key.values()
    }
    ordered_keys = _topo_order(cells_by_key, top_key)

    lines = [
        "// Generated natively from Cadence Virtuoso OA schematic by Virtuoso Harness",
        f"// Source: {top_lib}/{top_cell}/{top_view}",
        "simulator lang=spectre",
        "",
    ]

    canonical_cells = {}
    total_instances = 0

    for key in ordered_keys:
        rec = cells_by_key[key]
        is_top = key == top_key
        emit_as_subckt = (not is_top) or subckt
        raw_pins = [(t["net"] or t["name"]).strip() for t in rec["terminals"]]
        local_pins = {p for p in raw_pins if p and p != "0"} if emit_as_subckt else set()
        pin_names = [
            ("vss_gnd" if p == "0" else _clean_net(p, t["name"], local_pins=local_pins))
            for p, t in zip(raw_pins, rec["terminals"])
        ]
        inst_entries = []

        if emit_as_subckt:
            pin_clause = f" ({' '.join(pin_names)})" if pin_names else ""
            lines.append(f"subckt {rec['cell']}{pin_clause}")

        for inst in sorted(rec["instances"], key=lambda x: x["name"]):
            if inst["lib"] in ("basic",) and inst["cell"] in _SKIP_CELLS:
                continue
            if inst["lib"] == "analogLib" and inst["cell"] in _SKIP_CELLS:
                continue
            model = _resolve_model(inst)
            nodes = _resolve_nodes(inst, subckt_terms, local_pins=local_pins)
            params = _resolve_params(inst)
            inst_entries.append(
                {
                    "name": inst["name"],
                    "master": f"{inst['lib']}/{inst['cell']}",
                    "model": model,
                    "nodes": nodes,
                    "params": params,
                    "is_subckt": inst["is_subckt"],
                }
            )
            total_instances += 1
            node_str = f"({' '.join(nodes)})" if nodes else "()"
            param_str = " ".join(f"{k}={_fmt_spectre_val(v)}" for k, v in params.items())
            prefix = "    " if emit_as_subckt else ""
            line = f"{prefix}{inst['name']} {node_str} {model}" + (f" {param_str}" if param_str else "")
            lines.append(line)

        if emit_as_subckt:
            lines.append(f"ends {rec['cell']}")
            lines.append("")

        canonical_cells[rec["cell"]] = {
            "lib": rec["lib"],
            "view": rec["view"],
            "pins": pin_names,
            "instances": inst_entries,
        }

    oa_hash = hashlib.sha256(
        json.dumps(canonical_cells, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]
    lines.insert(2, f"// OA Fingerprint: {oa_hash}")
    netlist_text = "\n".join(lines).rstrip() + "\n"
    top_rec = canonical_cells[top_cell]

    return {
        "lib": top_lib,
        "cell": top_cell,
        "view": top_view,
        "subckt": subckt,
        "oa_hash": oa_hash,
        "cell_count": len(ordered_keys),
        "instance_count": total_instances,
        "pins": top_rec["pins"],
        "cells": canonical_cells,
        "netlist": netlist_text,
    }


def _parse_spectre_instances(text: str, target_subckt: str | None = None) -> dict[str, dict]:
    """Parse Spectre netlist instances (top-level or inside target_subckt) for parity audit."""
    logical_lines = []
    buf = ""
    for raw_line in text.splitlines():
        # Strip inline // comments
        line = re.sub(r"//.*$", "", raw_line).strip()
        if not line or line.startswith("*"):
            continue
        if line.startswith("+") and logical_lines:
            logical_lines[-1] = f"{logical_lines[-1]} {line[1:].strip()}"
            continue
        if buf:
            line = f"{buf} {line}"
            buf = ""
        if line.endswith("\\"):
            buf = line[:-1].rstrip()
            continue
        logical_lines.append(line)
    if buf:
        logical_lines.append(buf)

    skip_keywords = {
        "simulator",
        "include",
        "ahdl_include",
        "parameters",
        "model",
        "global",
        "options",
        "simulatoroptions",
        "save",
        "saveoptions",
        "alter",
        "altergroup",
        "ic",
        "nodeset",
        "statistics",
        "section",
        "endsection",
        "library",
        "endlibrary",
    }
    analysis_types = {
        "dc",
        "ac",
        "tran",
        "stb",
        "noise",
        "sp",
        "pss",
        "pac",
        "pnoise",
        "info",
        "sweep",
        "montecarlo",
        "xf",
        "sens",
    }

    subckts: dict[str, list[str]] = {}
    top_lines: list[str] = []
    cur_sub: str | None = None

    for line in logical_lines:
        low = line.lower()
        if low.startswith("subckt "):
            parts = line.split()
            if len(parts) >= 2:
                cur_sub = parts[1]
                subckts.setdefault(cur_sub, [])
            continue
        if low.startswith("ends"):
            cur_sub = None
            continue
        if cur_sub is not None:
            subckts[cur_sub].append(line)
        else:
            top_lines.append(line)

    matched_subckt = False
    if target_subckt and target_subckt in subckts:
        candidate_lines = subckts[target_subckt]
        matched_subckt = True
    elif len(subckts) == 1 and not top_lines:
        candidate_lines = next(iter(subckts.values()))
        matched_subckt = True
    else:
        # Check both top-level and matching case-insensitive subckt
        ci_match = (
            next((v for k, v in subckts.items() if k.lower() == target_subckt.lower()), None)
            if target_subckt
            else None
        )
        if ci_match is not None:
            candidate_lines = ci_match
            matched_subckt = True
        else:
            candidate_lines = top_lines

    instances = {}
    for line in candidate_lines:
        first_tok = line.split(None, 1)[0].lower()
        if first_tok in skip_keywords:
            continue
        # Parse `INST (n1 n2 ...) MODEL k=v ...`
        m = re.match(r"^(\S+)\s*\(([^)]*)\)\s*(\S+)(.*)$", line)
        if m:
            iname, raw_nodes, model, rest = m.groups()
            if model.lower() in analysis_types:
                continue
            nodes = [n for n in raw_nodes.split() if n]
        else:
            # Parse unparenthesized `INST n1 n2 ... MODEL k=v ...`
            tokens = line.split()
            if len(tokens) < 3:
                continue
            iname = tokens[0]
            if tokens[1].lower() in analysis_types:
                continue
            kv_idx = next((idx for idx, tok in enumerate(tokens) if "=" in tok), len(tokens))
            if kv_idx < 3:
                continue
            model = tokens[kv_idx - 1]
            if model.lower() in analysis_types:
                continue
            nodes = tokens[1 : kv_idx - 1]
            rest = " ".join(tokens[kv_idx:])

        params = {}
        for km in re.finditer(r'([A-Za-z_][\w]*)\s*=\s*("[^"]*"|\S+)', rest):
            params[km.group(1)] = km.group(2).strip('"')
        instances[iname] = {"name": iname, "model": model, "nodes": nodes, "params": params}
    return instances, matched_subckt


def check_against_spectre(exported: dict, spectre_text: str, *, strict: bool = False) -> dict:
    """Verify instance, connectivity, model, and parameter parity between OA and a Spectre file.

    In default (non-strict) mode:
    - For flat full testbenches (no `subckt <cell>` wrapper), testbench stimuli (`vsource`/`isource`/etc.)
      and external passive loads/feedback touching only OA pins or external nodes are reported in
      `testbench_elements` instead of false-flagging `extra_in_spectre`.
    - Omitted implicit unity defaults (`m=1`, `nf=1`) and PDK callback-derived diffusion/parasitic
      parameters (`ad`/`as`/`pd`/`ps`/`nrd`/`nrs`/etc.) are tracked separately and only flagged as
      mismatches if explicitly written in Spectre with a conflicting value.
    """
    top_cell = exported["cell"]
    oa_insts = {
        item["name"]: item for item in exported["cells"][top_cell]["instances"]
    }
    sp_insts, matched_subckt = _parse_spectre_instances(spectre_text, target_subckt=top_cell)

    def norm_node(n: str) -> str:
        low = n.strip().lower()
        return "0" if low in ("0", "gnd", "gnd!") else n.strip()

    oa_names = set(oa_insts)
    sp_names = set(sp_insts)
    missing_in_spectre = sorted(oa_names - sp_names)
    raw_extra = sorted(sp_names - oa_names)

    oa_pin_nets = {norm_node(p) for p in (exported.get("pins") or [])} | {"0"}
    oa_all_nets = {norm_node(n) for inst in oa_insts.values() for n in inst["nodes"]}
    oa_internal_nets = oa_all_nets - oa_pin_nets

    extra_in_spectre = []
    testbench_elements = []
    for name in raw_extra:
        sp = sp_insts[name]
        m_low = sp["model"].lower()
        sp_nodes = {norm_node(n) for n in sp["nodes"]}
        is_tb = (
            (not strict)
            and (not matched_subckt)
            and (
                m_low in _TB_SOURCE_MODELS
                or (m_low in _TB_PASSIVE_MODELS and not (sp_nodes & oa_internal_nets))
            )
        )
        if is_tb:
            testbench_elements.append({"inst": name, "model": sp["model"], "nodes": sp["nodes"]})
        else:
            extra_in_spectre.append(name)

    model_mismatches = []
    net_mismatches = []
    param_mismatches = []
    default_params_omitted_count = 0
    derived_params_omitted_count = 0
    matched = 0

    for name in sorted(oa_names & sp_names):
        oa = oa_insts[name]
        sp = sp_insts[name]
        if oa["model"].lower() != sp["model"].lower():
            model_mismatches.append({"inst": name, "oa": oa["model"], "spectre": sp["model"]})
        oa_nodes = [norm_node(n) for n in oa["nodes"]]
        sp_nodes = [norm_node(n) for n in sp["nodes"]]
        if oa_nodes != sp_nodes:
            net_mismatches.append({"inst": name, "oa": oa_nodes, "spectre": sp_nodes})
        sp_ci = {k.lower(): v for k, v in sp["params"].items()}
        for pkey, oa_val in sorted(oa["params"].items()):
            sp_val = sp["params"].get(pkey)
            if sp_val is None:
                sp_val = sp_ci.get(pkey.lower())
            if sp_val is None:
                pl = pkey.lower()
                if not strict and pl in _IMPLICIT_ONE_PARAMS and values_equivalent(oa_val, "1"):
                    default_params_omitted_count += 1
                    continue
                if not strict and pl in _DERIVED_OMITTABLE_PARAMS:
                    derived_params_omitted_count += 1
                    continue
                param_mismatches.append(
                    {"inst": name, "param": pkey, "oa": oa_val, "spectre": None}
                )
            elif not values_equivalent(oa_val, sp_val):
                param_mismatches.append(
                    {"inst": name, "param": pkey, "oa": oa_val, "spectre": sp_val}
                )
        matched += 1

    consistent = not (
        missing_in_spectre
        or extra_in_spectre
        or model_mismatches
        or net_mismatches
        or param_mismatches
    )
    return {
        "consistent": consistent,
        "strict": strict,
        "matched_subckt": matched_subckt,
        "oa_hash": exported["oa_hash"],
        "oa_instances": len(oa_insts),
        "spectre_instances": len(sp_insts),
        "matched_instances": matched,
        "missing_in_spectre": missing_in_spectre,
        "extra_in_spectre": extra_in_spectre,
        "testbench_elements": testbench_elements,
        "model_mismatches": model_mismatches,
        "net_mismatches": net_mismatches,
        "param_mismatches": param_mismatches,
        "default_params_omitted_count": default_params_omitted_count,
        "derived_params_omitted_count": derived_params_omitted_count,
    }


def _spice_inst_name(inst: dict, model: str, nodes: list[str]) -> str:
    name = inst["name"]
    low_m = model.lower()
    low_c = inst["cell"].lower()
    if inst["is_subckt"]:
        return name if name[:1].upper() == "X" else f"X{name}"
    if any(k in low_m or k in low_c for k in ("nch", "pch", "nmos", "pmos", "nfet", "pfet")):
        return name if name[:1].upper() == "M" else f"M{name}"
    if any(k in low_m or k in low_c for k in ("res", "rppoly", "rnpoly", "rnod", "rpod")):
        return name if name[:1].upper() == "R" else f"R{name}"
    if any(k in low_m or k in low_c for k in ("cap", "mim", "mom", "crtmom")):
        return name if name[:1].upper() == "C" else f"C{name}"
    if any(k in low_m or k in low_c for k in ("ind", "spiral")):
        return name if name[:1].upper() == "L" else f"L{name}"
    if any(k in low_m or k in low_c for k in ("dio", "ndio", "pdio")):
        return name if name[:1].upper() == "D" else f"D{name}"
    if any(k in low_m or k in low_c for k in ("npn", "pnp", "bjt")):
        return name if name[:1].upper() == "Q" else f"Q{name}"
    if len(nodes) == 4 and name[:1].upper() == "M":
        return name
    return name


def format_spice_netlist(raw_export, *, subckt: bool = True) -> dict:
    """Convert raw vhExportNetlistData output into SPICE/CDL netlist text for LVS/PEX."""
    base = format_spectre_netlist(raw_export, subckt=subckt)
    top_lib = base["lib"]
    top_cell = base["cell"]
    top_view = base["view"]
    oa_hash = base["oa_hash"]

    # Re-render canonical cells in topological order as SPICE/CDL syntax
    top_lib_r, top_cell_r, top_view_r, raw_cells = raw_export
    cells_by_key = {}
    for item in raw_cells or []:
        rec = _normalize_cell_record(item)
        cells_by_key[f"{rec['lib']}/{rec['cell']}/{rec['view']}"] = rec
    ordered_keys = _topo_order(cells_by_key, f"{top_lib_r}/{top_cell_r}/{top_view_r}")

    lines = [
        "* Generated natively from Cadence Virtuoso OA schematic by Virtuoso Harness",
        f"* Source: {top_lib}/{top_cell}/{top_view}",
        f"* OA Fingerprint: {oa_hash}",
        "",
    ]
    for key in ordered_keys:
        rec = cells_by_key[key]
        cname = rec["cell"]
        cinfo = base["cells"][cname]
        is_top = key == f"{top_lib_r}/{top_cell_r}/{top_view_r}"
        emit_as_subckt = (not is_top) or subckt
        pins = cinfo["pins"]
        if emit_as_subckt:
            pin_clause = f" {' '.join(pins)}" if pins else ""
            lines.append(f".SUBCKT {cname}{pin_clause}")
        for entry in cinfo["instances"]:
            sp_name = _spice_inst_name(
                {
                    "name": entry["name"],
                    "cell": entry["master"].split("/", 1)[-1],
                    "is_subckt": entry["is_subckt"],
                },
                entry["model"],
                entry["nodes"],
            )
            node_str = " ".join(entry["nodes"])
            param_str = " ".join(f"{k}={v}" for k, v in entry["params"].items())
            prefix = "    " if emit_as_subckt else ""
            line = f"{prefix}{sp_name} {node_str} {entry['model']}" + (f" {param_str}" if param_str else "")
            lines.append(line.strip() if not emit_as_subckt else line)
        if emit_as_subckt:
            lines.append(f".ENDS {cname}")
            lines.append("")

    base["format"] = "spice"
    base["netlist"] = "\n".join(lines).rstrip() + "\n"
    return base


def export_netlist(
    bridge,
    lib: str,
    cell: str,
    view: str = "schematic",
    *,
    subckt: bool = True,
    netlist_format: str = "spectre",
    out_path: Path | None = None,
    check_against: Path | None = None,
    strict: bool = False,
) -> dict:
    raw = call(bridge, "vhExportNetlistData", lib, cell, view)
    fmt = (netlist_format or "spectre").lower()
    if fmt in ("spice", "cdl"):
        result = format_spice_netlist(raw, subckt=subckt)
    elif fmt == "spectre":
        result = format_spectre_netlist(raw, subckt=subckt)
        result["format"] = "spectre"
    else:
        raise HarnessError("E_SIM", f"Unsupported netlist format: {netlist_format!r} (expected spectre or spice)")
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(result["netlist"], encoding="utf-8")
        result["written_to"] = str(out_path)
    if check_against is not None:
        if not check_against.is_file():
            raise HarnessError("E_SIM", f"Spectre file not found for consistency check: {check_against}")
        result["consistency"] = check_against_spectre(
            result,
            check_against.read_text(encoding="utf-8", errors="replace"),
            strict=bool(strict),
        )
    return result
