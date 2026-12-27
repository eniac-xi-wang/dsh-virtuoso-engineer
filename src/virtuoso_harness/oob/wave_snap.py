"""Small, headless oscilloscope plots from selected PSF sweeps."""

import math
import re
from bisect import bisect_left, bisect_right
from io import BytesIO
from itertools import groupby, pairwise

from ..core.protocol import Artifact, HarnessError

_TIME = {"s": 1, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12, "fs": 1e-15}
_FREQ = {"THz": 1e12, "GHz": 1e9, "MHz": 1e6, "kHz": 1e3, "Hz": 1}
_COLORS = ("#49dfc0", "#ffb864", "#8cb8ff", "#f195cc", "#d4db73", "#b49dfc")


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
        if x[i] == t:
            return y[i]
        f = (t - x[i - 1]) / (x[i] - x[i - 1])
        return y[i - 1] + f * (y[i] - y[i - 1])

    yield lo, at(lo)
    for i in range(bisect_right(x, lo), bisect_left(x, hi)):
        yield x[i], y[i]
    yield hi, at(hi)


def _envelope(points, lo, hi, width):
    """Keep first, minimum, maximum and last in time order in each pixel column."""

    def column(point):
        return int(width * (point[0] - lo) / (hi - lo))

    for _, bucket in groupby(points, column):
        first = low = high = last = next(bucket)
        for last in bucket:
            if last[1] < low[1]:
                low = last
            if last[1] > high[1]:
                high = last
        yield from sorted({first, low, high, last})


def _ticks(lo, hi, count):
    step = (hi - lo) / count
    base = 10 ** math.floor(math.log10(step))
    step = next(n * base for n in (1, 2, 2.5, 5, 10) if n * base >= step)
    for i in range(math.ceil(lo / step), math.floor(hi / step) + 1):
        yield i * step


def render(run_id, analysis, axis, x, series, window):
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise HarnessError("E_RENDER", "Install Pillow on the daemon host (vh snap extra)") from exc
    if len(series) > 8:
        raise ValueError("Select up to eight traces per image")
    units = _TIME if axis == "time" else _FREQ
    lo, hi = _window(x, window, units)
    unit, factor = next(((k, v) for k, v in units.items() if hi - lo >= v), list(units.items())[-1])
    width, height, scale = 1200, 136 + 248 * len(series), 2
    image = Image.new("RGB", (width * scale, height * scale), "#0b1220")
    draw = ImageDraw.Draw(image)
    fonts = {}

    def text(px, py, label, size=14, color="#9bacbf", anchor="lm"):
        if size not in fonts:
            try:
                fonts[size] = ImageFont.truetype("DejaVuSans.ttf", size * scale)
            except OSError:
                fonts[size] = ImageFont.load_default(size * scale)
        draw.text((px * scale, py * scale), label, font=fonts[size], fill=color, anchor=anchor)

    def line(x1, y1, x2, y2, color):
        draw.line((x1 * scale, y1 * scale, x2 * scale, y2 * scale), color, width=scale)

    left, right = 100, width - 48

    def px(t):
        return left + (t - lo) / (hi - lo) * (right - left)

    title = "Transient" if axis == "time" else "Frequency response  /  magnitude"
    text(32, 37, title, 24, "#f2f6fd")
    text(right, 37, f"{analysis}     /     {run_id}", 15, anchor="rm")
    line(32, 71, right, 71, "#263345")
    origin = lo if abs(lo) > 10000 * (hi - lo) else 0
    ticks = list(_ticks((lo - origin) / factor, (hi - origin) / factor, 10))
    plots = {}
    for i, (name, values) in enumerate(series.items()):
        if not isinstance(values, list) or len(values) != len(x):
            raise ValueError(f"{name} does not share the selected sweep")
        color = _COLORS[i % len(_COLORS)]
        top = 128 + 248 * i
        bottom = top + 186
        points = list(_envelope(_points(x, values, lo, hi), lo, hi, right - left))
        low = min(p[1] for p in points)
        high = max(p[1] for p in points)
        # A few ulps of interpolation noise must not fill the vertical scale.
        span = high - low
        pad = 0.1 * (span if span > 32 * math.ulp(high) else (abs(high) or 1))
        ymin, ymax = low - pad, high + pad
        baseline = low if abs(low) > 1000 * (ymax - ymin) else 0

        def py(y):
            return bottom - (y - ymin) / (ymax - ymin) * (bottom - top)

        line(left, top - 25, left + 22, top - 25, color)
        text(left + 32, top - 25, name if len(name) <= 60 else "..." + name[-56:], 17, color)
        note = f"offset   {baseline:.12g}        " if baseline else ""
        text(right, top - 25, f"{note}min   {low:.9g}        max   {high:.9g}", anchor="rm")
        draw.rectangle((left * scale, top * scale, right * scale, bottom * scale), fill="#111d2e")
        for tick in ticks:
            pos = px(origin + tick * factor)
            line(pos, top, pos, bottom, "#26374a")
            if i == len(series) - 1:
                text(pos, bottom + 21, f"{tick:.9g}", anchor="mm")
        for tick in _ticks(ymin - baseline, ymax - baseline, 5):
            pos = py(tick + baseline)
            line(left, pos, right, pos, "#35485d" if tick == 0 else "#26374a")
            text(left - 13, pos, f"{tick:.5g}", 13, anchor="rm")
        draw.line(
            [(px(t) * scale, py(y) * scale) for t, y in points], color, width=4, joint="curve"
        )
        plots[name] = {"plot_px": [left, top, right, bottom], "y_range": [ymin, ymax]}

    xlabel = "Time" if axis == "time" else "Frequency"
    offset = f" from {origin:.12g} {'s' if axis == 'time' else 'Hz'}" if origin else ""
    text((left + right) / 2, height - 22, f"{xlabel} ({unit}){offset}", 15, "#c5d3e5", "mm")
    out = BytesIO()
    image.resize((width, height), Image.Resampling.LANCZOS).save(out, "PNG")
    return Artifact(
        dict(
            width=width,
            height=height,
            analysis=analysis,
            axis=axis,
            window=[lo, hi],
            unit=unit,
            plots=plots,
        ),
        out.getvalue(),
    )
