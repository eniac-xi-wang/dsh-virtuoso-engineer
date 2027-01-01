"""High-DPI deterministic OA schematic renderer (zero X11 / schPlot dependency).

Consumes raw geometry from `vhSchematicGeo(lib, cell, view)` and renders a clean,
publication-grade schematic PNG with authentic device glyphs (NMOS/PMOS, R, C, L,
sources, hierarchical subcircuit blocks), wires, junction dots, I/O ports, and
directional net-flag labels that never get buried under inflated CDF bounding boxes.
"""

import math
import re
from collections import Counter
from io import BytesIO
from pathlib import Path

from ..core.protocol import Artifact, HarnessError
from .wave_snap import _FONT_BOLD, _FONT_MONO, _FONT_REGULAR

_THEMES = {
    "light": {
        "bg": "#ffffff",
        "surface": "#fcfcfd",
        "grid": "#f1f5f9",
        "border": "#cbd5e1",
        "rule": "#e2e8f0",
        "text_pri": "#0f172a",
        "text_sec": "#334155",
        "text_muted": "#64748b",
        "wire": "#1d6fb8",
        "junction": "#1d6fb8",
        "device_fill": "#f8fafc",
        "device_stroke": "#1e293b",
        "nmos_accent": "#0369a1",
        "pmos_accent": "#7c3aed",
        "subckt_fill": "#f1f5f9",
        "subckt_stroke": "#0f172a",
        "pin_fill": "#fef2f2",
        "pin_stroke": "#dc2626",
        "label_bg": (255, 255, 255, 232),
        "label_border": (203, 213, 225, 210),
        "param_fg": "#0f766e",
        "net_fg": "#1d4ed8",
        "net_vdd_fg": "#b91c1c",
        "net_vdd_bg": (254, 242, 242, 235),
        "net_vdd_border": (252, 165, 165, 220),
        "net_gnd_fg": "#475569",
        "net_gnd_bg": (241, 245, 249, 235),
        "net_gnd_border": (148, 163, 184, 210),
    },
    "dark": {
        "bg": "#111214",
        "surface": "#16181d",
        "grid": "#1e222a",
        "border": "#3a404d",
        "rule": "#2a2e38",
        "text_pri": "#eef1f6",
        "text_sec": "#b7beca",
        "text_muted": "#7e8694",
        "wire": "#60a5fa",
        "junction": "#60a5fa",
        "device_fill": "#1e222b",
        "device_stroke": "#cbd5e1",
        "nmos_accent": "#38bdf8",
        "pmos_accent": "#c084fc",
        "subckt_fill": "#1d2430",
        "subckt_stroke": "#94a3b8",
        "pin_fill": "#3b171c",
        "pin_stroke": "#f87171",
        "label_bg": (22, 25, 31, 232),
        "label_border": (68, 76, 92, 210),
        "param_fg": "#5eead4",
        "net_fg": "#93c5fd",
        "net_vdd_fg": "#fca5a5",
        "net_vdd_bg": (69, 26, 26, 230),
        "net_vdd_border": (185, 28, 28, 210),
        "net_gnd_fg": "#cbd5e1",
        "net_gnd_bg": (38, 43, 54, 230),
        "net_gnd_border": (90, 100, 120, 210),
    },
}


def _deps():
    try:
        from PIL import Image, ImageDraw, ImageFont

        return Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise HarnessError("E_RENDER", f"Install Pillow for schematic snapshots: {exc}") from exc


def _load_font(ImageFont, size: int, *, bold=False, mono=False):
    candidates = _FONT_MONO if mono else (_FONT_BOLD if bold else _FONT_REGULAR)
    for path in candidates:
        if "/" in path and not Path(path).is_file():
            continue
        try:
            return ImageFont.truetype(path, max(8, size))
        except OSError:
            continue
    return ImageFont.load_default(max(8, size))


def _classify_device(lib: str, cell: str, terms: list) -> str:
    low = cell.lower()
    tset = {str(t[0]).upper() for t in (terms or []) if t}
    if any(k in low for k in ("nch", "nmos", "nfet")) or (
        {"D", "G", "S"}.issubset(tset) and low.startswith("n")
    ):
        return "nmos"
    if any(k in low for k in ("pch", "pmos", "pfet")) or (
        {"D", "G", "S"}.issubset(tset) and low.startswith("p")
    ):
        return "pmos"
    if low in ("res", "resistor", "rppoly", "rnpoly") or low.startswith(
        ("res", "rppoly", "rnpoly", "rpod", "rndiff", "rm1", "rm2")
    ):
        return "res"
    if low in ("cap", "capacitor", "mimcap", "momcap") or low.startswith(
        ("cap", "mim", "mom", "ncap", "pcap")
    ):
        return "cap"
    if low in ("ind", "inductor") or low.startswith("ind"):
        return "ind"
    if low in ("vdc", "vsin", "vpulse", "vpwl", "vsource", "idc", "isin", "ipulse", "isource"):
        return "source"
    if low in ("gnd", "vdd", "vss", "noconn", "ipin", "opin", "iopin"):
        return "supply"
    if lib not in ("analogLib", "basic") and len(terms or []) >= 2:
        return "subckt"
    return "generic"


def _net_style(net_name: str, pal: dict):
    low = str(net_name or "").strip().lower()
    if low.startswith(("vdd", "avdd", "dvdd", "vcc", "vp", "vsup")):
        return pal["net_vdd_fg"], pal["net_vdd_bg"], pal["net_vdd_border"]
    if low in ("gnd", "gnd!", "0") or low.startswith(("vss", "avss", "dvss")):
        return pal["net_gnd_fg"], pal["net_gnd_bg"], pal["net_gnd_border"]
    return pal["net_fg"], pal["label_bg"], pal["label_border"]


def _rects_overlap(a, b, pad=1):
    return not (a[2] + pad < b[0] or a[0] - pad > b[2] or a[3] + pad < b[1] or a[1] - pad > b[3])


def _place_badge(
    draw,
    text,
    ux,
    vy,
    font,
    *,
    fg,
    bg,
    border,
    placed,
    max_w,
    max_h,
    scale,
    anchor_offsets=None,
    force=False,
):
    if not text:
        return False
    tb = draw.textbbox((0, 0), text, font=font)
    pad_x, pad_y = 3 * scale, 1.5 * scale
    tw = (tb[2] - tb[0]) + 2 * pad_x
    th = (tb[3] - tb[1]) + 2 * pad_y
    step_y = th + 2 * scale
    step_x = tw * 0.55 + 5 * scale
    offsets = anchor_offsets or [
        (0, 0),
        (0, -step_y),
        (0, step_y),
        (step_x, 0),
        (-step_x, 0),
        (step_x, -step_y),
        (-step_x, -step_y),
        (step_x, step_y),
        (-step_x, step_y),
        (0, -2 * step_y),
        (0, 2 * step_y),
    ]
    chosen = None
    for dx, dy in offsets:
        cx = min(max(ux + dx, tw / 2 + 3 * scale), max_w - tw / 2 - 3 * scale)
        cy = min(max(vy + dy, th / 2 + 3 * scale), max_h - th / 2 - 3 * scale)
        rect = (cx - tw / 2, cy - th / 2, cx + tw / 2, cy + th / 2)
        if not any(_rects_overlap(rect, prev, pad=scale) for prev in placed):
            chosen = (cx, cy, rect)
            break
    if chosen is None:
        if not force:
            return False
        dx, dy = offsets[0]
        cx = min(max(ux + dx, tw / 2 + 3 * scale), max_w - tw / 2 - 3 * scale)
        cy = min(max(vy + dy, th / 2 + 3 * scale), max_h - th / 2 - 3 * scale)
        chosen = (cx, cy, (cx - tw / 2, cy - th / 2, cx + tw / 2, cy + th / 2))
    cx, cy, rect = chosen
    placed.append(rect)
    draw.rectangle(rect, fill=bg, outline=border, width=max(1, scale // 2))
    draw.text((cx, cy), text, font=font, fill=fg, anchor="mm")
    return True


def _tight_device_bounds(inst, kind: str):
    """Return tight OA-coordinate bounding box based on real terminal coordinates when available.

    In Cadence OA, `inst~>bBox` includes huge invisible CDF annotation text boxes that are
    3-5x larger than the actual transistor symbol and would cover short wire stubs.
    """
    _iname, _ilib, _icell, _iview, ixy, _orient, ibox, terms, _params = inst
    pts = [
        (float(t[2][0]), float(t[2][1]))
        for t in (terms or [])
        if isinstance(t[2], list) and len(t[2]) == 2
    ]
    if kind in ("nmos", "pmos", "res", "cap", "ind", "source") and len(pts) >= 2:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        if x1 - x0 < 0.14:
            mid = (x0 + x1) / 2.0
            x0, x1 = mid - 0.09, mid + 0.09
        if y1 - y0 < 0.14:
            mid = (y0 + y1) / 2.0
            y0, y1 = mid - 0.09, mid + 0.09
        return x0, y0, x1, y1
    if isinstance(ibox, list) and len(ibox) == 2:
        return (
            float(ibox[0][0]),
            float(ibox[0][1]),
            float(ibox[1][0]),
            float(ibox[1][1]),
        )
    cx0, cy0 = float(ixy[0]), float(ixy[1])
    return cx0 - 0.25, cy0 - 0.25, cx0 + 0.25, cy0 + 0.25


def _extract_bounds(raw_bbox, insts, wires, pins):
    xs, ys = [], []
    for inst in insts:
        kind = _classify_device(inst[1], inst[2], inst[7])
        bx0, by0, bx1, by1 = _tight_device_bounds(inst, kind)
        xs.extend([bx0, bx1])
        ys.extend([by0, by1])
    for pts, _ in wires:
        for pt in pts or []:
            xs.append(float(pt[0]))
            ys.append(float(pt[1]))
    for pin in pins:
        center = pin[3]
        if isinstance(center, list) and len(center) == 2:
            xs.append(float(center[0]))
            ys.append(float(center[1]))
    if (not xs or not ys) and isinstance(raw_bbox, list) and len(raw_bbox) == 2:
        xs = [float(raw_bbox[0][0]), float(raw_bbox[1][0])]
        ys = [float(raw_bbox[0][1]), float(raw_bbox[1][1])]
    if not xs or not ys:
        return -1.0, -1.0, 1.0, 1.0
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    dx = max(x1 - x0, 1.0)
    dy = max(y1 - y0, 1.0)
    pad_x = max(dx * 0.08, 0.85)
    pad_y = max(dy * 0.09, 0.85)
    return x0 - pad_x, y0 - pad_y, x1 + pad_x, y1 + pad_y


def _trim_num_str(val: str) -> str:
    s = str(val).strip()
    m = re.fullmatch(r"([+-]?\d+)\.(\d*?)0+([A-Za-zµΩ%]*)", s)
    if m:
        whole, frac, unit = m.group(1), m.group(2), m.group(3)
        return f"{whole}.{frac}{unit}" if frac else f"{whole}{unit}"
    return s


def _format_inst_params(kind: str, params: list) -> str:
    if not params:
        return ""
    pm = {str(k).lower(): _trim_num_str(v) for k, v in params if v not in (None, "")}
    parts: list[str] = []
    if kind in ("nmos", "pmos"):
        w_tot = pm.get("wf") or pm.get("w")
        l_val = pm.get("l")
        nf_val = pm.get("fingers") or pm.get("nf")
        m_val = pm.get("m") or pm.get("simm")
        if w_tot:
            parts.append(f"W={w_tot}")
        if l_val:
            parts.append(f"L={l_val}")
        if nf_val and nf_val not in ("1", "1.0"):
            parts.append(f"nf={nf_val}")
        if m_val and m_val not in ("1", "1.0"):
            parts.append(f"m={m_val}")
    elif kind == "res":
        for key, lbl in (("r", "R"), ("w", "w"), ("l", "l"), ("m", "m")):
            if key in pm and not (key == "m" and pm[key] in ("1", "1.0")):
                parts.append(f"{lbl}={pm[key]}")
    elif kind == "cap":
        for key, lbl in (("c", "C"), ("w", "w"), ("l", "l"), ("m", "m")):
            if key in pm and not (key == "m" and pm[key] in ("1", "1.0")):
                parts.append(f"{lbl}={pm[key]}")
    if not parts:
        parts = [f"{k}={_trim_num_str(v)}" for k, v in params[:3] if v not in (None, "")]
    p_str = " ".join(parts)
    return p_str if len(p_str) <= 28 else p_str[:26] + ".."


def render(
    lib: str,
    cell: str,
    view: str,
    geo_raw,
    *,
    theme: str = "light",
    show_params: bool = True,
    show_labels: bool = True,
) -> Artifact:
    """Render high-DPI schematic PNG from `vhSchematicGeo` payload."""
    Image, ImageDraw, ImageFont = _deps()
    pal = _THEMES.get(theme, _THEMES["light"])

    cv_type, raw_bbox, insts, wires, labels, pins = geo_raw
    insts = list(insts or [])
    wires = list(wires or [])
    labels = list(labels or [])
    pins = list(pins or [])

    x0, y0, x1, y1 = _extract_bounds(raw_bbox, insts, wires, pins)
    dx, dy = x1 - x0, y1 - y0

    max_w, max_h = 1680, 1080
    zoom = min(max_w / dx, max_h / dy)
    pw, ph = max(680, round(dx * zoom)), max(480, round(dy * zoom))
    margin_x = 30
    top_bar = 52
    bot_bar = 28
    width = pw + 2 * margin_x
    height = top_bar + ph + bot_bar
    scale = 2

    img = Image.new("RGB", (width * scale, height * scale), pal["bg"])
    draw = ImageDraw.Draw(img, "RGBA")
    fonts = {}

    def font(size: float, *, bold=False, mono=False):
        key = (size, bold, mono)
        if key not in fonts:
            fonts[key] = _load_font(ImageFont, round(size * scale), bold=bold, mono=mono)
        return fonts[key]

    real_insts = [
        i for i in insts if not (i[1] == "basic" and str(i[2]).lower() in ("ipin", "opin", "iopin"))
    ]

    # Header bar
    draw.text(
        (margin_x * scale, 24 * scale),
        f"Schematic: {cell} ({view})",
        font=font(16, bold=True),
        fill=pal["text_pri"],
        anchor="lm",
    )
    meta = f"{lib}  |  {len(real_insts)} devices  |  {len(pins)} pins  |  {len(wires)} wires"
    draw.text(
        ((width - margin_x) * scale, 24 * scale),
        meta,
        font=font(11, mono=True),
        fill=pal["text_muted"],
        anchor="rm",
    )
    draw.line(
        (margin_x * scale, 44 * scale, (width - margin_x) * scale, 44 * scale),
        fill=pal["rule"],
        width=scale,
    )

    canvas = Image.new("RGB", (pw * scale, ph * scale), pal["surface"])
    cd = ImageDraw.Draw(canvas, "RGBA")

    def sx(x: float) -> float:
        return (x - x0) / dx * pw * scale

    def sy(y: float) -> float:
        return (y1 - y) / dy * ph * scale

    # Subtle schematic grid
    grid_step = max(0.5, 2 ** round(math.log2(max(dx, dy) / 24)))
    gx = math.ceil(x0 / grid_step) * grid_step
    while gx <= x1:
        px = sx(gx)
        cd.line((px, 0, px, ph * scale), fill=pal["grid"], width=max(1, scale // 2))
        gx += grid_step
    gy = math.ceil(y0 / grid_step) * grid_step
    while gy <= y1:
        py = sy(gy)
        cd.line((0, py, pw * scale, py), fill=pal["grid"], width=max(1, scale // 2))
        gy += grid_step

    # 1. Draw wires & detect junction points (3+ incident endpoints)
    endpoint_counts = Counter()
    wire_w = max(2, round(1.8 * scale))
    short_wire_count = 0
    for pts, _net in wires:
        if not pts or len(pts) < 2:
            continue
        pix_pts = [(sx(float(p[0])), sy(float(p[1]))) for p in pts]
        cd.line(pix_pts, fill=pal["wire"], width=wire_w, joint="curve")
        seg_len = sum(
            math.hypot(float(pts[k + 1][0]) - float(pts[k][0]), float(pts[k + 1][1]) - float(pts[k][1]))
            for k in range(len(pts) - 1)
        )
        if seg_len < 0.65:
            short_wire_count += 1
        for p in pts:
            endpoint_counts[(round(float(p[0]), 4), round(float(p[1]), 4))] += 1

    jr = 3.0 * scale
    for (jx, jy), cnt in endpoint_counts.items():
        if cnt >= 3:
            px, py = sx(jx), sy(jy)
            cd.ellipse((px - jr, py - jr, px + jr, py + jr), fill=pal["junction"])

    is_stub_connected = len(wires) > 0 and short_wire_count >= len(wires) * 0.6
    placed_labels = []
    drawn_stub_nets = set()

    # 2. Draw devices using tight terminal geometry (never covering wire stubs!)
    for inst in real_insts:
        iname, ilib, icell, _iview, _ixy, orient, _ibox, terms, params = inst
        kind = _classify_device(ilib, icell, terms)
        bx0, by0, bx1, by1 = _tight_device_bounds(inst, kind)
        rx0, ry0 = min(sx(bx0), sx(bx1)), min(sy(by0), sy(by1))
        rx1, ry1 = max(sx(bx0), sx(bx1)), max(sy(by0), sy(by1))
        mx, my = (rx0 + rx1) / 2.0, (ry0 + ry1) / 2.0
        bw, bh = max(rx1 - rx0, 12 * scale), max(ry1 - ry0, 14 * scale)
        gx0, gx1 = mx - bw / 2.0, mx + bw / 2.0
        gy0, gy1 = my - bh / 2.0, my + bh / 2.0
        stroke_w = max(2, round(1.6 * scale))

        # Exact pixel terminal coordinates for orientation- and PDK-exact glyph placement
        term_pix = {}
        for tname, _tnet, tcenter in terms or []:
            if isinstance(tcenter, list) and len(tcenter) == 2:
                term_pix[str(tname).upper()] = (sx(float(tcenter[0])), sy(float(tcenter[1])))

        if kind in ("nmos", "pmos"):
            accent = pal["nmos_accent"] if kind == "nmos" else pal["pmos_accent"]
            p_g = term_pix.get("G")
            p_d = term_pix.get("D")
            p_s = term_pix.get("S")
            p_b = term_pix.get("B")
            if p_g and p_d and p_s and math.hypot(p_d[0] - p_s[0], p_d[1] - p_s[1]) > 1e-3:
                ds_mid = ((p_d[0] + p_s[0]) / 2.0, (p_d[1] + p_s[1]) / 2.0)
                ds_len = math.hypot(p_d[0] - p_s[0], p_d[1] - p_s[1])
                u_ds = ((p_d[0] - p_s[0]) / ds_len, (p_d[1] - p_s[1]) / ds_len)
                vg_raw = (p_g[0] - ds_mid[0], p_g[1] - ds_mid[1])
                g_proj = vg_raw[0] * u_ds[0] + vg_raw[1] * u_ds[1]
                vg_perp = (vg_raw[0] - g_proj * u_ds[0], vg_raw[1] - g_proj * u_ds[1])
                g_span = math.hypot(vg_perp[0], vg_perp[1])
                if g_span > 1e-3:
                    u_g = (vg_perp[0] / g_span, vg_perp[1] / g_span)
                else:
                    flip_x = str(orient or "R0").upper() in ("MY", "R180")
                    u_g = (1.0, 0.0) if flip_x else (-1.0, 0.0)
                    g_span = max(bw * 0.85, 10.0 * scale)
                half_ds = ds_len / 2.0
            else:
                # Fallback when a custom symbol omits named D/G/S pin coords
                ori = str(orient or "R0").upper()
                flip_x = ori in ("MY", "R180")
                flip_y = ori in ("MX", "R180")
                ds_x = gx0 if flip_x else gx1
                g_x = gx1 if flip_x else gx0
                if (kind == "pmos") ^ flip_y:
                    p_s, p_d = (ds_x, gy0), (ds_x, gy1)
                else:
                    p_d, p_s = (ds_x, gy0), (ds_x, gy1)
                p_g = (g_x, my)
                p_b = (ds_x, my)
                ds_mid = (ds_x, my)
                ds_len = max(bh, 14.0 * scale)
                u_ds = ((p_d[0] - p_s[0]) / ds_len, (p_d[1] - p_s[1]) / ds_len)
                u_g = (1.0, 0.0) if flip_x else (-1.0, 0.0)
                g_span = max(bw, 12.0 * scale)
                g_proj = 0.0
                half_ds = ds_len / 2.0

            def _pt(ag: float, ads: float) -> tuple[float, float]:
                return (
                    ds_mid[0] + ag * u_g[0] + ads * u_ds[0],
                    ds_mid[1] + ag * u_g[1] + ads * u_ds[1],
                )

            chan_g = g_span * 0.44
            gate_g = g_span * 0.62
            lead_ds = half_ds * 0.56
            chan_ext = half_ds * 0.74
            # Tight inner backing halo so grid lines don't cut through gate/channel
            halo = [
                _pt(gate_g + g_span * 0.08, -chan_ext),
                _pt(chan_g - g_span * 0.10, -chan_ext),
                _pt(chan_g - g_span * 0.10, chan_ext),
                _pt(gate_g + g_span * 0.08, chan_ext),
            ]
            cd.polygon(halo, fill=pal["surface"])
            # Gate plate & channel bar
            cd.line((_pt(gate_g, -lead_ds), _pt(gate_g, lead_ds)), fill=accent, width=stroke_w)
            cd.line((_pt(chan_g, -chan_ext), _pt(chan_g, chan_ext)), fill=pal["device_stroke"], width=stroke_w)
            # Gate lead + PMOS inversion bubble (always facing actual Gate terminal p_g)
            if kind == "pmos":
                br = max(2.0 * scale, min(3.2 * scale, g_span * 0.16))
                bc = _pt(gate_g + br, g_proj)
                cd.ellipse((bc[0] - br, bc[1] - br, bc[0] + br, bc[1] + br), outline=accent, width=max(1, scale))
                g_edge = _pt(gate_g + 2.0 * br, g_proj)
                if g_span > gate_g + 2.0 * br + 0.5:
                    cd.line((p_g, g_edge), fill=accent, width=stroke_w)
            else:
                cd.line((p_g, _pt(gate_g, g_proj)), fill=accent, width=stroke_w)
            # Drain & Source leads landing with 0 px offset on exact OA pins p_d and p_s
            d_corner = _pt(0.0, lead_ds)
            s_corner = _pt(0.0, -lead_ds)
            cd.line((_pt(chan_g, lead_ds), d_corner, p_d), fill=pal["device_stroke"], width=stroke_w)
            cd.line((_pt(chan_g, -lead_ds), s_corner, p_s), fill=pal["device_stroke"], width=stroke_w)
            # Bulk tap landing on exact OA pin p_b
            if p_b:
                vb = (p_b[0] - ds_mid[0], p_b[1] - ds_mid[1])
                b_proj = vb[0] * u_ds[0] + vb[1] * u_ds[1]
                cd.line((_pt(chan_g, b_proj), p_b), fill=pal["text_muted"], width=max(1, scale))
            # Source current-direction arrowhead (always on real Source arm -lead_ds)
            ah = max(2.1 * scale, min(3.8 * scale, g_span * 0.18))
            if kind == "nmos":
                # Outward from channel toward Source (-u_g)
                tip = _pt(ah * 0.20, -lead_ds)
                b1 = _pt(ah * 1.45, -lead_ds - ah * 0.60)
                b2 = _pt(ah * 1.45, -lead_ds + ah * 0.60)
            else:
                # Inward from Source toward channel (+u_g)
                tip = _pt(chan_g - ah * 0.15, -lead_ds)
                b1 = _pt(chan_g - ah * 1.40, -lead_ds - ah * 0.60)
                b2 = _pt(chan_g - ah * 1.40, -lead_ds + ah * 0.60)
            cd.polygon([tip, b1, b2], fill=accent)
        elif kind == "res":
            pin_vals = list(term_pix.values())
            if len(pin_vals) >= 2 and math.hypot(pin_vals[1][0] - pin_vals[0][0], pin_vals[1][1] - pin_vals[0][1]) > 1e-3:
                p0, p1 = pin_vals[0], pin_vals[1]
            else:
                p0, p1 = (mx, gy0), (mx, gy1)
            r_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            ur = ((p1[0] - p0[0]) / r_len, (p1[1] - p0[1]) / r_len)
            vr = (-ur[1], ur[0])
            amp = max(min(bw, bh) * 0.26, 4.2 * scale)
            pts = []
            steps = 6
            for k in range(steps + 1):
                t = 0.14 + 0.72 * (k / steps)
                off = ((-1) ** k) * amp if 0 < k < steps else 0.0
                pts.append((p0[0] + ur[0] * r_len * t + vr[0] * off, p0[1] + ur[1] * r_len * t + vr[1] * off))
            cd.line((p0, pts[0]), fill=pal["device_stroke"], width=stroke_w)
            cd.line(pts, fill=pal["device_stroke"], width=stroke_w)
            cd.line((pts[-1], p1), fill=pal["device_stroke"], width=stroke_w)
        elif kind == "cap":
            pin_vals = list(term_pix.values())
            if len(pin_vals) >= 2 and math.hypot(pin_vals[1][0] - pin_vals[0][0], pin_vals[1][1] - pin_vals[0][1]) > 1e-3:
                p0, p1 = pin_vals[0], pin_vals[1]
            else:
                p0, p1 = (mx, gy0), (mx, gy1)
            c_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            uc = ((p1[0] - p0[0]) / c_len, (p1[1] - p0[1]) / c_len)
            vc = (-uc[1], uc[0])
            cm = ((p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0)
            gap = min(3.5 * scale, c_len * 0.14)
            pw_c = max(min(bw, bh) * 0.40, 6.0 * scale)
            pl0 = (cm[0] - uc[0] * gap, cm[1] - uc[1] * gap)
            pl1 = (cm[0] + uc[0] * gap, cm[1] + uc[1] * gap)
            cd.line(((pl0[0] - vc[0] * pw_c, pl0[1] - vc[1] * pw_c), (pl0[0] + vc[0] * pw_c, pl0[1] + vc[1] * pw_c)), fill=pal["device_stroke"], width=stroke_w + 1)
            cd.line(((pl1[0] - vc[0] * pw_c, pl1[1] - vc[1] * pw_c), (pl1[0] + vc[0] * pw_c, pl1[1] + vc[1] * pw_c)), fill=pal["device_stroke"], width=stroke_w + 1)
            cd.line((p0, pl0), fill=pal["device_stroke"], width=stroke_w)
            cd.line((pl1, p1), fill=pal["device_stroke"], width=stroke_w)
        elif kind == "source":
            r = min(bw, bh) * 0.38
            cd.ellipse((mx - r, my - r, mx + r, my + r), fill=pal["device_fill"], outline=pal["device_stroke"], width=stroke_w)
            cd.text((mx, my), "S", font=font(9, bold=True), fill=pal["text_pri"], anchor="mm")
        elif kind == "subckt":
            cd.rounded_rectangle(
                (gx0, gy0, gx1, gy1),
                radius=5 * scale,
                fill=pal["subckt_fill"],
                outline=pal["subckt_stroke"],
                width=stroke_w + 1,
            )
            cd.text((mx, my), icell[:20], font=font(10, bold=True), fill=pal["text_pri"], anchor="mm")
        else:
            cd.rectangle((gx0, gy0, gx1, gy1), fill=pal["device_fill"], outline=pal["device_stroke"], width=stroke_w)

        # Reserve tight glyph box (only symbol area, NOT wire stub region)
        placed_labels.append((gx0 - 2 * scale, gy0 - 2 * scale, gx1 + 2 * scale, gy1 + 2 * scale))

        # Terminal dots + clean directional net flags on stub-connected schematics
        term_map = {}
        for tname, tnet, tcenter in terms or []:
            term_map[str(tname).upper()] = (tnet, tcenter)
            if isinstance(tcenter, list) and len(tcenter) == 2:
                tx, ty = sx(float(tcenter[0])), sy(float(tcenter[1]))
                tr = 2.0 * scale
                cd.ellipse((tx - tr, ty - tr, tx + tr, ty + tr), fill=pal["wire"])

        if show_labels and is_stub_connected and kind in ("nmos", "pmos", "res", "cap"):
            lbl_font = font(7.5, mono=True)
            s_net = term_map.get("S", (None, None))[0]
            for tname, tnet, tcenter in terms or []:
                if not tnet or not (isinstance(tcenter, list) and len(tcenter) == 2):
                    continue
                tk = str(tname).upper()
                # Skip redundant Bulk label when Bulk == Source (keeps MOS uncluttered)
                if tk == "B" and s_net and str(tnet) == str(s_net):
                    continue
                tx, ty = sx(float(tcenter[0])), sy(float(tcenter[1]))
                fg, bg, bdr = _net_style(tnet, pal)
                if tk in ("D", "PLUS", "S", "MINUS"):
                    if ty <= my:
                        ux, vy = tx, min(ty, gy0) - 10 * scale
                        offs = [(0, 0), (14 * scale, 0), (-14 * scale, 0), (0, -9 * scale)]
                    else:
                        ux, vy = tx, max(ty, gy1) + 10 * scale
                        offs = [(0, 0), (14 * scale, 0), (-14 * scale, 0), (0, 9 * scale)]
                elif tk == "G":
                    if tx <= mx:
                        ux, vy = min(tx, gx0) - 18 * scale, ty
                        offs = [(0, 0), (-8 * scale, 0), (0, -8 * scale), (0, 8 * scale)]
                    else:
                        ux, vy = max(tx, gx1) + 18 * scale, ty
                        offs = [(0, 0), (8 * scale, 0), (0, -8 * scale), (0, 8 * scale)]
                else:
                    if tx >= mx:
                        ux, vy = max(tx, gx1) + 16 * scale, ty
                        offs = [(0, 0), (8 * scale, 0), (0, 8 * scale), (0, -8 * scale)]
                    else:
                        ux, vy = min(tx, gx0) - 16 * scale, ty
                        offs = [(0, 0), (-8 * scale, 0), (0, 8 * scale), (0, -8 * scale)]
                _place_badge(
                    cd,
                    str(tnet)[:12],
                    ux,
                    vy,
                    lbl_font,
                    fg=fg,
                    bg=bg,
                    border=bdr,
                    placed=placed_labels,
                    max_w=pw * scale,
                    max_h=ph * scale,
                    scale=scale,
                    anchor_offsets=offs,
                )
                drawn_stub_nets.add((round(tx / (24 * scale)), round(ty / (24 * scale)), str(tnet)))

        # Instance name badge placed cleanly to top-right / above without colliding with Drain net flag
        name_y = gy0 - (22 * scale if (show_labels and is_stub_connected and kind in ("nmos", "pmos", "res", "cap")) else 10 * scale)
        _place_badge(
            cd,
            str(iname),
            mx,
            name_y,
            font(8.8, bold=True, mono=True),
            fg=pal["text_pri"],
            bg=pal["label_bg"],
            border=pal["label_border"],
            placed=placed_labels,
            max_w=pw * scale,
            max_h=ph * scale,
            scale=scale,
            force=True,
        )

        if show_params and params:
            p_str = _format_inst_params(kind, params)
            if p_str:
                param_y = gy1 + (21 * scale if (show_labels and is_stub_connected and kind in ("nmos", "pmos", "res", "cap")) else 10 * scale)
                _place_badge(
                    cd,
                    p_str,
                    mx,
                    param_y,
                    font(7.5, mono=True),
                    fg=pal["param_fg"],
                    bg=pal["label_bg"],
                    border=pal["label_border"],
                    placed=placed_labels,
                    max_w=pw * scale,
                    max_h=ph * scale,
                    scale=scale,
                )

    # 3. Draw schematic I/O pins
    for pname, _pdir, _pnet, pcenter, _pbox in pins:
        if not (isinstance(pcenter, list) and len(pcenter) == 2):
            continue
        px, py = sx(float(pcenter[0])), sy(float(pcenter[1]))
        pr = 5.5 * scale
        poly = [(px - pr, py), (px, py - pr), (px + pr, py), (px, py + pr)]
        cd.polygon(poly, fill=pal["pin_fill"], outline=pal["pin_stroke"])
        if show_labels:
            _place_badge(
                cd,
                str(pname),
                px,
                py - 12 * scale,
                font(9.2, bold=True, mono=True),
                fg=pal["pin_stroke"],
                bg=pal["label_bg"],
                border=pal["pin_stroke"],
                placed=placed_labels,
                max_w=pw * scale,
                max_h=ph * scale,
                scale=scale,
                force=True,
            )

    # 4. Draw remaining wire labels (for non-stub wires / explicit nets not already shown)
    if show_labels and not is_stub_connected:
        seen_lbl = []
        for ltxt, lxy, _lorient, _lh, _lnet in labels:
            txt = str(ltxt or "").strip()
            if not txt or not (isinstance(lxy, list) and len(lxy) == 2):
                continue
            lx, ly = sx(float(lxy[0])), sy(float(lxy[1]))
            if any(t == txt and abs(x - lx) < 20 * scale and abs(y - ly) < 20 * scale for t, x, y in seen_lbl):
                continue
            seen_lbl.append((txt, lx, ly))
            fg, bg, bdr = _net_style(txt, pal)
            _place_badge(
                cd,
                txt[:18],
                lx,
                ly,
                font(8.2, mono=True),
                fg=fg,
                bg=bg,
                border=bdr,
                placed=placed_labels,
                max_w=pw * scale,
                max_h=ph * scale,
                scale=scale,
            )

    img.paste(canvas, (margin_x * scale, top_bar * scale))
    draw.rectangle(
        (margin_x * scale, top_bar * scale, (margin_x + pw) * scale, (top_bar + ph) * scale),
        outline=pal["border"],
        width=scale,
    )
    footer_note = (
        "Net-label connectivity (matching flags are electrically connected)  |  "
        if is_stub_connected
        else ""
    )
    draw.text(
        ((width - margin_x) * scale, (height - 13) * scale),
        f"{footer_note}OA Schematic Snapshot  |  {cv_type or 'schematic'}",
        font=font(9.2, mono=True),
        fill=pal["text_muted"],
        anchor="rm",
    )

    buf = BytesIO()
    img.resize((width, height), Image.Resampling.LANCZOS).save(buf, "PNG", optimize=True)
    return Artifact(
        {
            "width": width,
            "height": height,
            "lib": lib,
            "cell": cell,
            "view": view,
            "theme": theme,
            "roi": [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)],
            "plot_px": [margin_x, top_bar, margin_x + pw, top_bar + ph],
            "instances": len(real_insts),
            "pins": len(pins),
            "wires": len(wires),
            "stub_connected": is_stub_connected,
        },
        buf.getvalue(),
    )
