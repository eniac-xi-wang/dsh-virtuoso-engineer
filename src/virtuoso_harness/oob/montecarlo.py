"""Spectre Monte Carlo mismatch / process / yield analysis engine & histogram renderer.
Pure Python statistics (zero numpy/matplotlib dependency) + Pillow distribution plots.
"""

import json
import math
import re
import secrets
import shutil
from collections import defaultdict
from pathlib import Path
from time import monotonic, sleep

from ..core.protocol import HarnessError
from . import psf_io, psf_query, scorecard, wave_snap

_ANALYSIS_KW = frozenset({"dc", "ac", "tran", "stb", "noise", "xf", "sp", "info"})
_MC_ITER_RE = re.compile(r"^(.+?)-(\d+)_(.+)$")


def generate_mc_netlist(
    base_text: str,
    *,
    samples: int = 30,
    variation: str = "all",
    seed: int = 1,
    section: str | None = None,
) -> str:
    """Wrap or update a Spectre netlist to execute native Monte Carlo sampling with family plots."""
    n = max(2, min(int(samples), 500))
    var_mode = (variation or "all").lower()
    if var_mode not in ("all", "mismatch", "process"):
        raise HarnessError("E_SIM", f"Invalid Monte Carlo variation mode: {variation!r} (expected all, mismatch, or process)")
    seed_int = int(seed)

    text = base_text
    if section:
        text = re.sub(
            r"(\binclude\b[^\n]*?\bsection\s*=\s*)([A-Za-z0-9_.-]+)",
            rf"\g<1>{section}",
            text,
            flags=re.IGNORECASE,
        )

    # If netlist already has a `montecarlo` analysis statement, update its header parameters cleanly
    mc_hdr_pat = re.compile(r"^(\s*\w+\s+montecarlo\b)([^\{\n]*)(\{)", re.I | re.M)
    m = mc_hdr_pat.search(text)
    if m:
        attrs = m.group(2)
        for k, v in (
            ("numruns", str(n)),
            ("seed", str(seed_int)),
            ("variations", var_mode),
            ("savefamilyplots", "yes"),
        ):
            if re.search(rf"\b{k}\s*=", attrs, re.I):
                attrs = re.sub(rf"(\b{k}\s*=\s*)([^\s]+)", rf"\g<1>{v}", attrs, flags=re.I)
            else:
                attrs = f"{attrs.rstrip()} {k}={v} "
        return text[: m.start()] + f"{m.group(1)}{attrs}{m.group(3)}" + text[m.end() :]

    # Otherwise extract top-level analysis lines (outside subckt / statistics / altergroup blocks)
    # and wrap them inside `vhMc montecarlo ... { ... }`
    kept_lines: list[str] = []
    analysis_lines: list[str] = []
    in_subckt = False
    brace_depth = 0
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = re.sub(r"//.*$", "", raw).strip()
        low = stripped.lower()

        # Track subckt / brace scopes so we never move statements inside subckts or statistics blocks
        if re.match(r"^\s*subckt\b", low):
            in_subckt = True
            kept_lines.append(raw)
            i += 1
            continue
        if in_subckt:
            kept_lines.append(raw)
            if re.match(r"^\s*ends\b", low):
                in_subckt = False
            i += 1
            continue

        open_b = stripped.count("{")
        close_b = stripped.count("}")
        if brace_depth > 0 or open_b > close_b:
            kept_lines.append(raw)
            brace_depth = max(0, brace_depth + open_b - close_b)
            i += 1
            continue

        # Match top-level Spectre analysis line: `<name> <analysis_type> ...`
        parts = stripped.split()
        is_analysis = (
            len(parts) >= 2
            and not stripped.startswith(("*", "//", "."))
            and parts[1].lower() in _ANALYSIS_KW
            and not parts[0].lower() in ("simulator", "parameters", "include", "global", "model", "save", "options")
        )
        if is_analysis:
            block = [raw]
            while block[-1].rstrip().endswith("\\") and i + 1 < len(lines):
                i += 1
                block.append(lines[i])
            analysis_lines.extend(block)
        else:
            kept_lines.append(raw)
        i += 1

    if not analysis_lines:
        raise HarnessError(
            "E_SIM",
            "No top-level Spectre analysis (dc/ac/tran/stb/info) found to wrap in montecarlo.",
        )

    mc_block = [
        "",
        f"vhMc montecarlo numruns={n} seed={seed_int} variations={var_mode} savefamilyplots=yes {{",
        *(f"  {ln.strip()}" for ln in analysis_lines),
        "}",
        "",
    ]
    return "\n".join(kept_lines + mc_block)


def _discover_mc_iterations(run_dir: Path) -> dict[int, list[str]]:
    """Group Spectre Monte Carlo family PSF files in raw/ by 1-based iteration index."""
    raw_dir = run_dir / "raw"
    if not raw_dir.is_dir():
        return {}
    by_iter: dict[int, list[str]] = defaultdict(list)
    for entry in sorted(raw_dir.iterdir()):
        if not entry.is_file():
            continue
        m = _MC_ITER_RE.match(entry.name)
        if not m:
            continue
        idx = int(m.group(2))
        by_iter[idx].append(entry.name)
    return dict(sorted(by_iter.items()))


def _pick_file(files: list[str], suffixes: tuple[str, ...]) -> str | None:
    for suf in suffixes:
        for fn in files:
            if fn.lower().endswith(suf):
                return fn
    return None


def _read_dc_scalar(run_dir: Path, filename: str, signal_expr: str) -> float | None:
    """Read a DC scalar node voltage or differential expression (`vout` or `outp-outn`)."""
    decoded = psf_io.decode(psf_io.result_file(run_dir, filename))
    data = decoded.get("data") or {}

    def _lookup(name: str) -> float | None:
        key = name.strip()
        if key not in data:
            low_map = {k.lower(): k for k in data}
            key = low_map.get(key.lower(), "")
        if not key:
            return None
        val = data[key]
        if isinstance(val, list):
            val = val[0] if val else None
        if isinstance(val, complex):
            val = val.real
        if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
            return float(val)
        return None

    expr = signal_expr.strip()
    if "-" in expr and expr not in data:
        a, _, b = expr.partition("-")
        va, vb = _lookup(a), _lookup(b)
        return (va - vb) if (va is not None and vb is not None) else None
    return _lookup(expr)


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def compute_metric_stats(
    values: list[float],
    *,
    metric: str,
    spec_rule=None,
) -> dict:
    """Compute pure-Python mean, std, percentiles, ±3σ, yield %, and Cpk for one metric."""
    n = len(values)
    if n == 0:
        return {"metric": metric, "count": 0}
    sv = sorted(values)
    mean = sum(sv) / n
    var = sum((x - mean) ** 2 for x in sv) / (n - 1) if n > 1 else 0.0
    std = math.sqrt(max(0.0, var))
    unit = scorecard._METRIC_UNITS.get(metric, "V" if metric.startswith("dc_") else "")

    stat = {
        "metric": metric,
        "unit": unit,
        "count": n,
        "mean": mean,
        "std": std,
        "min": sv[0],
        "p05": _percentile(sv, 5.0),
        "median": _percentile(sv, 50.0),
        "p95": _percentile(sv, 95.0),
        "max": sv[-1],
        "minus_3sigma": mean - 3.0 * std,
        "plus_3sigma": mean + 3.0 * std,
        "mean_fmt": scorecard._fmt_eng(mean, unit),
        "std_fmt": scorecard._fmt_eng(std, unit),
        "min_fmt": scorecard._fmt_eng(sv[0], unit),
        "max_fmt": scorecard._fmt_eng(sv[-1], unit),
        "three_sigma_fmt": f"[{scorecard._fmt_eng(mean - 3.0 * std, unit)}, {scorecard._fmt_eng(mean + 3.0 * std, unit)}]",
    }

    if spec_rule is not None:
        op, target = scorecard._parse_spec_rule(spec_rule)
        if not isinstance(target, bool):
            ftgt = float(target)
            if op == ">=":
                passed = [v for v in sv if v >= ftgt]
                cpk = ((mean - ftgt) / (3.0 * std)) if std > 1e-18 else (99.0 if mean >= ftgt else -99.0)
            elif op == ">":
                passed = [v for v in sv if v > ftgt]
                cpk = ((mean - ftgt) / (3.0 * std)) if std > 1e-18 else (99.0 if mean > ftgt else -99.0)
            elif op == "<=":
                passed = [v for v in sv if v <= ftgt]
                cpk = ((ftgt - mean) / (3.0 * std)) if std > 1e-18 else (99.0 if mean <= ftgt else -99.0)
            elif op == "<":
                passed = [v for v in sv if v < ftgt]
                cpk = ((ftgt - mean) / (3.0 * std)) if std > 1e-18 else (99.0 if mean < ftgt else -99.0)
            else:
                passed = [v for v in sv if abs(v - ftgt) <= max(1e-12, 1e-4 * abs(ftgt))]
                cpk = None
            yld = len(passed) / n * 100.0
            stat.update(
                {
                    "spec_op": op,
                    "spec_target": ftgt,
                    "target_fmt": f"{op} {scorecard._fmt_eng(ftgt, unit)}",
                    "pass_count": len(passed),
                    "fail_count": n - len(passed),
                    "yield_pct": round(yld, 2),
                    "cpk": round(cpk, 2) if cpk is not None else None,
                    "status": "pass" if yld >= 99.0 and (cpk is None or cpk >= 1.33) else ("warn" if yld >= 90.0 else "fail"),
                }
            )
    else:
        stat["status"] = "info"
    return stat


def render_mc_histogram(
    sample_series: dict[str, list[float]],
    stats_by_metric: dict[str, dict],
    out_path: Path,
    *,
    title: str = "Monte Carlo Distribution & Yield",
    overall_yield_pct: float | None = None,
    variation: str = "all",
    samples: int = 0,
) -> Path | None:
    """Render a crisp pure-Pillow multi-panel Monte Carlo histogram + Gaussian overlay PNG."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None

    # Pick up to 4 most informative numeric metrics (prioritize ones with specs)
    candidates = [
        m for m, vals in sample_series.items() if len(vals) >= 2 and m in stats_by_metric and stats_by_metric[m].get("std") is not None
    ]
    candidates.sort(key=lambda m: (0 if "spec_target" in stats_by_metric[m] else 1, m))
    chosen = candidates[:4]
    if not chosen:
        return None

    cols = 1 if len(chosen) == 1 else 2
    rows = 1 if len(chosen) <= 2 else 2
    width = 1400
    header_h = 84
    panel_h = 390
    height = header_h + rows * panel_h + 24

    bg = (250, 251, 253)
    card_bg = (255, 255, 255)
    border = (214, 220, 228)
    grid_c = (234, 238, 244)
    text_c = (26, 32, 44)
    muted_c = (100, 112, 128)
    bar_fill = (66, 133, 212)
    bar_fail = (220, 82, 74)
    gauss_c = (30, 64, 128)
    mean_c = (22, 120, 72)
    sigma_c = (140, 150, 165)
    spec_c = (204, 42, 42)

    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)
    font_title = wave_snap._load_font(wave_snap._image_font(), 22, bold=True) if hasattr(wave_snap, "_image_font") else None
    try:
        from PIL import ImageFont

        font_title = wave_snap._load_font(ImageFont, 22, bold=True)
        font_sub = wave_snap._load_font(ImageFont, 13, bold=False)
        font_head = wave_snap._load_font(ImageFont, 15, bold=True)
        font_axis = wave_snap._load_font(ImageFont, 12, mono=True)
    except Exception:
        from PIL import ImageFont

        font_title = font_sub = font_head = font_axis = ImageFont.load_default()

    # Header (ASCII-safe dash for remote Linux fonts)
    safe_title = title.replace("\u2014", "-").replace("\u2013", "-")
    draw.rectangle((0, 0, width, header_h), fill=(255, 255, 255))
    draw.line((0, header_h - 1, width, header_h - 1), fill=border, width=1)
    draw.text((28, 18), safe_title, fill=text_c, font=font_title)
    sub_parts = [f"N = {samples} samples", f"variations = {variation}"]
    if overall_yield_pct is not None:
        sub_parts.append(f"Overall Yield = {overall_yield_pct:.1f}%")
    draw.text((28, 50), "  |  ".join(sub_parts), fill=muted_c, font=font_sub)

    pad_outer = 24
    gap = 20
    pw = (width - 2 * pad_outer - (cols - 1) * gap) // cols
    ph = panel_h - 16

    for idx, metric in enumerate(chosen):
        r, c = divmod(idx, cols)
        px0 = pad_outer + c * (pw + gap)
        py0 = header_h + 16 + r * panel_h
        px1, py1 = px0 + pw, py0 + ph
        draw.rounded_rectangle((px0, py0, px1, py1), radius=8, fill=card_bg, outline=border, width=1)

        st = stats_by_metric[metric]
        vals = sample_series[metric]
        mean, std = float(st["mean"]), float(st["std"])
        unit = st.get("unit", "")
        spec_op = st.get("spec_op")
        spec_tgt = st.get("spec_target")

        # Panel title & stats subtitle
        m_title = f"{metric}   mean={st['mean_fmt']}   sigma={st['std_fmt']}"
        if st.get("yield_pct") is not None:
            m_title += f"   yield={st['yield_pct']:.1f}%"
            if st.get("cpk") is not None:
                m_title += f"   Cpk={st['cpk']:.2f}"
        draw.text((px0 + 16, py0 + 12), m_title, fill=text_c, font=font_head)
        draw.text(
            (px0 + 16, py0 + 34),
            f"min={st['min_fmt']}   max={st['max_fmt']}   3sigma={st['three_sigma_fmt']}",
            fill=muted_c,
            font=font_axis,
        )

        # Plot box inside panel
        ax0, ay0 = px0 + 56, py0 + 62
        ax1, ay1 = px1 - 24, py1 - 44
        aw, ah = max(10, ax1 - ax0), max(10, ay1 - ay0)
        draw.rectangle((ax0, ay0, ax1, ay1), fill=(252, 253, 255), outline=border, width=1)

        vmin, vmax = min(vals), max(vals)
        if spec_tgt is not None:
            vmin = min(vmin, spec_tgt)
            vmax = max(vmax, spec_tgt)
        span = vmax - vmin
        if span <= 1e-18:
            span = max(abs(mean) * 0.1, 1e-6)
        x_lo = vmin - 0.08 * span
        x_hi = vmax + 0.08 * span

        nbins = max(8, min(18, int(round(math.sqrt(len(vals)) * 2.2))))
        bw_val = (x_hi - x_lo) / nbins
        bins = [0] * nbins
        for v in vals:
            bi = int((v - x_lo) / bw_val)
            bi = max(0, min(nbins - 1, bi))
            bins[bi] += 1
        max_cnt = max(max(bins), 1)

        def to_x(xval: float) -> float:
            return ax0 + ((xval - x_lo) / max(x_hi - x_lo, 1e-30)) * aw

        # Horizontal gridlines
        for g in range(1, 4):
            gy = ay1 - int(ah * g / 4.0)
            draw.line((ax0, gy, ax1, gy), fill=grid_c, width=1)
            draw.text((px0 + 10, gy - 7), f"{int(round(max_cnt * g / 4.0))}", fill=muted_c, font=font_axis)

        # Draw histogram bars
        for bi, cnt in enumerate(bins):
            if cnt == 0:
                continue
            bx0 = to_x(x_lo + bi * bw_val) + 1
            bx1 = to_x(x_lo + (bi + 1) * bw_val) - 1
            mid = x_lo + (bi + 0.5) * bw_val
            failed_bar = False
            if spec_tgt is not None and spec_op:
                if (spec_op in (">=", ">") and mid < spec_tgt) or (spec_op in ("<=", "<") and mid > spec_tgt):
                    failed_bar = True
            bh = (cnt / max_cnt) * (ah * 0.88)
            by0 = ay1 - bh
            draw.rectangle((bx0, by0, max(bx0 + 1, bx1), ay1), fill=bar_fail if failed_bar else bar_fill)

        # Gaussian overlay scaled to histogram peak
        if std > 1e-18:
            g_pts = []
            scale_peak = len(vals) * bw_val / (std * math.sqrt(2.0 * math.pi))
            norm = max(max_cnt, scale_peak)
            for s_i in range(81):
                xv = x_lo + (x_hi - x_lo) * (s_i / 80.0)
                pdf = math.exp(-0.5 * ((xv - mean) / std) ** 2) * scale_peak
                yv = ay1 - (pdf / max(norm, 1e-12)) * (ah * 0.88)
                g_pts.append((to_x(xv), yv))
            draw.line(g_pts, fill=gauss_c, width=2)

        # Mean & ±3σ vertical guides
        mx = to_x(mean)
        draw.line((mx, ay0, mx, ay1), fill=mean_c, width=2)
        for s3 in (mean - 3.0 * std, mean + 3.0 * std):
            if x_lo <= s3 <= x_hi:
                sx = to_x(s3)
                wave_snap._draw_dashed_line(draw, sx, ay0, sx, ay1, sigma_c, width=1, dash=5, gap=5)

        # Spec limit vertical line
        if spec_tgt is not None and x_lo <= spec_tgt <= x_hi:
            tx = to_x(spec_tgt)
            draw.line((tx, ay0, tx, ay1), fill=spec_c, width=2)
            spec_lbl = f"Spec {spec_op} {scorecard._fmt_eng(spec_tgt, unit)}"
            draw.text((min(ax1 - 125, tx + 4), ay0 + 4), spec_lbl, fill=spec_c, font=font_axis)

        # X-axis ticks (5 evenly spaced)
        for t_i in range(5):
            xv = x_lo + (x_hi - x_lo) * (t_i / 4.0)
            tx = to_x(xv)
            draw.line((tx, ay1, tx, ay1 + 5), fill=muted_c, width=1)
            lbl = scorecard._fmt_eng(xv, unit)
            draw.text((max(ax0, min(ax1 - 64, tx - 22)), ay1 + 8), lbl, fill=muted_c, font=font_axis)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG")
    return out_path


def build_mc_review_card(mc_result: dict, *, title: str | None = None) -> dict:
    """Build a Live Stage Review Card summarizing Monte Carlo yield, Cpk, and 3σ bounds."""
    stats = mc_result.get("stats") or []
    overall_yield = mc_result.get("overall_yield_pct")
    n = mc_result.get("completed_samples", 0)
    variation = mc_result.get("variation", "all")

    statuses = [s.get("status", "info") for s in stats]
    if "fail" in statuses or (overall_yield is not None and overall_yield < 90.0):
        overall = "fail"
    elif "warn" in statuses or (overall_yield is not None and overall_yield < 99.0):
        overall = "warn"
    elif overall_yield is not None:
        overall = "pass"
    else:
        overall = "info"

    card_specs = [
        {
            "name": "Monte Carlo Yield",
            "target": f"N={n} ({variation})",
            "measured": f"{overall_yield:.1f}%" if overall_yield is not None else f"{n} samples",
            "margin": (
                f"{mc_result.get('overall_pass_count', 0)}/{n} pass"
                if overall_yield is not None
                else "No spec limits"
            ),
            "status": overall,
        }
    ]
    for s in stats[:5]:
        card_specs.append(
            {
                "name": s["metric"],
                "target": s.get("target_fmt") or "—",
                "measured": f"{s['mean_fmt']} ± {s['std_fmt']}",
                "margin": (
                    f"Yield {s['yield_pct']:.1f}%"
                    + (f" · Cpk {s['cpk']:.2f}" if s.get("cpk") is not None else "")
                    if s.get("yield_pct") is not None
                    else f"3σ {s['three_sigma_fmt']}"
                ),
                "status": s.get("status", "info"),
            }
        )

    tables = [
        {
            "title": f"Monte Carlo Statistical Summary ({n} samples, variations={variation})",
            "columns": ["Metric", "Mean", "Sigma (σ)", "±3σ Range", "Min / Max", "Target", "Yield %", "Cpk"],
            "rows": [
                {
                    "cells": [
                        s["metric"],
                        s["mean_fmt"],
                        s["std_fmt"],
                        s["three_sigma_fmt"],
                        f"{s['min_fmt']} / {s['max_fmt']}",
                        s.get("target_fmt") or "—",
                        f"{s['yield_pct']:.1f}%" if s.get("yield_pct") is not None else "—",
                        f"{s['cpk']:.2f}" if s.get("cpk") is not None else "—",
                    ],
                    "status": s.get("status", "info"),
                }
                for s in stats
            ],
        }
    ]

    notes = list(mc_result.get("warnings") or [])
    if mc_result.get("plot_path"):
        notes.append(f"Distribution histogram saved to {mc_result['plot_path']}")

    summary = f"Run {mc_result.get('run_id', '')} · N={n} ({variation})" + (
        f" · Overall Yield = {overall_yield:.1f}%" if overall_yield is not None else ""
    )
    return {
        "title": title or "Monte Carlo Mismatch & Yield Analysis",
        "subtitle": f"N={n} · variations={variation} · seed={mc_result.get('seed', 1)}",
        "status": overall,
        "summary": summary,
        "specs": card_specs,
        "tables": tables,
        "notes": notes,
    }


def run_monte_carlo(
    jobs,
    work_dir: Path,
    state_dir: Path,
    *,
    input_file: str,
    samples: int = 30,
    variation: str = "all",
    seed: int = 1,
    section: str | None = None,
    ac_signal: str | None = None,
    tran_signal: str | None = None,
    dc_signal: str | None = None,
    audit_op: bool = True,
    spec: dict | str | None = None,
    vds_margin: float = 0.04,
    wait: bool = True,
    timeout: float = 300.0,
    title: str | None = None,
    out_card: Path | None = None,
    out_plot: Path | None = None,
) -> dict:
    """Orchestrate a Spectre Monte Carlo run, parse all iteration PSFs, compute yield/Cpk & render histogram."""
    src = (work_dir / Path(input_file).expanduser()).resolve()
    if not src.is_file():
        raise HarnessError("E_SIM", f"Base netlist not found: {src}")

    spec_dict = {}
    if isinstance(spec, dict):
        spec_dict = spec
    elif isinstance(spec, str) and spec.strip():
        raw = spec.strip()
        spec_dict = json.loads(Path(raw[1:]).expanduser().read_text(encoding="utf-8") if raw.startswith("@") else raw)

    base_text = src.read_text(encoding="utf-8", errors="replace")
    mc_text = generate_mc_netlist(
        base_text,
        samples=samples,
        variation=variation,
        seed=seed,
        section=section,
    )

    mc_id = secrets.token_hex(4)
    mc_dir = state_dir / "mc_runs" / f"mc_{mc_id}"
    mc_dir.mkdir(parents=True, exist_ok=True)
    # Rewrite and stage local non-section include files (e.g. OA DUT subckts) into mc_dir
    mc_text = scorecard.stage_local_includes(mc_text, src.parent, mc_dir)
    # Also stage remaining small sibling include files from src.parent for relative fallback
    for sib in src.parent.iterdir():
        if sib.is_file() and sib != src and sib.suffix.lower() in (".scs", ".spi", ".sp", ".inc", ".cdl", ".lib", ".l"):
            dst_sib = mc_dir / sib.name
            if not dst_sib.exists():
                try:
                    shutil.copy2(sib, dst_sib)
                except OSError:
                    pass
    mc_file = mc_dir / f"mc_{src.name}"
    mc_file.write_text(mc_text, encoding="utf-8")

    submitted = jobs.submit(str(mc_file), detach=True, args=(), engine="spectre")
    run_id = submitted["run_id"]
    if not wait:
        return {
            "mc_id": mc_id,
            "run_id": run_id,
            "waited": False,
            "samples": samples,
            "variation": variation,
            "seed": seed,
        }

    deadline = monotonic() + max(10.0, float(timeout))
    st = jobs.status(run_id)
    while st["state"] in ("queued", "running") and monotonic() < deadline:
        sleep(0.4)
        st = jobs.status(run_id)
    if st["state"] != "succeeded":
        raise HarnessError(
            "E_SIM",
            f"Monte Carlo simulation {run_id} {st['state']}: {st.get('diagnostic') or st.get('error') or ''}",
        )

    run_dir = jobs.root / run_id
    iters = _discover_mc_iterations(run_dir)
    if not iters:
        raise HarnessError(
            "E_SIM",
            f"Monte Carlo run {run_id} finished but produced no iteration PSF files in raw/ "
            "(ensure models include a statistics { mismatch/process } block or pass --section mc).",
        )

    sample_rows: list[dict] = []
    series: dict[str, list[float]] = defaultdict(list)
    sat_pass_count = 0
    op_seen = 0
    warnings: list[str] = []

    for idx, files in iters.items():
        row: dict = {"iteration": idx}
        if ac_signal:
            ac_file = _pick_file(files, (".ac",))
            if ac_file:
                try:
                    acm = scorecard.extract_ac_metrics(run_dir, ac_signal, ac_file, run_id)
                    for k in ("av0_db", "peak_db", "f3db_hz", "ugbw_hz", "pm_deg", "gm_db"):
                        if acm.get(k) is not None:
                            row[k] = acm[k]
                            series[k].append(float(acm[k]))
                except Exception:
                    pass
        if tran_signal:
            tr_file = _pick_file(files, (".tran",))
            if tr_file:
                try:
                    trm = scorecard.extract_tran_metrics(run_dir, tran_signal, tr_file, run_id)
                    for k in ("v_pp_v", "sr_pos_v_us", "sr_neg_v_us", "overshoot_pct", "settling_1pct_s"):
                        if trm.get(k) is not None:
                            row[k] = trm[k]
                            series[k].append(float(trm[k]))
                except Exception:
                    pass
        if dc_signal:
            dc_file = _pick_file(files, (".dc",))
            if dc_file:
                try:
                    val = _read_dc_scalar(run_dir, dc_file, dc_signal)
                    if val is not None:
                        k = f"dc_{re.sub(r'[^A-Za-z0-9_]+', '_', dc_signal.strip())}"
                        row[k] = val
                        series[k].append(val)
                except Exception:
                    pass
        if audit_op:
            op_file = _pick_file(files, ("dcopinfo.info", "opinfo.info", ".info"))
            if op_file:
                try:
                    _, devices = psf_query.operating_points(run_dir, op_file)
                    audit = scorecard.audit_mos_op(devices, vds_margin=float(vds_margin), label=f"mc_{idx}")
                    if audit["mos_count"] > 0:
                        op_seen += 1
                        row["all_sat"] = audit["all_sat"]
                        if audit["all_sat"]:
                            sat_pass_count += 1
                        if audit.get("min_headroom_v") is not None:
                            row["min_headroom_v"] = audit["min_headroom_v"]
                            series["min_headroom_v"].append(float(audit["min_headroom_v"]))
                        if audit.get("idd_a") is not None:
                            row["idd_a"] = audit["idd_a"]
                            series["idd_a"].append(float(audit["idd_a"]))
                except Exception:
                    pass
        sample_rows.append(row)

    stats_list = []
    stats_by_metric = {}
    for metric, vals in sorted(series.items()):
        s = compute_metric_stats(vals, metric=metric, spec_rule=spec_dict.get(metric))
        stats_list.append(s)
        stats_by_metric[metric] = s
        if s.get("std", 0.0) == 0.0 and len(vals) >= 3:
            warnings.append(
                f"Metric '{metric}' had zero variance across {len(vals)} samples — verify PDK statistical/mismatch models are enabled."
            )

    # Compute overall yield across ALL spec constraints simultaneously
    overall_yield_pct = None
    overall_pass_count = None
    if spec_dict and sample_rows:
        passed_all = 0
        for row in sample_rows:
            evals = scorecard.evaluate_specs(row, spec_dict)
            if evals and all(e["status"] != "fail" for e in evals):
                passed_all += 1
        overall_pass_count = passed_all
        overall_yield_pct = round(passed_all / len(sample_rows) * 100.0, 2)

    plot_dst = out_plot if out_plot is not None else (mc_dir / "mc_histogram.png")
    rendered_plot = render_mc_histogram(
        series,
        stats_by_metric,
        plot_dst,
        title=title or f"Monte Carlo Distribution — {src.name}",
        overall_yield_pct=overall_yield_pct,
        variation=variation,
        samples=len(sample_rows),
    )

    result = {
        "mc_id": mc_id,
        "run_id": run_id,
        "waited": True,
        "requested_samples": samples,
        "completed_samples": len(sample_rows),
        "variation": variation,
        "seed": seed,
        "section": section,
        "overall_yield_pct": overall_yield_pct,
        "overall_pass_count": overall_pass_count,
        "op_sat_yield_pct": round(sat_pass_count / op_seen * 100.0, 2) if op_seen else None,
        "stats": stats_list,
        "warnings": warnings,
        "plot_path": str(rendered_plot) if rendered_plot else None,
        "sample_preview": sample_rows[:10],
    }
    card = build_mc_review_card(result, title=title or f"Monte Carlo Yield — {src.name}")
    result["card"] = card
    if out_card is not None:
        out_card.parent.mkdir(parents=True, exist_ok=True)
        out_card.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
        result["card_path"] = str(out_card)
    return result
