"""Publication-grade IEEE / datasheet Bode and transient waveform renderer."""

import math
import re
from bisect import bisect_left, bisect_right
from io import BytesIO
from itertools import groupby, pairwise
from pathlib import Path

from ..core.protocol import Artifact, HarnessError

_TIME = {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12, "fs": 1e-15}
_FREQ = {"THz": 1e12, "GHz": 1e9, "MHz": 1e6, "kHz": 1e3, "Hz": 1.0}

_THEMES = {
    "light": {
        "bg": "#ffffff",
        "surface": "#ffffff",
        "spine": "#1f2937",
        "grid_major": "#d1d5db",
        "grid_minor": "#eef2f6",
        "ref_line": "#6b7280",
        "rule": "#d1d5db",
        "text_pri": "#111827",
        "text_sec": "#374151",
        "text_muted": "#6b7280",
        "callout_bg": "#ffffff",
        "callout_border": "#6b7280",
        "callout_fg": "#111827",
        "legend_bg": "#ffffff",
        "legend_border": "#cbd5e1",
        "marker_guide": "#6b7280",
        "marker_halo": "#ffffff",
        "colors": (
            "#1d4ed8",  # engineering blue
            "#c2410c",  # vermilion / burnt orange
            "#0f766e",  # deep teal
            "#6d28d9",  # muted violet
            "#b91c1c",  # crimson
            "#0369a1",  # steel blue
            "#4d7c0f",  # olive green
            "#a16207",  # ochre
        ),
    },
    "dark": {
        "bg": "#141517",
        "surface": "#181a1d",
        "spine": "#525866",
        "grid_major": "#282c34",
        "grid_minor": "#1f2228",
        "ref_line": "#6b7280",
        "rule": "#2d3139",
        "text_pri": "#eceef2",
        "text_sec": "#b4bac6",
        "text_muted": "#828997",
        "callout_bg": "#1c1f24",
        "callout_border": "#525866",
        "callout_fg": "#eceef2",
        "legend_bg": "#181a1d",
        "legend_border": "#363b45",
        "marker_guide": "#7c8494",
        "marker_halo": "#181a1d",
        "colors": (
            "#60a5fa",  # clean blue
            "#fb923c",  # warm orange
            "#2dd4bf",  # teal
            "#c084fc",  # purple
            "#f87171",  # red
            "#38bdf8",  # sky
            "#a3e635",  # lime
            "#facc15",  # yellow
        ),
    },
}

_FONT_REGULAR = (
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "DejaVuSans.ttf",
)
_FONT_BOLD = (
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "DejaVuSans-Bold.ttf",
)
_FONT_MONO = (
    "/System/Library/Fonts/Supplemental/Courier New.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "DejaVuSansMono.ttf",
)


def _number(text, units):
    match = re.fullmatch(
        r"([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Zµ]*)", text.strip()
    )
    if not match:
        raise ValueError(f"Invalid window boundary: {text}")
    number, suffix = match.groups()
    suffix = suffix.replace("µ", "u")
    base = "s" if units is _TIME else "Hz"
    if not suffix.endswith(base):
        suffix += base
    if suffix not in units:
        raise ValueError(f"Expected a window in {base}")
    result = float(number) * units[suffix]
    if not math.isfinite(result):
        raise ValueError("Expected a finite boundary")
    return result


def _window(x, window, units):
    if (
        len(x) < 2
        or any(not math.isfinite(a) or a >= b for a, b in pairwise(x))
        or not math.isfinite(x[-1])
    ):
        raise ValueError("Expected an increasing PSF sweep with at least two samples")
    lo, hi = x[0], x[-1]
    if window:
        start, stop = (_number(s, units) for s in window.split(","))
        lo, hi = max(lo, start), min(hi, stop)
        if lo >= hi:
            raise ValueError(f"Empty window. Sweep covers {x[0]:g} to {x[-1]:g}")
    return lo, hi


def _points(x, y, lo, hi):
    """Include interpolated endpoints even when both fall between two samples."""

    def at(t):
        i = bisect_left(x, t)
        if i == 0:
            return y[0]
        if i >= len(x):
            return y[-1]
        if x[i] == t:
            return y[i]
        f = (t - x[i - 1]) / (x[i] - x[i - 1])
        return y[i - 1] + f * (y[i] - y[i - 1])

    yield lo, at(lo)
    for i in range(bisect_right(x, lo), bisect_left(x, hi)):
        yield x[i], y[i]
    yield hi, at(hi)


def _envelope(points, lo, hi, width, *, log_x=False):
    """Keep first, minimum, maximum and last in order in each pixel column."""
    if log_x:
        l_lo, l_hi = math.log10(lo), math.log10(hi)
        span = max(l_hi - l_lo, 1e-12)

        def column(point):
            return int(width * (math.log10(point[0]) - l_lo) / span)
    else:
        span = max(hi - lo, 1e-30)

        def column(point):
            return int(width * (point[0] - lo) / span)

    for _, bucket in groupby(points, column):
        first = low = high = last = next(bucket)
        for last in bucket:
            if last[1] < low[1]:
                low = last
            if last[1] > high[1]:
                high = last
        seen = []
        for pt in sorted((first, low, high, last), key=lambda p: p[0]):
            if not seen or pt != seen[-1]:
                seen.append(pt)
        yield from seen


def _ticks(lo, hi, count):
    span = hi - lo
    if span <= 0 or not math.isfinite(span):
        yield lo
        return
    step = span / max(1, count)
    base = 10 ** math.floor(math.log10(step))
    step = next((n * base for n in (1, 2, 2.5, 5, 10) if n * base >= step), 10 * base)
    start = math.ceil(lo / step - 1e-9)
    end = math.floor(hi / step + 1e-9)
    for i in range(start, end + 1):
        val = i * step
        yield 0.0 if abs(val) < step * 1e-9 else val


def _phase_ticks(lo, hi):
    span = hi - lo
    step = next((s for s in (15, 30, 45, 90, 180) if span / s <= 6), 180)
    start = math.ceil(lo / step - 1e-9)
    end = math.floor(hi / step + 1e-9)
    return [i * step for i in range(start, end + 1)]


def _log_ticks(lo, hi):
    d0 = math.floor(math.log10(lo))
    d1 = math.ceil(math.log10(hi))
    majors, minors = [], []
    for exp in range(d0, d1 + 1):
        base = 10.0**exp
        if lo * (1 - 1e-9) <= base <= hi * (1 + 1e-9):
            majors.append(base)
        for mult in range(2, 10):
            val = mult * base
            if lo < val < hi:
                minors.append(val)
    if len(majors) < 2:
        majors = []
        for exp in range(d0, d1 + 1):
            base = 10.0**exp
            for mult in (1, 2, 5):
                val = mult * base
                if lo * (1 - 1e-9) <= val <= hi * (1 + 1e-9):
                    majors.append(val)
    return majors, minors


def _fmt_eng(value, unit_base="", precision=3, *, ascii_only=False, compact=False):
    if value == 0:
        return f"0 {unit_base}".strip()
    abs_v = abs(value)
    prefixes = (
        (1e12, "T"),
        (1e9, "G"),
        (1e6, "M"),
        (1e3, "k"),
        (1.0, ""),
        (1e-3, "m"),
        (1e-6, "u" if ascii_only else "µ"),
        (1e-9, "n"),
        (1e-12, "p"),
        (1e-15, "f"),
    )
    sep = "" if (compact and not unit_base) else " "
    for factor, prefix in prefixes:
        if abs_v >= factor * (1 - 1e-9):
            scaled = value / factor
            text = f"{scaled:.{precision}g}"
            suffix = f"{prefix}{unit_base}"
            return f"{text}{sep}{suffix}".strip() if suffix else text
    return f"{value:.2e} {unit_base}".strip()


def _to_mag_db(values):
    return [20.0 * math.log10(max(abs(v), 1e-15)) for v in values]


def _to_phase_deg(values):
    raw = [
        math.degrees(math.atan2(v.imag, v.real)) if isinstance(v, complex) else (0.0 if v >= 0 else -180.0)
        for v in values
    ]
    if not raw:
        return raw
    unwrapped = [raw[0]]
    offset = 0.0
    for prev, cur in pairwise(raw):
        delta = cur - prev
        if delta > 180.0:
            offset -= 360.0
        elif delta < -180.0:
            offset += 360.0
        unwrapped.append(cur + offset)
    return unwrapped


def _to_linear(values):
    return [abs(v) if isinstance(v, complex) else float(v) for v in values]


def _interp_crossing(xs, ys, target, *, direction="falling", log_x=True):
    for (x0, y0), (x1, y1) in pairwise(zip(xs, ys)):
        if direction == "falling" and y0 >= target > y1:
            frac = (y0 - target) / max(y0 - y1, 1e-15)
        elif direction == "rising" and y0 <= target < y1:
            frac = (target - y0) / max(y1 - y0, 1e-15)
        else:
            continue
        if log_x and x0 > 0 and x1 > 0:
            return 10.0 ** (math.log10(x0) + frac * (math.log10(x1) - math.log10(x0)))
        return x0 + frac * (x1 - x0)
    return None


def _interp_y(xs, ys, target_x, *, log_x=True):
    i = bisect_left(xs, target_x)
    if i <= 0:
        return ys[0]
    if i >= len(xs):
        return ys[-1]
    x0, x1 = xs[i - 1], xs[i]
    y0, y1 = ys[i - 1], ys[i]
    if log_x and x0 > 0 and x1 > 0 and target_x > 0:
        frac = (math.log10(target_x) - math.log10(x0)) / max(math.log10(x1) - math.log10(x0), 1e-15)
    else:
        frac = (target_x - x0) / max(x1 - x0, 1e-15)
    return y0 + frac * (y1 - y0)


def _clean_zero(value, eps=1e-4):
    return 0.0 if abs(value) < eps else value


def _bode_metrics(xs, mag_db, phase_deg, *, log_x=True):
    dc_db = _clean_zero(mag_db[0])
    peak_db = _clean_zero(max(mag_db))
    info = {
        "dc_db": round(dc_db, 3),
        "peak_db": round(peak_db, 3),
        "min_db": round(_clean_zero(min(mag_db)), 3),
    }
    target_3db = dc_db - 3.0
    f_3db = _interp_crossing(xs, mag_db, target_3db, direction="falling", log_x=log_x)
    if f_3db is not None:
        info["f_3db_hz"] = f_3db
        info["mag_at_3db_db"] = round(target_3db, 3)
        if phase_deg is not None:
            info["phase_at_3db_deg"] = round(_interp_y(xs, phase_deg, f_3db, log_x=log_x), 2)
    if peak_db > 0.5 and min(mag_db) < 0.0:
        ugbw = _interp_crossing(xs, mag_db, 0.0, direction="falling", log_x=log_x)
        if ugbw is not None:
            info["ugbw_hz"] = ugbw
            if phase_deg is not None:
                ph = _interp_y(xs, phase_deg, ugbw, log_x=log_x)
                info["phase_at_ugbw_deg"] = round(ph, 2)
                info["phase_margin_deg"] = round(180.0 + ph, 2)
    return info


def _load_font(ImageFont, size, *, bold=False, mono=False):
    candidates = _FONT_MONO if mono else (_FONT_BOLD if bold else _FONT_REGULAR)
    for path in candidates:
        if "/" in path and not Path(path).is_file():
            continue
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _draw_dashed_line(draw, x0, y0, x1, y1, color, *, width=2, dash=12, gap=8):
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 1:
        return
    ux, uy = dx / dist, dy / dist
    pos = 0.0
    while pos < dist:
        end = min(pos + dash, dist)
        draw.line(
            (x0 + ux * pos, y0 + uy * pos, x0 + ux * end, y0 + uy * end),
            fill=color,
            width=width,
        )
        pos += dash + gap


def _draw_dashed_polyline(draw, coords, color, *, width=5, dash=18, gap=10):
    """Draw a smooth dashed polyline across dense curve points without per-segment reset jitter."""
    if len(coords) < 2:
        return
    drawing = True
    rem = float(dash)
    for (x0, y0), (x1, y1) in pairwise(coords):
        dx, dy = x1 - x0, y1 - y0
        seg = math.hypot(dx, dy)
        if seg < 1e-6:
            continue
        ux, uy = dx / seg, dy / seg
        pos = 0.0
        while pos < seg:
            step = min(rem, seg - pos)
            if drawing:
                draw.line(
                    (x0 + ux * pos, y0 + uy * pos, x0 + ux * (pos + step), y0 + uy * (pos + step)),
                    fill=color,
                    width=width,
                )
            pos += step
            rem -= step
            if rem <= 1e-6:
                drawing = not drawing
                rem = float(dash if drawing else gap)


def _paste_rotated_label(image, Image, ImageDraw, text_str, font, color, cx, cy):
    """Draw a crisp 90-degree CCW vertical Y-axis label centered at (cx, cy)."""
    probe = ImageDraw.Draw(Image.new("RGBA", (4, 4)))
    bbox = probe.textbbox((0, 0), text_str, font=font)
    tw, th = max(1, bbox[2] - bbox[0] + 12), max(1, bbox[3] - bbox[1] + 12)
    txt_img = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    td = ImageDraw.Draw(txt_img)
    td.text((tw / 2, th / 2), text_str, font=font, fill=color, anchor="mm")
    rot = txt_img.rotate(90, expand=True)
    px = int(round(cx - rot.width / 2))
    py = int(round(cy - rot.height / 2))
    image.paste(rot, (px, py), rot)


def _draw_callout(draw, cx, cy, text_str, font, *, bg, border, fg, scale, anchor="lm"):
    """Draw an understated IEEE/datasheet rectangular callout box (no neon pill)."""
    bbox = draw.textbbox((0, 0), text_str, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad_x, pad_y = 6 * scale, 4 * scale
    w, h = tw + 2 * pad_x, th + 2 * pad_y
    if anchor == "lm":
        x0, y0 = cx, cy - h / 2
    elif anchor == "rm":
        x0, y0 = cx - w, cy - h / 2
    else:
        x0, y0 = cx - w / 2, cy - h / 2
    x1, y1 = x0 + w, y0 + h
    draw.rectangle((x0, y0, x1, y1), fill=bg, outline=border, width=scale)
    draw.text(((x0 + x1) / 2, (y0 + y1) / 2), text_str, font=font, fill=fg, anchor="mm")
    return (x0, y0, x1, y1)


def _y_bounds(values, *, is_db=False, is_phase=False):
    low, high = min(values), max(values)
    if is_db:
        floor = max(low, high - 140.0)
        low = floor
        span = max(high - low, 6.0)
        ymin = math.floor((low - 0.08 * span) / 5.0) * 5.0
        ymax = math.ceil((high + 0.12 * span) / 5.0) * 5.0
        if ymax - ymin < 10.0:
            ymin, ymax = ymin - 5.0, ymax + 5.0
        return ymin, ymax
    if is_phase:
        span = max(high - low, 30.0)
        ymin = math.floor((low - 0.1 * span) / 15.0) * 15.0
        ymax = math.ceil((high + 0.1 * span) / 15.0) * 15.0
        if ymax - ymin < 45.0:
            ymin -= 15.0
            ymax += 15.0
        return ymin, ymax
    span = high - low
    pad = 0.12 * (span if span > 32 * math.ulp(max(abs(high), 1.0)) else (abs(high) or 1.0))
    return low - pad, high + pad


def _downsample_xy(xs, ys, max_pts=320, *, log_x=False):
    if len(xs) <= max_pts:
        return [round(v, 9) for v in xs], [round(v, 6) for v in ys]
    lo, hi = xs[0], xs[-1]
    pts = list(_envelope(zip(xs, ys), lo, hi, max(60, max_pts // 2), log_x=log_x))
    return [round(p[0], 9) for p in pts], [round(p[1], 6) for p in pts]


def _compute_deltas(metrics: dict, compare_pairs: list[tuple[str, str]]) -> dict:
    deltas = {}
    for base_name, cmp_name in compare_pairs:
        a = metrics.get(base_name) or {}
        b = metrics.get(cmp_name) or {}
        row = {}
        for key in ("dc_db", "f_3db_hz", "ugbw_hz", "phase_margin_deg", "pp", "max", "min"):
            if key in a and key in b:
                diff = b[key] - a[key]
                row[f"delta_{key}"] = round(diff, 4)
                if key in ("f_3db_hz", "ugbw_hz") and a[key]:
                    row[f"pct_{key}"] = round((diff / a[key]) * 100.0, 2)
        if row:
            deltas[base_name] = row
    return deltas


def export_data(
    run_id,
    analysis,
    axis,
    x,
    series,
    window=None,
    *,
    mode="auto",
    x_scale="auto",
    overlay=False,
    compare_pairs=None,
    max_points=320,
):
    """Return compact downsampled waveform/Bode data + metrics JSON for interactive Live Stage plots."""
    if not series:
        raise ValueError("Select at least one signal")
    if len(series) > 8:
        raise ValueError("Select up to eight traces per plot")
    is_freq = axis in ("freq", "frequency")
    units = _FREQ if is_freq else _TIME
    lo, hi = _window(x, window, units)
    has_complex = any(
        isinstance(v, complex) for vals in series.values() if isinstance(vals, list) for v in vals
    )
    resolved_mode = (
        ("bode" if (is_freq and has_complex) else ("mag" if is_freq else "linear"))
        if mode == "auto"
        else mode
    )
    log_x = bool(is_freq and lo > 0 and (hi / lo) >= 10.0) if x_scale == "auto" else (x_scale == "log")
    if log_x and lo <= 0:
        pos = [v for v in x if v > 0 and v <= hi]
        if len(pos) < 2:
            raise ValueError("Logarithmic X axis requires at least two positive sweep points")
        lo = pos[0]

    colors = _THEMES["light"]["colors"]
    compare_second = {pair[1] for pair in (compare_pairs or [])}
    traces = []
    metrics = {}
    for idx, (name, raw_vals) in enumerate(series.items()):
        if not isinstance(raw_vals, list) or len(raw_vals) != len(x):
            raise ValueError(f"{name} does not share the selected sweep")
        color = colors[idx % len(colors)]
        dashed = name in compare_second
        if is_freq or has_complex:
            mag_pts = list(_points(x, _to_mag_db(raw_vals), lo, hi))
            ph_pts = list(_points(x, _to_phase_deg(raw_vals), lo, hi))
            lin_pts = list(_points(x, _to_linear(raw_vals), lo, hi))
            xs_w = [p[0] for p in mag_pts]
            ms_w = [p[1] for p in mag_pts]
            ps_w = [p[1] for p in ph_pts]
            metrics[name] = _bode_metrics(xs_w, ms_w, ps_w, log_x=log_x)
            dx_m, dy_m = _downsample_xy(xs_w, ms_w, max_points, log_x=log_x)
            dx_p, dy_p = _downsample_xy([p[0] for p in ph_pts], ps_w, max_points, log_x=log_x)
            dx_l, dy_l = _downsample_xy([p[0] for p in lin_pts], [p[1] for p in lin_pts], max_points, log_x=log_x)
            traces.append(
                {
                    "name": name,
                    "color": color,
                    "dashed": dashed,
                    "x_db": dx_m,
                    "mag_db": dy_m,
                    "x_phase": dx_p,
                    "phase_deg": dy_p,
                    "x_lin": dx_l,
                    "linear": dy_l,
                }
            )
        else:
            lin_pts = list(_points(x, _to_linear(raw_vals), lo, hi))
            xs_w = [p[0] for p in lin_pts]
            ys_w = [p[1] for p in lin_pts]
            metrics[name] = {
                "min": min(ys_w),
                "max": max(ys_w),
                "pp": max(ys_w) - min(ys_w),
                "mean": sum(ys_w) / len(ys_w),
            }
            dx_l, dy_l = _downsample_xy(xs_w, ys_w, max_points, log_x=log_x)
            traces.append({"name": name, "color": color, "dashed": dashed, "x_lin": dx_l, "linear": dy_l})

    deltas = _compute_deltas(metrics, compare_pairs or [])
    return {
        "run_id": run_id,
        "analysis": analysis,
        "axis": axis,
        "mode": resolved_mode,
        "x_scale": "log" if log_x else "linear",
        "overlay": bool(overlay or compare_pairs),
        "window": [lo, hi],
        "has_complex": has_complex,
        "metrics": metrics,
        "deltas": deltas,
        "traces": traces,
    }


def render(
    run_id,
    analysis,
    axis,
    x,
    series,
    window=None,
    *,
    mode="auto",
    x_scale="auto",
    overlay=False,
    markers=True,
    compare_pairs=None,
    theme="light",
):
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise HarnessError("E_RENDER", "Install Pillow on the daemon host (vh snap extra)") from exc
    if not series:
        raise ValueError("Select at least one signal")
    if len(series) > 8:
        raise ValueError("Select up to eight traces per image")
    if mode not in ("auto", "bode", "mag", "phase", "linear"):
        raise ValueError(f"Unsupported wave mode: {mode}")
    if x_scale not in ("auto", "log", "linear"):
        raise ValueError(f"Unsupported x_scale: {x_scale}")
    if theme not in _THEMES:
        raise ValueError(f"Unsupported theme: {theme}")

    pal = _THEMES[theme]
    trace_colors = pal["colors"]
    compare_second = {pair[1] for pair in (compare_pairs or [])}

    is_freq = axis in ("freq", "frequency")
    units = _FREQ if is_freq else _TIME
    lo, hi = _window(x, window, units)
    has_complex = any(
        isinstance(v, complex) for vals in series.values() if isinstance(vals, list) for v in vals
    )

    if mode == "auto":
        resolved_mode = "bode" if (is_freq and has_complex) else ("mag" if is_freq else "linear")
    else:
        resolved_mode = mode

    log_x = bool(is_freq and lo > 0 and (hi / lo) >= 10.0) if x_scale == "auto" else (x_scale == "log")
    if log_x:
        if hi <= 0:
            raise ValueError("Logarithmic X axis requires positive sweep values")
        if lo <= 0:
            pos = [v for v in x if v > 0 and v <= hi]
            if len(pos) < 2:
                raise ValueError("Logarithmic X axis requires at least two positive sweep points")
            lo = pos[0]

    names = list(series.keys())
    for name, vals in series.items():
        if not isinstance(vals, list) or len(vals) != len(x):
            raise ValueError(f"{name} does not share the selected sweep")

    metrics = {}
    panels = []

    if resolved_mode == "bode":
        mag_traces, phase_traces = [], []
        for idx, name in enumerate(names):
            color = trace_colors[idx % len(trace_colors)]
            dashed = name in compare_second
            m_pts = list(_points(x, _to_mag_db(series[name]), lo, hi))
            p_pts = list(_points(x, _to_phase_deg(series[name]), lo, hi))
            metrics[name] = _bode_metrics(
                [pt[0] for pt in m_pts],
                [pt[1] for pt in m_pts],
                [pt[1] for pt in p_pts],
                log_x=log_x,
            )
            mag_traces.append((name, color, dashed, m_pts, metrics[name]))
            phase_traces.append((name, color, dashed, p_pts, metrics[name]))
        panels.append({"ylabel": "Magnitude (dB)", "kind": "db", "traces": mag_traces})
        panels.append({"ylabel": "Phase (deg)", "kind": "phase", "traces": phase_traces})
    elif resolved_mode in ("mag", "phase"):
        traces = []
        for idx, name in enumerate(names):
            color = trace_colors[idx % len(trace_colors)]
            dashed = name in compare_second
            m_pts = list(_points(x, _to_mag_db(series[name]), lo, hi))
            p_pts = list(_points(x, _to_phase_deg(series[name]), lo, hi))
            metrics[name] = _bode_metrics(
                [pt[0] for pt in m_pts],
                [pt[1] for pt in m_pts],
                [pt[1] for pt in p_pts],
                log_x=log_x,
            )
            pts = m_pts if resolved_mode == "mag" else p_pts
            traces.append((name, color, dashed, pts, metrics[name]))
        panels.append(
            {
                "ylabel": "Magnitude (dB)" if resolved_mode == "mag" else "Phase (deg)",
                "kind": "db" if resolved_mode == "mag" else "phase",
                "traces": traces,
            }
        )
    else:
        lin_traces = []
        for idx, name in enumerate(names):
            color = trace_colors[idx % len(trace_colors)]
            dashed = name in compare_second
            pts = list(_points(x, _to_linear(series[name]), lo, hi))
            ys_w = [pt[1] for pt in pts]
            m_info = {
                "min": min(ys_w),
                "max": max(ys_w),
                "pp": max(ys_w) - min(ys_w),
                "mean": sum(ys_w) / len(ys_w),
            }
            metrics[name] = m_info
            lin_traces.append((name, color, dashed, pts, m_info))
        if overlay or len(lin_traces) == 1:
            panels.append({"ylabel": "Amplitude", "kind": "linear", "traces": lin_traces})
        else:
            for item in lin_traces:
                panels.append({"ylabel": item[0][:24], "kind": "linear", "traces": [item]})

    # High-DPI 3x supersampled publication canvas (rectangular boxed axes, tight Bode coupling)
    scale = 3
    width = 1120
    header_h = 68
    panel_gap = 18 if resolved_mode == "bode" else 28
    panel_h = 250 if len(panels) == 2 else (360 if len(panels) == 1 else 200)
    footer_h = 56
    height = header_h + len(panels) * panel_h + max(0, len(panels) - 1) * panel_gap + footer_h
    left, right = 112, width - 36

    image = Image.new("RGB", (width * scale, height * scale), pal["bg"])
    draw = ImageDraw.Draw(image, "RGBA")

    fonts = {}

    def font(size, *, bold=False, mono=False):
        key = (size, bold, mono)
        if key not in fonts:
            fonts[key] = _load_font(ImageFont, size * scale, bold=bold, mono=mono)
        return fonts[key]

    ascii_only = not getattr(font(13), "path", None)

    def clean(label):
        if ascii_only:
            return label.replace("µ", "u").replace("°", " deg").replace("·", "|").replace("φ", "phi").replace("Δ", "d")
        return label

    # ---- Understated technical header + single-line spec summary ----
    if resolved_mode == "bode":
        main_title = "Frequency Response (Bode)"
    elif resolved_mode == "mag":
        main_title = "Frequency Response — Magnitude"
    elif resolved_mode == "phase":
        main_title = "Frequency Response — Phase"
    elif is_freq:
        main_title = "Frequency Response — Linear"
    else:
        main_title = "Transient Response"

    draw.text((left * scale, 22 * scale), clean(main_title), font=font(16, bold=True), fill=pal["text_pri"], anchor="lm")
    draw.text(
        (right * scale, 22 * scale),
        clean(f"{analysis}  |  run {run_id}"),
        font=font(11.5, mono=True),
        fill=pal["text_muted"],
        anchor="rm",
    )

    deltas = _compute_deltas(metrics, compare_pairs or [])
    primary_name = names[0]
    pm = metrics.get(primary_name, {})
    dm = deltas.get(primary_name, {})
    spec_parts = []
    if resolved_mode in ("bode", "mag", "phase"):
        if "dc_db" in pm:
            dc_v = pm["dc_db"]
            dc_s = "0.00 dB" if abs(dc_v) < 5e-3 else f"{dc_v:+.2f} dB"
            spec_parts.append(f"DC: {dc_s}")
        if "f_3db_hz" in pm:
            s = f"f-3dB: {_fmt_eng(pm['f_3db_hz'], 'Hz', 3, ascii_only=ascii_only)}"
            if "pct_f_3db_hz" in dm:
                s += f" ({dm['pct_f_3db_hz']:+.1f}%)"
            spec_parts.append(s)
        if "ugbw_hz" in pm:
            s = f"UGBW: {_fmt_eng(pm['ugbw_hz'], 'Hz', 3, ascii_only=ascii_only)}"
            if "pct_ugbw_hz" in dm:
                s += f" ({dm['pct_ugbw_hz']:+.1f}%)"
            spec_parts.append(s)
        if "phase_margin_deg" in pm:
            s = f"PM: {pm['phase_margin_deg']:.1f}°"
            if "delta_phase_margin_deg" in dm:
                s += f" ({dm['delta_phase_margin_deg']:+.1f}°)"
            spec_parts.append(s)
        elif "phase_at_3db_deg" in pm:
            spec_parts.append(f"Phase@-3dB: {pm['phase_at_3db_deg']:.1f}°")
    else:
        if "min" in pm and "max" in pm:
            spec_parts.append(f"Min: {_fmt_eng(pm['min'], '', 3, ascii_only=ascii_only)}")
            spec_parts.append(f"Max: {_fmt_eng(pm['max'], '', 3, ascii_only=ascii_only)}")
        if "pp" in pm:
            s = f"Pk-Pk: {_fmt_eng(pm['pp'], '', 3, ascii_only=ascii_only)}"
            if "delta_pp" in dm:
                s += f" (Δ {_fmt_eng(dm['delta_pp'], '', 3, ascii_only=ascii_only)})"
            spec_parts.append(s)

    if spec_parts:
        draw.text(
            (left * scale, 44 * scale),
            clean("   |   ".join(spec_parts)),
            font=font(11.5, mono=True),
            fill=pal["text_sec"],
            anchor="lm",
        )
    draw.line((left * scale, (header_h - 10) * scale, right * scale, (header_h - 10) * scale), fill=pal["rule"], width=scale)

    # ---- X axis mapping ----
    if log_x:
        l_lo, l_hi = math.log10(lo), math.log10(hi)
        l_span = max(l_hi - l_lo, 1e-12)

        def px(val):
            return left + (math.log10(val) - l_lo) / l_span * (right - left)

        x_majors, x_minors = _log_ticks(lo, hi)
        unit = "Hz" if is_freq else "s"
        origin = 0.0
    else:
        x_span = max(hi - lo, 1e-30)

        def px(val):
            return left + (val - lo) / x_span * (right - left)

        unit, factor = next(((k, v) for k, v in units.items() if hi - lo >= v), list(units.items())[-1])
        origin = lo if abs(lo) > 10000 * (hi - lo) else 0.0
        x_majors = [origin + t * factor for t in _ticks((lo - origin) / factor, (hi - origin) / factor, 8)]
        x_minors = []

    y_cursor = header_h
    plots_meta = {}
    tick_maj = 5 * scale
    tick_min = 3 * scale

    for p_idx, panel in enumerate(panels):
        top = y_cursor
        bottom = top + panel_h
        kind = panel["kind"]
        traces = panel["traces"]
        last_panel = p_idx == len(panels) - 1

        # Clean rectangular plot surface
        draw.rectangle((left * scale, top * scale, right * scale, bottom * scale), fill=pal["surface"])

        # Rotated Y-axis title centered outside left axis
        _paste_rotated_label(
            image,
            Image,
            ImageDraw,
            clean(panel["ylabel"]),
            font(12, bold=True),
            pal["text_pri"],
            26 * scale,
            ((top + bottom) / 2) * scale,
        )

        # Compute Y range across traces
        all_y = [pt[1] for _, _, _, pts, _ in traces for pt in pts]
        ymin, ymax = _y_bounds(all_y, is_db=(kind == "db"), is_phase=(kind == "phase"))
        baseline = min(all_y) if (kind == "linear" and abs(min(all_y)) > 1000 * (ymax - ymin)) else 0.0

        def py(val):
            clamped = max(ymin, min(ymax, val))
            return bottom - (clamped - ymin) / max(ymax - ymin, 1e-30) * (bottom - top)

        # Minor log grid + minor bottom ticks
        for xv in x_minors:
            gx = px(xv) * scale
            draw.line((gx, top * scale, gx, bottom * scale), fill=pal["grid_minor"], width=scale)
            draw.line((gx, bottom * scale - tick_min, gx, bottom * scale), fill=pal["spine"], width=scale)

        # Major X grid + real tick marks + compact bottom tick labels
        for xv in x_majors:
            gx = px(xv) * scale
            draw.line((gx, top * scale, gx, bottom * scale), fill=pal["grid_major"], width=scale)
            draw.line((gx, bottom * scale - tick_maj, gx, bottom * scale), fill=pal["spine"], width=scale)
            draw.line((gx, top * scale, gx, top * scale + tick_min), fill=pal["spine"], width=scale)
            if last_panel:
                if log_x:
                    lbl = _fmt_eng(xv, "", 3, ascii_only=ascii_only, compact=True)
                else:
                    lbl = f"{(xv - origin) / factor:.6g}"
                draw.text((gx, (bottom + 15) * scale), clean(lbl), font=font(11.5), fill=pal["text_sec"], anchor="mm")

        # Horizontal Y grid + tick marks + labels
        if kind == "phase":
            y_ticks = _phase_ticks(ymin, ymax)
        elif kind == "db":
            y_ticks = list(_ticks(ymin, ymax, 6))
        else:
            y_ticks = [baseline + t for t in _ticks(ymin - baseline, ymax - baseline, 5)]

        for yv in y_ticks:
            if yv < ymin - 1e-9 or yv > ymax + 1e-9:
                continue
            gy = py(yv) * scale
            is_ref = (kind == "db" and abs(yv) < 1e-6) or (kind == "phase" and abs(yv + 180.0) < 1e-6) or (
                kind == "linear" and abs(yv) < 1e-9
            )
            if is_ref:
                _draw_dashed_line(
                    draw, left * scale, gy, right * scale, gy, pal["ref_line"], width=scale, dash=8 * scale, gap=6 * scale
                )
            else:
                draw.line((left * scale, gy, right * scale, gy), fill=pal["grid_major"], width=scale)
            draw.line((left * scale, gy, left * scale + tick_maj, gy), fill=pal["spine"], width=scale)
            draw.line((right * scale - tick_min, gy, right * scale, gy), fill=pal["spine"], width=scale)

            if kind == "db":
                ylbl = f"{yv:g}"
            elif kind == "phase":
                ylbl = f"{yv:g}°"
            else:
                ylbl = _fmt_eng(yv - baseline, "", 3, ascii_only=ascii_only, compact=True)
            draw.text(((left - 9) * scale, gy), clean(ylbl), font=font(11.5), fill=pal["text_sec"], anchor="rm")

        # Draw crisp curves (NO meaningless area shading!)
        for t_idx, (name, color, dashed, pts, info) in enumerate(traces):
            env_pts = list(_envelope(pts, lo, hi, right - left, log_x=log_x))
            coords = [(px(tx) * scale, py(ty) * scale) for tx, ty in env_pts]
            if len(coords) >= 2:
                if dashed:
                    _draw_dashed_polyline(draw, coords, color, width=int(2.0 * scale), dash=7 * scale, gap=4 * scale)
                else:
                    draw.line(coords, fill=color, width=int(2.0 * scale), joint="curve")

            # Understated technical marker callouts on primary Bode trace
            if markers and t_idx == 0 and kind in ("db", "phase"):
                f_3db = info.get("f_3db_hz")
                if f_3db is not None and lo <= f_3db <= hi:
                    mx = px(f_3db) * scale
                    my = py(info["mag_at_3db_db"] if kind == "db" else info.get("phase_at_3db_deg", 0.0)) * scale
                    _draw_dashed_line(
                        draw, mx, top * scale, mx, bottom * scale, pal["marker_guide"], width=scale, dash=5 * scale, gap=4 * scale
                    )
                    if kind == "db":
                        _draw_dashed_line(
                            draw, left * scale, my, mx, my, pal["marker_guide"], width=scale, dash=5 * scale, gap=4 * scale
                        )
                    r_halo, r_dot = 5 * scale, 3 * scale
                    draw.ellipse((mx - r_halo, my - r_halo, mx + r_halo, my + r_halo), fill=pal["marker_halo"])
                    draw.ellipse((mx - r_dot, my - r_dot, mx + r_dot, my + r_dot), fill=color)
                    tag = (
                        f"f-3dB = {_fmt_eng(f_3db, 'Hz', 3, ascii_only=ascii_only)}"
                        if kind == "db"
                        else f"φ = {info.get('phase_at_3db_deg', 0.0):.1f}°"
                    )
                    on_right = mx < (left + (right - left) * 0.68) * scale
                    cx = mx + (10 * scale if on_right else -10 * scale)
                    cy = max((top + 18) * scale, min((bottom - 18) * scale, my - 16 * scale))
                    _draw_callout(
                        draw,
                        cx,
                        cy,
                        clean(tag),
                        font(10.5, mono=True),
                        bg=pal["callout_bg"],
                        border=pal["callout_border"],
                        fg=pal["callout_fg"],
                        scale=scale,
                        anchor="lm" if on_right else "rm",
                    )

                ugbw = info.get("ugbw_hz")
                if ugbw is not None and lo <= ugbw <= hi:
                    ux = px(ugbw) * scale
                    uy = py(0.0 if kind == "db" else info.get("phase_at_ugbw_deg", -180.0)) * scale
                    _draw_dashed_line(
                        draw, ux, top * scale, ux, bottom * scale, pal["marker_guide"], width=scale, dash=5 * scale, gap=4 * scale
                    )
                    r_halo, r_dot = 5 * scale, 3 * scale
                    draw.ellipse((ux - r_halo, uy - r_halo, ux + r_halo, uy + r_halo), fill=pal["marker_halo"])
                    draw.ellipse((ux - r_dot, uy - r_dot, ux + r_dot, uy + r_dot), fill=pal["text_pri"])
                    tag = (
                        f"0 dB @ {_fmt_eng(ugbw, 'Hz', 3, ascii_only=ascii_only)}"
                        if kind == "db"
                        else f"PM = {info.get('phase_margin_deg', 0.0):.1f}°"
                    )
                    on_right = ux < (left + (right - left) * 0.68) * scale
                    cx = ux + (10 * scale if on_right else -10 * scale)
                    cy = max((top + 18) * scale, min((bottom - 18) * scale, uy + 18 * scale))
                    _draw_callout(
                        draw,
                        cx,
                        cy,
                        clean(tag),
                        font(10.5, mono=True),
                        bg=pal["callout_bg"],
                        border=pal["callout_border"],
                        fg=pal["callout_fg"],
                        scale=scale,
                        anchor="lm" if on_right else "rm",
                    )

            key = f"{name}:{kind}" if resolved_mode == "bode" else name
            plots_meta[key] = {"plot_px": [left, top, right, bottom], "y_range": [ymin, ymax]}

        # Compact boxed in-plot legend on the first panel when showing multiple traces (or Bode)
        if p_idx == 0 and (len(traces) > 1 or resolved_mode in ("bode", "mag", "phase")):
            row_h = 18 * scale
            leg_font = font(11)
            max_tw = max(
                draw.textbbox((0, 0), clean(t[0][:32]), font=leg_font)[2] for t in traces
            )
            box_w = 34 * scale + max_tw + 14 * scale
            box_h = len(traces) * row_h + 10 * scale
            # Place in bottom-left for Bode (falling curves leave bottom-left clear) or bottom-right for rising step
            first_y0, first_y1 = traces[0][3][0][1], traces[0][3][-1][1]
            if first_y0 >= first_y1:
                lx0, ly0 = (left + 12) * scale, (bottom - 12) * scale - box_h
            else:
                lx0, ly0 = (right - 12) * scale - box_w, (bottom - 12) * scale - box_h
            draw.rectangle(
                (lx0, ly0, lx0 + box_w, ly0 + box_h),
                fill=pal["legend_bg"],
                outline=pal["legend_border"],
                width=scale,
            )
            for idx, (tname, tcolor, tdashed, _, _) in enumerate(traces):
                ry = ly0 + 5 * scale + idx * row_h + row_h / 2
                sx0, sx1 = lx0 + 8 * scale, lx0 + 28 * scale
                if tdashed:
                    _draw_dashed_line(draw, sx0, ry, sx1, ry, tcolor, width=int(2.0 * scale), dash=5 * scale, gap=3 * scale)
                else:
                    draw.line((sx0, ry, sx1, ry), fill=tcolor, width=int(2.0 * scale))
                draw.text((sx1 + 6 * scale, ry), clean(tname[:32]), font=leg_font, fill=pal["text_pri"], anchor="lm")

        # Crisp rectangular boxed axis spine drawn last over grid
        draw.rectangle(
            (left * scale, top * scale, right * scale, bottom * scale),
            outline=pal["spine"],
            width=int(1.2 * scale),
        )

        y_cursor = bottom + panel_gap

    # Bottom X-axis title
    xlabel = "Frequency" if is_freq else "Time"
    if log_x:
        axis_note = f"{xlabel} ({unit}, log scale)"
    else:
        offset = f" from {origin:.12g} {'Hz' if is_freq else 's'}" if origin else ""
        axis_note = f"{xlabel} ({unit}){offset}"
    draw.text(
        (((left + right) / 2) * scale, (height - 16) * scale),
        clean(axis_note),
        font=font(12, bold=True),
        fill=pal["text_pri"],
        anchor="mm",
    )

    out = BytesIO()
    image.resize((width, height), Image.Resampling.LANCZOS).save(out, "PNG", optimize=True)
    return Artifact(
        dict(
            width=width,
            height=height,
            analysis=analysis,
            axis=axis,
            mode=resolved_mode,
            x_scale="log" if log_x else "linear",
            theme=theme,
            window=[lo, hi],
            unit=unit,
            metrics=metrics,
            deltas=deltas,
            plots=plots_meta,
        ),
        out.getvalue(),
    )
