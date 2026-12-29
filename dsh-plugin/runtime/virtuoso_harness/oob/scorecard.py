"""Spec-driven analog verification engine: MOSFET OP saturation/headroom audit,
AC/transient metrics, declarative Spec Scorecard, multi-endpoint/corner sweeps,
and Live Stage Review Card generation. Pure Python (zero numpy dependency).
"""

import itertools
import json
import math
import re
import secrets
import shutil
from pathlib import Path
from time import monotonic, sleep

from ..core.protocol import HarnessError
from ..driver.oa_edit import parse_si_float
from . import psf_query, wave_snap

_REGION_NAMES = {
    0: "cutoff",
    1: "triode",
    2: "sat",
    3: "subth",
    4: "breakdown",
}


def _fmt_eng(val, unit: str = "") -> str:
    if val is None:
        return "—"
    if isinstance(val, bool):
        return "PASS" if val else "FAIL"
    if not isinstance(val, (int, float)) or not math.isfinite(val):
        return str(val)
    if unit in ("dB", "deg", "%"):
        return f"{val:.2f} {unit}".strip()
    if unit == "V/us":
        return f"{val:.2f} V/us"
    if unit == "V/V":
        return f"{val:.1f}"
    if unit == "1/V":
        return f"{val:.1f}"
    return wave_snap._fmt_eng(val, unit_base=unit, precision=4, ascii_only=True)


def _float_or_none(val):
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
        return float(val)
    return None


def audit_mos_op(devices: dict[str, dict], *, vds_margin: float = 0.04, label: str = "nominal") -> dict:
    """Audit every MOSFET in a DC operating-point dictionary for saturation and headroom."""
    mos_rows = []
    supply_currents = []

    for inst, p in sorted(devices.items()):
        # Detect supply voltage sources for total static current (Idd)
        if "i" in p and re.match(r"^(?:vdd|avdd|dvdd|vsup|v_dd|vpos)", inst.lower()):
            cur = _float_or_none(p.get("i"))
            if cur is not None:
                supply_currents.append(abs(cur))

        # Detect MOSFET operating-point records
        if not ({"vds", "vdsat"}.issubset(p.keys()) or ("region" in p and "gm" in p)):
            continue
        reg_raw = _float_or_none(p.get("region"))
        reg = int(round(reg_raw)) if reg_raw is not None else None
        reg_name = _REGION_NAMES.get(reg, str(reg) if reg is not None else "unknown")

        ids = _float_or_none(p.get("ids") if "ids" in p else p.get("id"))
        vgs = _float_or_none(p.get("vgs"))
        vds = _float_or_none(p.get("vds"))
        vth = _float_or_none(p.get("vth") if "vth" in p else p.get("von"))
        vdsat = _float_or_none(p.get("vdsat"))
        gm = _float_or_none(p.get("gm"))
        gds = _float_or_none(p.get("gds"))

        headroom = (abs(vds) - abs(vdsat)) if (vds is not None and vdsat is not None) else None
        vov = (abs(vgs) - abs(vth)) if (vgs is not None and vth is not None) else None
        ro = (1.0 / gds) if (gds is not None and abs(gds) > 1e-18) else None
        gm_ro = (gm / gds) if (gm is not None and gds is not None and abs(gds) > 1e-18) else None
        gm_id = (gm / abs(ids)) if (gm is not None and ids is not None and abs(ids) > 1e-15) else None

        if reg is not None and reg != 2:
            status = "fail"
        elif headroom is not None and headroom < 0.0:
            status = "fail"
        elif headroom is not None and headroom < vds_margin:
            status = "warn"
        else:
            status = "pass"

        mos_rows.append(
            {
                "inst": inst,
                "region": reg,
                "region_name": reg_name,
                "ids_a": ids,
                "vgs_v": vgs,
                "vds_v": vds,
                "vth_v": vth,
                "vov_v": vov,
                "vdsat_v": vdsat,
                "headroom_v": round(headroom, 6) if headroom is not None else None,
                "gm_s": gm,
                "ro_ohm": ro,
                "gm_ro": round(gm_ro, 2) if gm_ro is not None else None,
                "gm_id": round(gm_id, 2) if gm_id is not None else None,
                "status": status,
            }
        )

    non_sat = [r["inst"] for r in mos_rows if r["region"] is not None and r["region"] != 2]
    low_headroom = [
        r["inst"]
        for r in mos_rows
        if r["status"] in ("warn", "fail") and r["inst"] not in non_sat
    ]
    with_hr = [r for r in mos_rows if r["headroom_v"] is not None]
    worst = min(with_hr, key=lambda r: r["headroom_v"]) if with_hr else None

    return {
        "label": label,
        "mos_count": len(mos_rows),
        "all_sat": len(non_sat) == 0 and len(mos_rows) > 0,
        "non_sat_count": len(non_sat),
        "non_sat_insts": non_sat,
        "low_headroom_insts": low_headroom,
        "min_headroom_v": worst["headroom_v"] if worst else None,
        "worst_headroom_inst": worst["inst"] if worst else None,
        "idd_a": sum(supply_currents) if supply_currents else None,
        "devices": mos_rows,
    }


def extract_ac_metrics(run_dir: Path, signal: str, analysis: str | None = None, run_id: str = "ID") -> dict:
    """Extract DC gain, -3 dB BW, UGBW, PM, and GM from a completed AC simulation run."""
    file_name, axis, x, data = psf_query._read(run_dir, analysis, [signal], True, run_id)
    if axis not in ("freq", "frequency"):
        raise ValueError(f"Expected frequency sweep for AC metrics, got axis {axis!r}")
    vals = data[signal]
    mag_db = wave_snap._to_mag_db(vals)
    phase_deg = wave_snap._to_phase_deg(vals)
    log_x = bool(x and x[0] > 0 and x[-1] / max(x[0], 1e-30) >= 20)
    bode = wave_snap._bode_metrics(x, mag_db, phase_deg, log_x=log_x)
    f3db = bode.get("f_3db_hz") if bode.get("f_3db_hz") is not None else bode.get("f3db_hz")
    pm = bode.get("phase_margin_deg") if bode.get("phase_margin_deg") is not None else bode.get("pm_deg")
    gm = bode.get("gm_db")
    if gm is None and phase_deg is not None:
        f_180 = wave_snap._interp_crossing(x, phase_deg, -180.0, direction="falling", log_x=log_x)
        if f_180 is not None:
            gm = -wave_snap._interp_y(x, mag_db, f_180, log_x=log_x)
    return {
        "run_id": run_id,
        "analysis": file_name,
        "signal": signal,
        "av0_db": round(bode["dc_db"], 3) if bode.get("dc_db") is not None else None,
        "peak_db": round(bode["peak_db"], 3) if bode.get("peak_db") is not None else None,
        "f3db_hz": f3db,
        "ugbw_hz": bode.get("ugbw_hz"),
        "pm_deg": round(pm, 2) if pm is not None else None,
        "gm_db": round(gm, 2) if gm is not None else None,
    }


def extract_tran_metrics(
    run_dir: Path, signal: str, analysis: str | None = None, run_id: str = "ID"
) -> dict:
    """Extract slew rate (+ / -), swing, overshoot, and 1% settling time from a transient run."""
    file_name, axis, x, data = psf_query._read(run_dir, analysis, [signal], True, run_id)
    if axis != "time":
        raise ValueError(f"Expected time sweep for transient metrics, got axis {axis!r}")
    y = [float(abs(v) if isinstance(v, complex) else v) for v in data[signal]]
    if len(x) < 2:
        raise ValueError("Transient waveform has fewer than 2 samples")

    v_min = min(y)
    v_max = max(y)
    v_pp = v_max - v_min
    v_start = y[0]
    v_final = y[-1]
    step = v_final - v_start

    sr_pos = 0.0
    sr_neg = 0.0
    for i in range(len(x) - 1):
        dt = x[i + 1] - x[i]
        if dt <= 0:
            continue
        slope = (y[i + 1] - y[i]) / dt  # V/s
        if slope > sr_pos:
            sr_pos = slope
        if slope < sr_neg:
            sr_neg = slope

    overshoot_pct = None
    settling_1pct_s = None
    if abs(step) > 1e-6:
        if step > 0:
            overshoot_pct = max(0.0, (v_max - v_final) / abs(step) * 100.0)
        else:
            overshoot_pct = max(0.0, (v_final - v_min) / abs(step) * 100.0)
        tol = 0.01 * abs(step)
        # Find the time where waveform first moves 5% of step (step start)
        t_step = x[0]
        for ti, yi in zip(x, y):
            if abs(yi - v_start) >= 0.05 * abs(step):
                t_step = ti
                break
        # Scan backward to find last sample outside 1% band around v_final
        last_out = None
        for idx in range(len(x) - 1, -1, -1):
            if abs(y[idx] - v_final) > tol:
                last_out = idx
                break
        if last_out is None:
            settling_1pct_s = 0.0
        elif last_out + 1 < len(x):
            settling_1pct_s = max(0.0, x[last_out + 1] - t_step)

    return {
        "run_id": run_id,
        "analysis": file_name,
        "signal": signal,
        "v_min_v": round(v_min, 6),
        "v_max_v": round(v_max, 6),
        "v_pp_v": round(v_pp, 6),
        "sr_pos_v_us": round(sr_pos * 1e-6, 3),
        "sr_neg_v_us": round(abs(sr_neg) * 1e-6, 3),
        "overshoot_pct": round(overshoot_pct, 2) if overshoot_pct is not None else None,
        "settling_1pct_s": settling_1pct_s,
    }


_SPEC_EXPR_RE = re.compile(r"^\s*(>=|<=|>|<|==|=)?\s*(.+?)\s*$")
_METRIC_UNITS = {
    "av0_db": "dB",
    "peak_db": "dB",
    "f3db_hz": "Hz",
    "ugbw_hz": "Hz",
    "pm_deg": "deg",
    "gm_db": "dB",
    "min_headroom_v": "V",
    "idd_a": "A",
    "sr_pos_v_us": "V/us",
    "sr_neg_v_us": "V/us",
    "overshoot_pct": "%",
    "settling_1pct_s": "s",
    "v_pp_v": "V",
    "all_sat": "",
}


def _parse_spec_rule(raw_rule):
    if isinstance(raw_rule, bool):
        return ("==", raw_rule)
    if isinstance(raw_rule, (int, float)):
        return (">=", float(raw_rule))
    if isinstance(raw_rule, dict):
        op = str(raw_rule.get("op") or ">=")
        val = raw_rule.get("target")
        if isinstance(val, str):
            parsed = parse_si_float(val)
            val = parsed if parsed is not None else val
        return (op, val)
    text = str(raw_rule).strip()
    if text.lower() in ("true", "pass", "yes"):
        return ("==", True)
    if text.lower() in ("false", "no"):
        return ("==", False)
    m = _SPEC_EXPR_RE.match(text)
    if not m:
        raise ValueError(f"Invalid spec rule: {raw_rule!r}")
    op = m.group(1) or ">="
    if op == "=":
        op = "=="
    num = parse_si_float(m.group(2))
    if num is None:
        raise ValueError(f"Cannot parse numeric target in spec rule: {raw_rule!r}")
    return (op, num)


def evaluate_specs(measured: dict, spec_rules: dict) -> list[dict]:
    """Evaluate a dictionary of spec constraints against measured values, computing margins."""
    results = []
    for metric, raw_rule in (spec_rules or {}).items():
        op, target = _parse_spec_rule(raw_rule)
        val = measured.get(metric)
        unit = _METRIC_UNITS.get(metric, "")
        if val is None:
            results.append(
                {
                    "metric": metric,
                    "target": f"{op} {_fmt_eng(target, unit)}" if not isinstance(target, bool) else str(target),
                    "measured": None,
                    "measured_fmt": "N/A",
                    "margin": None,
                    "margin_fmt": "missing",
                    "status": "fail",
                }
            )
            continue

        if isinstance(target, bool):
            ok = bool(val) == target
            results.append(
                {
                    "metric": metric,
                    "target": "All SAT" if metric == "all_sat" and target else str(target),
                    "measured": bool(val),
                    "measured_fmt": "PASS" if val else "FAIL",
                    "margin": 0.0 if ok else -1.0,
                    "margin_fmt": "OK" if ok else "VIOLATION",
                    "status": "pass" if ok else "fail",
                }
            )
            continue

        fval = float(val)
        ftgt = float(target)
        if op in (">=", ">"):
            margin = fval - ftgt
            ok = fval >= ftgt if op == ">=" else fval > ftgt
        elif op in ("<=", "<"):
            margin = ftgt - fval
            ok = fval <= ftgt if op == "<=" else fval < ftgt
        else:
            margin = -abs(fval - ftgt)
            ok = abs(fval - ftgt) <= max(1e-12, 1e-4 * abs(ftgt))

        # Warn if passing margin is tight (< 5% of target magnitude)
        tight = ok and abs(ftgt) > 1e-15 and (margin / abs(ftgt)) < 0.05
        status = "fail" if not ok else ("warn" if tight else "pass")
        sign = "+" if margin >= 0 else "-"
        results.append(
            {
                "metric": metric,
                "target": f"{op} {_fmt_eng(ftgt, unit)}",
                "measured": fval,
                "measured_fmt": _fmt_eng(fval, unit),
                "margin": margin,
                "margin_fmt": f"{sign}{_fmt_eng(abs(margin), unit)}",
                "status": status,
            }
        )
    return results


def build_review_card(
    scorecard: dict,
    *,
    title: str = "Design Verification Scorecard",
    subtitle: str = "",
    focus_lib: str | None = None,
    focus_cell: str | None = None,
    focus_view: str | None = None,
) -> dict:
    """Build a structured Live Stage Review Card payload from a Scorecard result."""
    spec_rows = scorecard.get("specs") or []
    op_audits = scorecard.get("op_audits") or []
    overall = scorecard.get("overall_status", "info")

    card_specs = [
        {
            "name": row["metric"],
            "target": row["target"],
            "measured": row["measured_fmt"],
            "margin": row["margin_fmt"],
            "status": row["status"],
        }
        for row in spec_rows
    ]
    if not card_specs:
        # Auto-populate key summary metrics when no explicit --spec was supplied
        m = scorecard.get("metrics") or {}
        for key in ("av0_db", "ugbw_hz", "pm_deg", "gm_db", "idd_a", "min_headroom_v", "sr_pos_v_us"):
            if m.get(key) is not None:
                unit = _METRIC_UNITS.get(key, "")
                st = "info"
                if key == "min_headroom_v":
                    st = "fail" if m[key] < 0 else ("warn" if m[key] < scorecard.get("vds_margin_v", 0.04) else "pass")
                card_specs.append(
                    {
                        "name": key,
                        "target": "—",
                        "measured": _fmt_eng(m[key], unit),
                        "margin": "",
                        "status": st,
                    }
                )

    tables = []
    # Multi-endpoint OP summary table if more than one operating point was audited
    if len(op_audits) > 1:
        tables.append(
            {
                "title": "Operating-Point / Endpoint Summary",
                "columns": ["Point", "MOS", "All SAT", "Worst Device", "Min Headroom", "Non-SAT Devices"],
                "focus_column": 3,
                "rows": [
                    {
                        "cells": [
                            a["label"],
                            str(a["mos_count"]),
                            "YES" if a["all_sat"] else "NO",
                            a.get("worst_headroom_inst") or "—",
                            _fmt_eng(a.get("min_headroom_v"), "V"),
                            ", ".join(a.get("non_sat_insts") or []) or "—",
                        ],
                        "status": "fail" if not a["all_sat"] else (
                            "warn" if a.get("low_headroom_insts") else "pass"
                        ),
                    }
                    for a in op_audits
                ],
            }
        )

    # Detailed MOSFET OP table for the primary (and any failing) operating point
    for audit in op_audits:
        if len(op_audits) > 1 and audit["label"] != op_audits[0]["label"] and audit["all_sat"] and not audit["low_headroom_insts"]:
            continue
        devs = sorted(
            audit.get("devices") or [],
            key=lambda d: (
                0 if d["status"] == "fail" else (1 if d["status"] == "warn" else 2),
                d["headroom_v"] if d["headroom_v"] is not None else 999.0,
            ),
        )
        if devs:
            tables.append(
                {
                    "title": f"MOSFET Operating Point — {audit['label']} ({len(devs)} devices)",
                    "columns": ["Device", "Region", "Ids", "Vov", "Vds - Vdsat", "gm/Id", "gm·ro", "Status"],
                    "focus_column": 0,
                    "rows": [
                        {
                            "cells": [
                                d["inst"],
                                d["region_name"].upper(),
                                _fmt_eng(d["ids_a"], "A"),
                                _fmt_eng(d["vov_v"], "V"),
                                _fmt_eng(d["headroom_v"], "V"),
                                _fmt_eng(d["gm_id"], "1/V"),
                                _fmt_eng(d["gm_ro"], "V/V"),
                                d["status"].upper(),
                            ],
                            "status": d["status"],
                        }
                        for d in devs[:80]
                    ],
                }
            )

    notes = list(scorecard.get("warnings") or [])
    return {
        "title": title,
        "subtitle": subtitle or f"Run {scorecard.get('run_id', '')}",
        "status": overall,
        "summary": scorecard.get("summary") or "",
        "specs": card_specs,
        "tables": tables,
        "notes": notes,
        **({"focus_lib": focus_lib} if focus_lib else {}),
        **({"focus_cell": focus_cell} if focus_cell else {}),
        **({"focus_view": focus_view} if focus_view else {}),
    }


def _parse_run_spec(token: str) -> tuple[str, str, str | None]:
    """Parse '[label=]run_id[:analysis]' -> (label, run_id, analysis)."""
    text = token.strip()
    label = ""
    if "=" in text:
        label, _, text = text.partition("=")
    run_id, _, analysis = text.partition(":")
    run_id = run_id.strip()
    label = label.strip() or run_id[:8]
    return label, run_id, (analysis.strip() or None)


def _is_spice_netlist(path: Path) -> bool:
    low = path.name.lower()
    if low.endswith((".spi", ".sp", ".cir", ".dspf", ".spf", ".cdl")) or ".pex.netlist" in low:
        return True
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:2048]
        if re.search(r"^\s*simulator\s+lang\s*=\s*spectre\b", head, re.I | re.M):
            return False
        if re.search(r"^\s*\.subckt\b", head, re.I | re.M):
            return True
    except OSError:
        pass
    return False


def _count_parasitics(path: Path) -> dict:
    r_cnt = c_cnt = 0
    if path.is_file() and path.stat().st_size <= 32 * 1024 * 1024:
        with path.open(errors="replace") as fh:
            for line in fh:
                s = line.lstrip()
                if not s or s.startswith(("*", "//", ";")):
                    continue
                first = s[0].upper()
                if first == "R":
                    r_cnt += 1
                elif first == "C":
                    c_cnt += 1
    return {
        "netlist_path": str(path),
        "format": path.suffix.lstrip(".") or "netlist",
        "parasitic_r_count": r_cnt,
        "parasitic_c_count": c_cnt,
    }


def generate_post_layout_testbench(base_text: str, *, pex_netlist: Path, subckt: str) -> str:
    """Substitute DUT subckt definition or include in a Spectre testbench with a PEX netlist."""
    spice_mode = _is_spice_netlist(pex_netlist)
    if spice_mode:
        include_block = (
            f"// Post-layout PEX netlist substituted for subckt {subckt}\n"
            f"simulator lang=spice\n"
            f'.include "{pex_netlist}"\n'
            f"simulator lang=spectre"
        )
    else:
        include_block = (
            f"// Post-layout PEX netlist substituted for subckt {subckt}\n"
            f'include "{pex_netlist}"'
        )

    # 1. Replace inline `subckt <subckt> ... ends <subckt>` block if present
    inline_pat = re.compile(
        rf"^\s*subckt\s+{re.escape(subckt)}\b.*?^\s*ends(?:\s+{re.escape(subckt)})?\b[^\n]*$",
        re.I | re.M | re.S,
    )
    if inline_pat.search(base_text):
        return inline_pat.sub(lambda _: include_block, base_text, count=1)

    # 2. Replace existing `include "...<subckt>..."` line if present
    inc_pat = re.compile(
        rf'^\s*include\s+["\']?[^\n"\']*\b{re.escape(subckt)}\b[^\n"\']*["\']?[^\n]*$',
        re.I | re.M,
    )
    if inc_pat.search(base_text):
        return inc_pat.sub(lambda _: include_block, base_text, count=1)

    # 3. Otherwise inject right after `simulator lang=spectre` (or at top)
    lines = base_text.splitlines()
    for idx, line in enumerate(lines):
        if re.match(r"^\s*simulator\s+lang\s*=\s*spectre\b", line, re.I):
            lines.insert(idx + 1, include_block)
            return "\n".join(lines) + "\n"
    return include_block + "\n" + base_text


def compare_pre_post(
    pre: dict,
    post: dict,
    *,
    pex_info: dict | None = None,
    title: str | None = None,
    focus_lib: str | None = None,
    focus_cell: str | None = None,
    focus_view: str | None = None,
) -> dict:
    """Compute Pre-Layout vs. Post-Layout (PEX) metric deltas, regressions, and Review Card."""
    pre_m = pre.get("metrics") or {}
    post_m = post.get("metrics") or {}
    post_specs_by_metric = {s["metric"]: s for s in (post.get("specs") or [])}
    pre_specs_by_metric = {s["metric"]: s for s in (pre.get("specs") or [])}

    ordered_keys = [
        "av0_db",
        "ugbw_hz",
        "pm_deg",
        "gm_db",
        "f3db_hz",
        "idd_a",
        "min_headroom_v",
        "sr_pos_v_us",
        "sr_neg_v_us",
        "overshoot_pct",
        "settling_1pct_s",
        "all_sat",
    ]
    all_keys = [k for k in ordered_keys if k in pre_m or k in post_m]
    for k in sorted(set(pre_m) | set(post_m)):
        if k not in all_keys:
            all_keys.append(k)

    deltas = []
    regressions = []
    for k in all_keys:
        unit = _METRIC_UNITS.get(k, "")
        v_pre = pre_m.get(k)
        v_post = post_m.get(k)
        ps = post_specs_by_metric.get(k)
        prs = pre_specs_by_metric.get(k)
        target_str = ps["target"] if ps else "—"
        post_status = ps["status"] if ps else ("fail" if k == "all_sat" and v_post is False else "info")
        if prs and ps and prs["status"] == "pass" and ps["status"] in ("fail", "warn"):
            regressions.append(f"{k}: Pre PASS ({_fmt_eng(v_pre, unit)}) -> Post {ps['status'].upper()} ({_fmt_eng(v_post, unit)})")

        if isinstance(v_pre, bool) or isinstance(v_post, bool):
            delta_val = None
            delta_fmt = "UNCHANGED" if v_pre == v_post else f"{_fmt_eng(v_pre)} -> {_fmt_eng(v_post)}"
            rel_pct = None
        elif isinstance(v_pre, (int, float)) and isinstance(v_post, (int, float)):
            delta_val = float(v_post) - float(v_pre)
            sign = "+" if delta_val >= 0 else "-"
            rel_pct = (delta_val / abs(float(v_pre)) * 100.0) if abs(float(v_pre)) > 1e-18 else None
            if unit in ("dB", "deg", "%"):
                delta_fmt = f"{sign}{abs(delta_val):.2f} {unit}".strip()
            else:
                delta_fmt = f"{sign}{_fmt_eng(abs(delta_val), unit)}"
            if rel_pct is not None and unit not in ("dB", "deg", "%"):
                delta_fmt += f" ({rel_pct:+.1f}%)"
        else:
            delta_val = None
            delta_fmt = "—"
            rel_pct = None

        deltas.append(
            {
                "metric": k,
                "pre": v_pre,
                "post": v_post,
                "pre_fmt": _fmt_eng(v_pre, unit),
                "post_fmt": _fmt_eng(v_post, unit),
                "delta": delta_val,
                "delta_fmt": delta_fmt,
                "rel_pct": round(rel_pct, 2) if rel_pct is not None else None,
                "target": target_str,
                "status": post_status,
            }
        )

    overall = post.get("overall_status", "info")
    if regressions and overall == "pass":
        overall = "warn"

    # Build side-by-side Pre vs Post Review Card
    card_specs = []
    if pex_info:
        card_specs.append(
            {
                "name": "Parasitic R / C",
                "target": Path(pex_info["netlist_path"]).name if pex_info.get("netlist_path") else "PEX",
                "measured": f"{pex_info.get('parasitic_r_count', 0)} R / {pex_info.get('parasitic_c_count', 0)} C",
                "margin": pex_info.get("format") or "",
                "status": "info",
            }
        )
    for row in deltas[:6]:
        card_specs.append(
            {
                "name": row["metric"],
                "target": row["target"],
                "measured": row["post_fmt"],
                "margin": f"Δ {row['delta_fmt']}",
                "status": row["status"],
            }
        )

    tables = [
        {
            "title": "Pre-Layout vs. Post-Layout (PEX) Performance Comparison",
            "columns": ["Metric", "Pre-Layout", "Post-Layout (PEX)", "Delta (Post - Pre)", "Target", "Post Status"],
            "rows": [
                {
                    "cells": [
                        d["metric"],
                        d["pre_fmt"],
                        d["post_fmt"],
                        d["delta_fmt"],
                        d["target"],
                        d["status"].upper(),
                    ],
                    "status": d["status"],
                }
                for d in deltas
            ],
        }
    ]
    # Append Post-Layout OP table if available
    post_card = post.get("card") or {}
    for tbl in post_card.get("tables") or []:
        tables.append(tbl)

    notes = list(regressions) + list(post.get("warnings") or [])
    summary_parts = [f"Pre {pre.get('run_id', '')} -> Post {post.get('run_id', '')}"]
    for d in deltas:
        if d["metric"] in ("av0_db", "ugbw_hz", "pm_deg") and d["delta_fmt"] != "—":
            summary_parts.append(f"{d['metric']}: {d['pre_fmt']} -> {d['post_fmt']} ({d['delta_fmt']})")

    card = {
        "title": title or "Pre-Layout vs. Post-Layout (PEX) Scorecard",
        "subtitle": f"Pre: {pre.get('run_id', '')} · Post: {post.get('run_id', '')}",
        "status": overall,
        "summary": "  |  ".join(summary_parts),
        "specs": card_specs,
        "tables": tables,
        "notes": notes,
        **({"focus_lib": focus_lib} if focus_lib else {}),
        **({"focus_cell": focus_cell} if focus_cell else {}),
        **({"focus_view": focus_view} if focus_view else {}),
    }
    return {
        "overall_status": overall,
        "pre_run_id": pre.get("run_id"),
        "post_run_id": post.get("run_id"),
        "pex": pex_info,
        "deltas": deltas,
        "regressions": regressions,
        "pre": pre,
        "post": post,
        "card": card,
    }


def build_scorecard(
    jobs,
    *,
    run_id: str,
    ac_run: str | None = None,
    ac_signal: str | None = None,
    tran_run: str | None = None,
    tran_signal: str | None = None,
    op_runs: str | None = None,
    spec: dict | str | None = None,
    vds_margin: float = 0.04,
    title: str | None = None,
    focus_lib: str | None = None,
    focus_cell: str | None = None,
    focus_view: str | None = None,
    out_card: Path | None = None,
    post_run: str | None = None,
    post_ac_run: str | None = None,
    post_tran_run: str | None = None,
    pex_netlist: Path | None = None,
    testbench: Path | None = None,
    subckt: str | None = None,
    state_dir: Path | None = None,
    timeout: float = 180.0,
) -> dict:
    """Compute a unified Spec Scorecard + multi-endpoint OP audit (and optional Pre/Post PEX comparison)."""
    def _run_dir(rid: str) -> Path:
        st = jobs.status(rid)
        if st["state"] != "succeeded":
            raise HarnessError("E_SIM", f"Run {rid} is {st['state']}: {st.get('diagnostic') or st.get('error') or ''}")
        return jobs.root / rid

    spec_dict = {}
    if isinstance(spec, dict):
        spec_dict = spec
    elif isinstance(spec, str) and spec.strip():
        raw = spec.strip()
        if raw.startswith("@"):
            spec_dict = json.loads(Path(raw[1:]).expanduser().read_text(encoding="utf-8"))
        else:
            spec_dict = json.loads(raw)

    # 1. Audit operating points (primary + any additional endpoints/corners)
    op_targets = []
    if op_runs:
        for tok in str(op_runs).split(","):
            if tok.strip():
                op_targets.append(_parse_run_spec(tok))
    else:
        op_targets.append(("nominal", run_id, None))

    op_audits = []
    warnings = []
    for label, rid, an in op_targets:
        rdir = _run_dir(rid)
        try:
            op_file, devices = psf_query.operating_points(rdir, an)
            audit = audit_mos_op(devices, vds_margin=float(vds_margin), label=label)
            audit["run_id"] = rid
            audit["analysis"] = op_file
            op_audits.append(audit)
            if not audit["all_sat"]:
                warnings.append(
                    f"[{label}] Non-saturated MOSFET(s): {', '.join(audit['non_sat_insts'])}"
                )
            elif audit["low_headroom_insts"]:
                warnings.append(
                    f"[{label}] Tight Vds-Vdsat headroom (< {vds_margin*1e3:.0f} mV): "
                    f"{', '.join(audit['low_headroom_insts'])}"
                )
        except ValueError as exc:
            if op_runs:
                raise HarnessError("E_SIM", f"OP audit failed for {label} ({rid}): {exc}") from exc

    # 2. Extract AC metrics if requested or auto-available when ac_signal provided
    ac_metrics = None
    if ac_signal:
        _, ac_rid, ac_an = _parse_run_spec(ac_run or run_id)
        ac_metrics = extract_ac_metrics(_run_dir(ac_rid), ac_signal, ac_an, ac_rid)

    # 3. Extract Transient metrics if requested
    tran_metrics = None
    if tran_signal:
        _, tr_rid, tr_an = _parse_run_spec(tran_run or run_id)
        tran_metrics = extract_tran_metrics(_run_dir(tr_rid), tran_signal, tr_an, tr_rid)

    # 4. Aggregate worst-case metrics across all OP points + AC + Tran
    metrics = {}
    if ac_metrics:
        for k in ("av0_db", "peak_db", "f3db_hz", "ugbw_hz", "pm_deg", "gm_db"):
            if ac_metrics.get(k) is not None:
                metrics[k] = ac_metrics[k]
    if tran_metrics:
        for k in ("v_min_v", "v_max_v", "v_pp_v", "sr_pos_v_us", "sr_neg_v_us", "overshoot_pct", "settling_1pct_s"):
            if tran_metrics.get(k) is not None:
                metrics[k] = tran_metrics[k]
    if op_audits:
        metrics["all_sat"] = all(a["all_sat"] for a in op_audits)
        hrs = [a["min_headroom_v"] for a in op_audits if a["min_headroom_v"] is not None]
        if hrs:
            metrics["min_headroom_v"] = min(hrs)
        idds = [a["idd_a"] for a in op_audits if a["idd_a"] is not None]
        if idds:
            metrics["idd_a"] = max(idds)

    spec_eval = evaluate_specs(metrics, spec_dict) if spec_dict else []
    statuses = [s["status"] for s in spec_eval]
    for a in op_audits:
        if not a["all_sat"]:
            statuses.append("fail")
        elif a["low_headroom_insts"]:
            statuses.append("warn")
    if "fail" in statuses:
        overall = "fail"
    elif "warn" in statuses:
        overall = "warn"
    elif statuses or op_audits or ac_metrics or tran_metrics:
        overall = "pass"
    else:
        overall = "info"

    summary_parts = []
    if ac_metrics and ac_metrics.get("av0_db") is not None:
        summary_parts.append(f"Av0={ac_metrics['av0_db']:.2f} dB")
    if ac_metrics and ac_metrics.get("ugbw_hz") is not None:
        summary_parts.append(f"UGBW={_fmt_eng(ac_metrics['ugbw_hz'], 'Hz')}")
    if ac_metrics and ac_metrics.get("pm_deg") is not None:
        summary_parts.append(f"PM={ac_metrics['pm_deg']:.1f} deg")
    if op_audits:
        sat_ok = sum(1 for a in op_audits if a["all_sat"])
        summary_parts.append(f"OP SAT {sat_ok}/{len(op_audits)} pt(s)")
        if metrics.get("min_headroom_v") is not None:
            summary_parts.append(f"min(Vds-Vdsat)={_fmt_eng(metrics['min_headroom_v'], 'V')}")

    scorecard = {
        "run_id": run_id,
        "overall_status": overall,
        "vds_margin_v": float(vds_margin),
        "summary": "  |  ".join(summary_parts),
        "metrics": metrics,
        "specs": spec_eval,
        "ac": ac_metrics,
        "tran": tran_metrics,
        "op_audits": op_audits,
        "warnings": warnings,
    }
    card = build_review_card(
        scorecard,
        title=title or "Analog Design Scorecard",
        subtitle=f"{len(op_audits)} operating point(s)" + (f" · AC({ac_signal})" if ac_signal else ""),
        focus_lib=focus_lib,
        focus_cell=focus_cell,
        focus_view=focus_view,
    )
    scorecard["card"] = card

    # Optional Pre-Layout vs. Post-Layout (PEX) comparison workflow
    resolved_post_run = post_run
    pex_info = None
    if pex_netlist is not None:
        if not pex_netlist.is_file():
            raise HarnessError("E_SIM", f"PEX netlist not found: {pex_netlist}")
        pex_info = _count_parasitics(pex_netlist)
        if not resolved_post_run:
            if testbench is None or not testbench.is_file():
                raise HarnessError("E_SIM", "Using --pex-netlist without --post-run requires --testbench <file>")
            if not subckt:
                raise HarnessError("E_SIM", "Using --pex-netlist without --post-run requires --subckt <name>")
            tb_text = testbench.read_text(encoding="utf-8", errors="replace")
            pex_dir = (state_dir or jobs.root) / "pex_runs" / f"pex_{secrets.token_hex(4)}"
            pex_dir.mkdir(parents=True, exist_ok=True)
            # Stage PEX netlist (and sibling .pxi/.pex* files) inside pex_dir so sandboxed Spectre
            # runners that bind-mount only VH_INPUT_DIR can always resolve all parasitic includes.
            staged_pex = pex_dir / pex_netlist.name
            shutil.copy2(pex_netlist, staged_pex)
            for sib in pex_netlist.parent.iterdir():
                if sib.is_file() and sib != pex_netlist and (
                    sib.name.startswith(pex_netlist.name)
                    or sib.suffix.lower() in (".pxi", ".spi", ".scs", ".inc", ".cdl", ".dspf", ".spf")
                ):
                    dst_sib = pex_dir / sib.name
                    if not dst_sib.exists():
                        try:
                            shutil.copy2(sib, dst_sib)
                        except OSError:
                            pass
            post_tb_text = generate_post_layout_testbench(tb_text, pex_netlist=staged_pex, subckt=subckt)
            post_tb_file = pex_dir / f"post_{testbench.name}"
            post_tb_file.write_text(post_tb_text, encoding="utf-8")
            submitted = jobs.submit(str(post_tb_file), detach=True, args=(), engine="spectre")
            resolved_post_run = submitted["run_id"]
            deadline = monotonic() + max(10.0, float(timeout))
            st = jobs.status(resolved_post_run)
            while st["state"] in ("queued", "running") and monotonic() < deadline:
                sleep(0.3)
                st = jobs.status(resolved_post_run)
            if st["state"] != "succeeded":
                raise HarnessError(
                    "E_SIM",
                    f"Post-layout PEX simulation {resolved_post_run} {st['state']}: "
                    f"{st.get('diagnostic') or st.get('error') or ''}",
                )

    if resolved_post_run:
        post_sc = build_scorecard(
            jobs,
            run_id=resolved_post_run,
            ac_run=post_ac_run or resolved_post_run,
            ac_signal=ac_signal,
            tran_run=post_tran_run or resolved_post_run,
            tran_signal=tran_signal,
            spec=spec_dict,
            vds_margin=vds_margin,
            title=f"Post-Layout PEX Scorecard ({resolved_post_run})",
            focus_lib=focus_lib,
            focus_cell=focus_cell,
            focus_view=focus_view,
        )
        cmp_res = compare_pre_post(
            scorecard,
            post_sc,
            pex_info=pex_info,
            title=title or "Pre-Layout vs. Post-Layout (PEX) Scorecard",
            focus_lib=focus_lib,
            focus_cell=focus_cell,
            focus_view=focus_view,
        )
        scorecard["comparison"] = {
            "pre_run_id": cmp_res["pre_run_id"],
            "post_run_id": cmp_res["post_run_id"],
            "overall_status": cmp_res["overall_status"],
            "pex": pex_info,
            "deltas": cmp_res["deltas"],
            "regressions": cmp_res["regressions"],
        }
        scorecard["overall_status"] = cmp_res["overall_status"]
        scorecard["card"] = cmp_res["card"]

    if out_card is not None:
        out_card.parent.mkdir(parents=True, exist_ok=True)
        out_card.write_text(json.dumps(scorecard["card"], ensure_ascii=False, indent=2), encoding="utf-8")
        scorecard["card_path"] = str(out_card)
    return scorecard


def generate_sweep_netlist(
    base_text: str,
    *,
    params: dict[str, str] | None = None,
    corner: str | None = None,
    temp: str | None = None,
) -> str:
    """Create a sweep-point Spectre netlist overriding parameters, model corner, and temperature."""
    text = base_text
    if corner:
        # Replace section=... on include lines
        text = re.sub(
            r"(\binclude\b[^\n]*?\bsection\s*=\s*)([A-Za-z0-9_.-]+)",
            rf"\g<1>{corner}",
            text,
            flags=re.IGNORECASE,
        )
    if params:
        remaining = dict(params)
        out_lines = []
        for line in text.splitlines():
            if re.match(r"^\s*parameters\b", line, flags=re.IGNORECASE):
                new_line = line
                for k, v in list(remaining.items()):
                    pat = re.compile(rf"(\b{re.escape(k)}\s*=\s*)([^\s]+)")
                    if pat.search(new_line):
                        new_line = pat.sub(rf"\g<1>{v}", new_line, count=1)
                        remaining.pop(k, None)
                out_lines.append(new_line)
            else:
                out_lines.append(line)
        if remaining:
            override_line = "parameters " + " ".join(f"{k}={v}" for k, v in remaining.items())
            # Insert right after `simulator lang=spectre` if present, else at top
            inserted = False
            for idx, line in enumerate(out_lines):
                if re.match(r"^\s*simulator\s+lang\s*=\s*spectre\b", line, flags=re.IGNORECASE):
                    out_lines.insert(idx + 1, override_line)
                    inserted = True
                    break
            if not inserted:
                out_lines.insert(0, override_line)
        text = "\n".join(out_lines) + "\n"
    if temp is not None and str(temp).strip():
        t_val = str(temp).strip()
        if re.search(r"^\s*\w+\s+options\b.*\btemp\s*=", text, flags=re.IGNORECASE | re.MULTILINE):
            text = re.sub(
                r"(^\s*\w+\s+options\b[^\n]*?\btemp\s*=\s*)([^\s]+)",
                rf"\g<1>{t_val}",
                text,
                count=1,
                flags=re.IGNORECASE | re.MULTILINE,
            )
        else:
            text = text.rstrip() + f"\nvhSweepTemp options temp={t_val}\n"
    return text


def run_sweep(
    jobs,
    work_dir: Path,
    state_dir: Path,
    *,
    input_file: str,
    param_specs: list[str] | None = None,
    corners: str | None = None,
    temps: str | None = None,
    ac_signal: str | None = None,
    tran_signal: str | None = None,
    spec: dict | str | None = None,
    vds_margin: float = 0.04,
    max_runs: int = 16,
    wait: bool = True,
    timeout: float = 180.0,
) -> dict:
    """Orchestrate bounded parameter/corner/temperature sweeps through JobQueue + Scorecard."""
    src = (work_dir / Path(input_file).expanduser()).resolve()
    if not src.is_file():
        raise HarnessError("E_SIM", f"Base netlist not found: {src}")
    base_text = src.read_text(encoding="utf-8", errors="replace")

    axes: list[tuple[str, list[str]]] = []
    for raw in param_specs or []:
        name, sep, vals = str(raw).partition("=")
        items = [v.strip() for v in vals.split(",") if v.strip()]
        if not sep or not name.strip() or not items:
            raise HarnessError("E_SIM", f"Invalid --param sweep spec (expected NAME=v1,v2,...): {raw}")
        axes.append((f"param:{name.strip()}", items))
    if corners:
        c_list = [c.strip() for c in str(corners).split(",") if c.strip()]
        if c_list:
            axes.append(("corner", c_list))
    if temps:
        t_list = [t.strip() for t in str(temps).split(",") if t.strip()]
        if t_list:
            axes.append(("temp", t_list))
    if not axes:
        raise HarnessError("E_SIM", "Supply at least one --param, --corners, or --temps sweep axis")

    combos = list(itertools.product(*(vals for _, vals in axes)))
    cap = max(1, min(int(max_runs), 32))
    if len(combos) > cap:
        raise HarnessError(
            "E_SIM",
            f"Sweep has {len(combos)} points, exceeding max_runs={cap}. Narrow axes or raise --max-runs (<=32).",
        )

    sweep_id = secrets.token_hex(4)
    sweep_dir = state_dir / "sweeps" / f"sweep_{sweep_id}"
    sweep_dir.mkdir(parents=True, exist_ok=True)

    cases = []
    for idx, combo in enumerate(combos):
        p_map, corner, temp = {}, None, None
        label_parts = []
        for (axis_key, _), val in zip(axes, combo):
            if axis_key.startswith("param:"):
                pname = axis_key.split(":", 1)[1]
                p_map[pname] = val
                label_parts.append(f"{pname}={val}")
            elif axis_key == "corner":
                corner = val
                label_parts.append(val)
            elif axis_key == "temp":
                temp = val
                label_parts.append(f"{val}C")
        label = "_".join(label_parts)
        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", label)
        case_file = sweep_dir / f"case_{idx:02d}_{safe_name}.scs"
        case_text = generate_sweep_netlist(base_text, params=p_map, corner=corner, temp=temp)
        case_file.write_text(case_text, encoding="utf-8")
        submitted = jobs.submit(str(case_file), detach=True, args=(), engine="spectre")
        cases.append(
            {
                "index": idx,
                "label": label,
                "params": p_map,
                "corner": corner,
                "temp": temp,
                "run_id": submitted["run_id"],
                "state": "queued",
            }
        )

    if not wait:
        return {"sweep_id": sweep_id, "waited": False, "cases": cases}

    deadline = monotonic() + max(5.0, float(timeout))
    while monotonic() < deadline:
        pending = 0
        for case in cases:
            st = jobs.status(case["run_id"])
            case["state"] = st["state"]
            if st["state"] in ("queued", "running"):
                pending += 1
            elif st["state"] == "failed":
                case["error"] = st.get("diagnostic") or st.get("error")
        if pending == 0:
            break
        sleep(0.3)

    succeeded = [c for c in cases if c["state"] == "succeeded"]
    op_arg = ",".join(f"{c['label']}={c['run_id']}" for c in succeeded)
    aggregated = None
    if succeeded:
        try:
            aggregated = build_scorecard(
                jobs,
                run_id=succeeded[0]["run_id"],
                ac_run=succeeded[0]["run_id"],
                ac_signal=ac_signal,
                tran_run=succeeded[0]["run_id"],
                tran_signal=tran_signal,
                op_runs=op_arg,
                spec=spec,
                vds_margin=vds_margin,
                title=f"Sweep Scorecard ({src.name})",
            )
            # Also attach per-case AC metrics if ac_signal was requested
            if ac_signal:
                for c in succeeded:
                    try:
                        c["ac"] = extract_ac_metrics(jobs.root / c["run_id"], ac_signal, None, c["run_id"])
                    except Exception:
                        pass
        except Exception:
            aggregated = None

    return {
        "sweep_id": sweep_id,
        "waited": True,
        "completed": len(succeeded),
        "total": len(cases),
        "cases": cases,
        "scorecard": aggregated,
    }
