"""Headless KLayout camera. All coordinates outside KLayout are in microns."""

import math
import re
import xml.etree.ElementTree as ET
from io import BytesIO

from ..core.protocol import Artifact, HarnessError
from .wave_snap import _ticks

_PALETTE = ("#61bffc", "#54dbac", "#ffbf59", "#cda0ff", "#fa8baf", "#95dbe8")


def _deps():
    try:
        import klayout.db as db
        from PIL import Image, ImageDraw, ImageFont

        return db, Image, ImageDraw, ImageFont
    except (ImportError, OSError, RuntimeError) as exc:
        raise HarnessError(
            "E_RENDER", f"Install the snap extra (KLayout and Pillow): {exc}"
        ) from exc


def render_side(side):
    if side == "local":
        return side
    if side not in ("remote", "auto"):
        raise HarnessError("E_RENDER", "Expected render side auto, remote or local")
    try:
        _deps()
    except HarnessError:
        if side == "auto":
            return "local"
        raise
    return "remote"


def box(text):
    try:
        bounds = [float(n) for n in text.split(",")]
        x0, y0, x1, y1 = bounds
        if x0 < x1 and y0 < y1 and all(map(math.isfinite, bounds)):
            return bounds
    except ValueError:
        pass
    raise HarnessError("E_RENDER", f"Expected increasing x1,y1,x2,y2 in microns: {text}")


def _properties(path, names, colors):
    try:
        root = ET.parse(path)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid .lyp: {exc}") from exc
    for node in root.iter():
        source = node.findtext("source", "").strip()
        match = re.search(r"(\d+/\d+)(?:@[^ ]+)?$", source)
        if not match:
            continue
        pair = match[1]
        label = node.findtext("name", "").strip()
        for name in (label, label.split("(")[0].strip(), source[: match.start()].strip()):
            if name:
                names[name] = pair
        for tag in ("fill-color", "frame-color"):
            color = node.findtext(tag, "").strip()
            if re.fullmatch("#[0-9a-fA-F]{6}", color):
                colors[pair] = color
                break


def select_layers(layers, layer_map=None, lyp=None):
    """Resolve only the selected names and colors before any local fallback."""
    names, colors = {}, {}
    if lyp:
        _properties(lyp, names, colors)
    if layer_map:
        for row in layer_map.read_text(errors="replace").splitlines():
            fields = row.split()
            if len(fields) < 4 or not (fields[2].isdigit() and fields[3].isdigit()):
                continue
            layer, purpose, number, datatype = fields[:4]
            pair = f"{int(number)}/{int(datatype)}"
            names[f"{layer}/{purpose}"] = pair
            if purpose == "drawing":
                names[layer] = pair
    selected = {}
    for token in layers.split(","):
        name = token.strip()
        pair = names.get(name, name)
        if not re.fullmatch(r"\d+/\d+", pair):
            raise ValueError(f"Unknown layer '{name}'. Use N/D, --layer-map or --lyp")
        if pair not in selected:
            color = colors.get(pair, _PALETTE[len(selected) % len(_PALETTE)])
            selected[pair] = dict(pair=pair, name=name, color=color)
    return list(selected.values())


def render(path, *, top, roi, layers, drc):
    db, Image, ImageDraw, ImageFont = _deps()
    try:
        mapping = db.LayerMap()
        for i, layer in enumerate(layers):
            mapping.map(layer["pair"], i)
        options = db.LoadLayoutOptions()
        options.set_layer_map(mapping, False)
        layout = db.Layout()
        layout.read(str(path), options)  # Read only selected layers, including from .gds.gz.
        cell = layout.cell(top)
        if cell is None:
            raise ValueError(f"No GDS structure named {top}")
        dbu = layout.dbu
        bounds = [f(n / dbu) for f, n in zip((math.floor, math.floor, math.ceil, math.ceil), roi)]
        if max(map(abs, bounds)) > 2**31 - 1:
            raise ValueError("ROI outside KLayout database coordinate range")
        clip = db.Box(*bounds)
        regions = []
        for layer in layers:
            pair = layer["pair"]
            index = layout.find_layer(*map(int, pair.split("/")))
            # LayerMap can pre-create empty layers. Test the hierarchy, not just the ROI.
            if index is None or cell.bbox(index).empty():
                raise ValueError(f"No layer {pair} in GDS. Check the strmout layer map")
            shapes = cell.begin_shapes_rec_overlapping(index, clip)
            regions.append((db.Region(shapes) & db.Region(clip)).merged())
        return _draw(Image, ImageDraw, ImageFont, top, roi, dbu, layers, regions, drc)
    except (RuntimeError, ValueError, OSError, ArithmeticError, TypeError) as exc:
        raise HarnessError("E_RENDER", f"Cannot render layout: {exc}") from exc


def _draw(Image, ImageDraw, ImageFont, name, roi, dbu, layers, regions, drc):
    x0, y0, x1, y1 = roi
    dx, dy = x1 - x0, y1 - y0
    zoom = min(1100 / dx, 840 / dy)
    w, h = max(1, round(dx * zoom)), max(1, round(dy * zoom))
    width = max(800, w + 150)
    columns = width // 225
    left = (width - w + 50) // 2
    top = 113 + 27 * math.ceil(len(layers) / columns)
    right, bottom = left + w, top + h
    height = bottom + 66
    scale = 2
    image = Image.new("RGB", (width * scale, height * scale), "#0b1220")
    draw = ImageDraw.Draw(image)
    fonts = {}

    def text(x, y, label, size=14, color="#adbed3", anchor="lm"):
        if size not in fonts:
            for font in ("DejaVuSans.ttf", "Arial.ttf"):
                try:
                    fonts[size] = ImageFont.truetype(font, size * scale)
                    break
                except OSError:
                    continue
            else:
                fonts[size] = ImageFont.load_default(size * scale)
        if not getattr(fonts[size], "path", None):
            label = label.replace("µ", "u").replace("×", "x")
        draw.text((x * scale, y * scale), label, font=fonts[size], fill=color, anchor=anchor)

    def px(x):
        return (x - x0) / dx * w

    def py(y):
        return (y1 - y) / dy * h

    text(32, 34, "Layout", 23, "#f3f7ff")
    text(136, 35, name[:40], 18, "#c1cfe0")
    text(width - 32, 34, f"{dx:g} × {dy:g} µm", 16, anchor="rm")
    draw.line((32 * scale, 60 * scale, (width - 32) * scale, 60 * scale), "#344358", scale)
    plot = Image.new("RGB", (w * scale, h * scale), "#111e30")
    grid = ImageDraw.Draw(plot)
    for x in _ticks(x0, x1, max(1, w // 105)):
        p = px(x)
        grid.line((p * scale, 0, p * scale, h * scale), "#25374e", scale)
        text(left + p, bottom + 20, f"{x:.9g}", anchor="mm")
    for y in _ticks(y0, y1, max(1, h // 80)):
        p = py(y)
        grid.line((0, p * scale, w * scale, p * scale), "#25374e", scale)
        text(left - 12, top + p, f"{y:.9g}", anchor="rm")
    text(left + w / 2, bottom + 46, "X (µm)", anchor="mm")
    text(left - 12, top - 23, "Y (µm)", color="#c7d6e6", anchor="rm")

    def points(ring):
        return [(round(px(p.x * dbu) * scale), round(py(p.y * dbu) * scale)) for p in ring]

    for n, (layer, region) in enumerate(zip(layers, regions)):
        row, col = divmod(n, columns)
        x, y = 32 + (width - 48) * col / columns, 81 + 27 * row
        color, label, pair = layer["color"], layer["name"], layer["pair"]
        draw.rectangle((x * scale, (y - 5) * scale, (x + 16) * scale, (y + 5) * scale), color)
        text(x + 25, y, pair if label == pair else f"{label[:13]}   {pair}", 15, color)
        # Paint outer rings first so islands inside holes survive mask subtraction.
        mask = Image.new("L", plot.size)
        fill = ImageDraw.Draw(mask)
        for poly in sorted(region.each(), key=lambda p: p.bbox().area(), reverse=True):
            fill.polygon(points(poly.each_point_hull()), 105)
            for i in range(poly.holes()):
                fill.polygon(points(poly.each_point_hole(i)), 0)
        plot.paste(color, (0, 0, *plot.size), mask)

    edges = ImageDraw.Draw(plot)
    for layer, region in zip(layers, regions):
        for poly in region.each():
            for i in range(-1, poly.holes()):
                ring = points(poly.each_point_hull() if i == -1 else poly.each_point_hole(i))
                edges.line(ring + ring[:1], layer["color"], scale + 1, joint="curve")
    image.paste(plot, (left * scale, top * scale))
    draw.rectangle(
        (left * scale, top * scale, right * scale, bottom * scale), outline="#536983", width=scale
    )

    markers = []
    for i, original in enumerate(drc, 1):
        a, b, c, d = original
        a, b, c, d = max(a, x0), max(b, y0), min(c, x1), min(d, y1)
        if a >= c or b >= d:
            continue
        rect = [left + round(px(a)), top + round(py(d)), left + round(px(c)), top + round(py(b))]
        center = [left + round(px((a + c) / 2)), top + round(py((b + d) / 2))]
        markers.append(dict(id=i, bbox=original, bbox_px=rect, pixel=center))
        draw.rectangle([v * scale for v in rect], outline="#ff546b", width=3 * scale)
        x, y = min(right - 12, rect[0] + 12), max(top + 12, rect[1] - 12)
        draw.ellipse(
            ((x - 11) * scale, (y - 11) * scale, (x + 11) * scale, (y + 11) * scale), "#d8324e"
        )
        text(x, y, str(i), 13, "#ffffff", "mm")

    buffer = BytesIO()
    image.resize((width, height), Image.Resampling.LANCZOS).save(buffer, "PNG")
    return Artifact(
        dict(
            width=width,
            height=height,
            top=name,
            roi=roi,
            dbu=dbu,
            plot_px=[left, top, right, bottom],
            layers=[layer["pair"] for layer in layers],
            colors={layer["pair"]: layer["color"] for layer in layers},
            drc=markers,
        ),
        buffer.getvalue(),
    )
