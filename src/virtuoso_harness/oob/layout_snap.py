"""Headless KLayout camera styled as a neutral dark EDA viewer (boxed axes, ticks, hatch, scale bar, DRC)."""

import math
import re
import xml.etree.ElementTree as ET
from io import BytesIO
from pathlib import Path

from ..core.protocol import Artifact, HarnessError
from .wave_snap import _FONT_BOLD, _FONT_MONO, _FONT_REGULAR, _paste_rotated_label, _ticks

# Classic neutral EDA layer palette (inspired by Cadence Virtuoso / KLayout default display.drf)
_PALETTE = (
    "#4b8df8",  # M1 steel blue
    "#e05a47",  # M2 brick red
    "#4caf7a",  # M3 emerald green
    "#c76bcd",  # poly magenta
    "#eab308",  # via / contact gold
    "#22b8cf",  # M4 cyan
    "#f08080",  # diff coral
    "#94d82d",  # top metal lime
)
_BG = "#111214"
_SURFACE = "#16171a"
_SPINE = "#525866"
_RULE = "#2c3038"
_GRID = "#23262e"
_TEXT_PRI = "#eceef2"
_TEXT_SEC = "#b0b6c2"
_TEXT_MUTED = "#7e8594"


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


def _layer_tables(layer_map=None, lyp=None):
    names, rev_names, colors = {}, {}, {}
    if lyp:
        _properties(lyp, names, colors)
        for name, pair in names.items():
            rev_names.setdefault(pair, name)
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
                rev_names.setdefault(pair, layer)
            else:
                rev_names.setdefault(pair, f"{layer}/{purpose}")
    return names, rev_names, colors


def select_layers(layers, layer_map=None, lyp=None):
    """Resolve selected names/colors, or return auto-discovery spec."""
    names, rev_names, colors = _layer_tables(layer_map, lyp)
    if not layers or str(layers).strip().lower() == "auto":
        return {"auto": True, "rev_names": rev_names, "colors": colors}
    selected = {}
    for token in str(layers).split(","):
        name = token.strip()
        if not name:
            continue
        pair = names.get(name, name)
        if not re.fullmatch(r"\d+/\d+", pair):
            raise ValueError(f"Unknown layer '{name}'. Use N/D, 'auto', --layer-map or --lyp")
        if pair not in selected:
            color = colors.get(pair, _PALETTE[len(selected) % len(_PALETTE)])
            selected[pair] = dict(pair=pair, name=name, color=color)
    if not selected:
        raise ValueError("Select at least one layer or use 'auto'")
    return list(selected.values())


def _auto_roi_from_cell(cell, dbu, indices, drc_boxes):
    bbox = None
    for idx in indices:
        lb = cell.bbox(idx)
        if not lb.empty():
            bbox = lb if bbox is None else (bbox + lb)
    if bbox is None or bbox.empty():
        bbox = cell.bbox()
    if bbox.empty() and drc_boxes:
        x0 = min(b[0] for b in drc_boxes)
        y0 = min(b[1] for b in drc_boxes)
        x1 = max(b[2] for b in drc_boxes)
        y1 = max(b[3] for b in drc_boxes)
    elif bbox.empty():
        raise ValueError("Layout cell is empty; supply --roi explicitly")
    else:
        x0, y0 = bbox.left * dbu, bbox.bottom * dbu
        x1, y1 = bbox.right * dbu, bbox.top * dbu
    dx = max(x1 - x0, 0.5)
    dy = max(y1 - y0, 0.5)
    pad_x, pad_y = dx * 0.1, dy * 0.1
    return [round(x0 - pad_x, 4), round(y0 - pad_y, 4), round(x1 + pad_x, 4), round(y1 + pad_y, 4)]


def _make_hatch_tile(Image, ImageDraw, mode: int, scale: int, alpha: int = 120):
    step = 9 * scale
    tile = Image.new("L", (step, step), 0)
    td = ImageDraw.Draw(tile)
    w = max(1, scale)
    if mode % 4 == 0:
        td.line((0, step - 1, step - 1, 0), fill=alpha, width=w)
    elif mode % 4 == 1:
        td.line((0, 0, step - 1, step - 1), fill=alpha, width=w)
    elif mode % 4 == 2:
        td.line((0, step - 1, step - 1, 0), fill=int(alpha * 0.8), width=w)
        td.line((0, 0, step - 1, step - 1), fill=int(alpha * 0.8), width=w)
    else:
        td.line((0, step // 2, step - 1, step // 2), fill=alpha, width=w)
        td.line((step // 2, 0, step // 2, step - 1), fill=alpha, width=w)
    return tile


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


def render(
    path,
    *,
    top,
    roi=None,
    layers=None,
    drc=None,
    drc_labels=None,
    hide_labels: bool = False,
    label_size: float = 10.5,
):
    db, Image, ImageDraw, ImageFont = _deps()
    drc = list(drc or [])
    drc_labels = list(drc_labels or [])
    try:
        auto_layers = isinstance(layers, dict) and layers.get("auto")
        layout = db.Layout()
        if auto_layers or not layers:
            layout.read(str(path))
        else:
            mapping = db.LayerMap()
            for i, layer in enumerate(layers):
                mapping.map(layer["pair"], i)
            options = db.LoadLayoutOptions()
            options.set_layer_map(mapping, False)
            layout.read(str(path), options)

        cell = layout.cell(top)
        if cell is None:
            raise ValueError(f"No GDS structure named {top}")
        dbu = layout.dbu

        resolved_layers = []
        layer_indices = []
        if auto_layers or not layers:
            rev_names = (layers or {}).get("rev_names", {}) if isinstance(layers, dict) else {}
            colors = (layers or {}).get("colors", {}) if isinstance(layers, dict) else {}
            for idx in layout.layer_indexes():
                if cell.bbox(idx).empty():
                    continue
                info = layout.get_info(idx)
                pair = f"{info.layer}/{info.datatype}"
                name = rev_names.get(pair, pair)
                color = colors.get(pair, _PALETTE[len(resolved_layers) % len(_PALETTE)])
                resolved_layers.append(dict(pair=pair, name=name, color=color))
                layer_indices.append(idx)
                if len(resolved_layers) >= 16:
                    break
            if not resolved_layers:
                raise ValueError(f"No non-empty GDS layers found in {top}")
        else:
            for layer in layers:
                pair = layer["pair"]
                index = layout.find_layer(*map(int, pair.split("/")))
                if index is None or cell.bbox(index).empty():
                    raise ValueError(f"No layer {pair} in GDS. Check the strmout layer map")
                resolved_layers.append(layer)
                layer_indices.append(index)

        resolved_roi = roi if roi is not None else _auto_roi_from_cell(cell, dbu, layer_indices, drc)
        bounds = [f(n / dbu) for f, n in zip((math.floor, math.floor, math.ceil, math.ceil), resolved_roi)]
        if max(map(abs, bounds)) > 2**31 - 1:
            raise ValueError("ROI outside KLayout database coordinate range")
        clip = db.Box(*bounds)

        regions = []
        texts = []
        for idx in layer_indices:
            shapes = cell.begin_shapes_rec_overlapping(idx, clip)
            regions.append((db.Region(shapes) & db.Region(clip)).merged())
            if not hide_labels:
                it = cell.begin_shapes_rec_overlapping(idx, clip)
                while not it.at_end() and len(texts) < 80:
                    sh = it.shape()
                    if sh.is_text():
                        txt = sh.text
                        pt = it.trans() * db.Point(txt.x, txt.y)
                        texts.append((txt.string, pt.x * dbu, pt.y * dbu))
                    it.next()

        return _draw(
            Image,
            ImageDraw,
            ImageFont,
            top,
            resolved_roi,
            dbu,
            resolved_layers,
            regions,
            texts,
            drc,
            drc_labels,
            hide_labels=hide_labels,
            label_size=label_size,
        )
    except (RuntimeError, ValueError, OSError, ArithmeticError, TypeError) as exc:
        raise HarnessError("E_RENDER", f"Cannot render layout: {exc}") from exc


def _scale_bar_um(dx: float) -> float:
    target = dx * 0.2
    base = 10 ** math.floor(math.log10(max(target, 1e-6)))
    return next((n * base for n in (1, 2, 5, 10) if n * base >= target), base)


def _rects_overlap(a, b, pad=2):
    return not (a[2] + pad < b[0] or a[0] - pad > b[2] or a[3] + pad < b[1] or a[1] - pad > b[3])


def _draw_non_overlapping_labels(edges, texts, *, x0, y0, x1, y1, px, py, w, h, scale, lbl_font, clean):
    """Place GDS pin/net labels without mutual overlap, adding subtle pill halos and leaders."""
    # Deduplicate identical labels at nearly identical positions
    deduped = []
    seen = []
    for txt, tx, ty in texts:
        text = str(txt or "").strip()
        if not text or not (x0 <= tx <= x1 and y0 <= ty <= y1):
            continue
        ux, vy = px(tx) * scale, py(ty) * scale
        if any(s == text and abs(sx - ux) < 8 * scale and abs(sy - vy) < 8 * scale for s, sx, sy in seen):
            continue
        seen.append((text, ux, vy))
        deduped.append((text, ux, vy))

    # Sort bottom-to-top, left-to-right so port rows stagger deterministically
    deduped.sort(key=lambda item: (round(item[2] / (10 * scale)), item[1]))
    placed_boxes = []
    pad_x = 4 * scale
    pad_y = 2 * scale
    max_w = w * scale
    max_h = h * scale

    for raw_text, ux, vy in deduped:
        label = raw_text if len(raw_text) <= 36 else f"{raw_text[:22]}...{raw_text[-10:]}"
        label = clean(label)
        tb = edges.textbbox((0, 0), label, font=lbl_font)
        tw = (tb[2] - tb[0]) + 2 * pad_x
        th = (tb[3] - tb[1]) + 2 * pad_y
        step_y = th + 4 * scale
        step_x = max(tw // 2 + 8 * scale, 22 * scale)

        candidates = [
            (0, 0),
            (0, -step_y),
            (0, step_y),
            (0, -2 * step_y),
            (0, 2 * step_y),
            (step_x, -step_y),
            (-step_x, -step_y),
            (step_x, step_y),
            (-step_x, step_y),
            (0, -3 * step_y),
            (0, 3 * step_y),
            (step_x, 0),
            (-step_x, 0),
        ]
        chosen = None
        for dx_off, dy_off in candidates:
            cx = min(max(ux + dx_off, tw / 2 + 3 * scale), max_w - tw / 2 - 3 * scale)
            cy = min(max(vy + dy_off, th / 2 + 3 * scale), max_h - th / 2 - 3 * scale)
            box_rect = (cx - tw / 2, cy - th / 2, cx + tw / 2, cy + th / 2)
            if not any(_rects_overlap(box_rect, prev, pad=2 * scale) for prev in placed_boxes):
                chosen = (cx, cy, box_rect)
                break
        if chosen is None:
            cx = min(max(ux, tw / 2 + 3 * scale), max_w - tw / 2 - 3 * scale)
            cy = min(max(vy - step_y, th / 2 + 3 * scale), max_h - th / 2 - 3 * scale)
            chosen = (cx, cy, (cx - tw / 2, cy - th / 2, cx + tw / 2, cy + th / 2))

        cx, cy, box_rect = chosen
        placed_boxes.append(box_rect)
        if abs(cx - ux) > 3 * scale or abs(cy - vy) > 3 * scale:
            edges.line((ux, vy, cx, cy), fill=(226, 232, 240, 155), width=max(1, scale // 2))
            r = 2 * scale
            edges.ellipse((ux - r, vy - r, ux + r, vy + r), fill="#f8fafc")
        edges.rectangle(
            box_rect,
            fill=(17, 18, 20, 212),
            outline=(100, 110, 130, 185),
            width=max(1, scale // 2),
        )
        edges.text((cx, cy), label, font=lbl_font, fill="#f8fafc", anchor="mm")


def _draw(
    Image,
    ImageDraw,
    ImageFont,
    name,
    roi,
    dbu,
    layers,
    regions,
    texts,
    drc,
    drc_labels,
    *,
    hide_labels: bool = False,
    label_size: float = 10.5,
):
    x0, y0, x1, y1 = roi
    dx, dy = x1 - x0, y1 - y0
    zoom = min(1040 / dx, 760 / dy)
    w, h = max(1, round(dx * zoom)), max(1, round(dy * zoom))
    left = 104
    right_pad = 36
    width = max(920, left + w + right_pad)
    left = (width - w + 56) // 2
    columns = max(1, (width - 140) // 170)
    legend_rows = math.ceil(len(layers) / columns)
    top = 74 + 22 * legend_rows
    right, bottom = left + w, top + h
    height = bottom + 64
    scale = 2

    image = Image.new("RGB", (width * scale, height * scale), _BG)
    draw = ImageDraw.Draw(image, "RGBA")
    fonts = {}

    def font(size, *, bold=False, mono=False):
        key = (size, bold, mono)
        if key not in fonts:
            fonts[key] = _load_font(ImageFont, max(8, round(size * scale)), bold=bold, mono=mono)
        return fonts[key]

    def _has_glyph(fnt, ch: str) -> bool:
        try:
            # Pillow TrueType fonts return identical missing-glyph boxes for tofu; compare against control char
            m_ch = list(fnt.getmask(ch))
            m_bad = list(fnt.getmask("\ufffe"))
            return bool(m_ch) and m_ch != m_bad
        except Exception:
            return False

    f_probe = font(13)
    ascii_only = (
        not getattr(f_probe, "path", None)
        or not _has_glyph(f_probe, "µ")
        or not _has_glyph(f_probe, "×")
        or not _has_glyph(f_probe, "—")
    )

    def clean(label):
        return (
            label.replace("µ", "u").replace("×", "x").replace("—", "-")
            if ascii_only
            else label
        )

    def px(x):
        return (x - x0) / dx * w

    def py(y):
        return (y1 - y) / dy * h

    # Minimal technical header
    draw.text((left * scale, 22 * scale), clean(f"Layout — {name[:48]}"), font=font(16, bold=True), fill=_TEXT_PRI, anchor="lm")
    meta_txt = f"{dx:.4g} × {dy:.4g} µm  |  {len(layers)} layers"
    if drc:
        meta_txt += f"  |  {len(drc)} DRC"
    draw.text((right * scale, 22 * scale), clean(meta_txt), font=font(11.5, mono=True), fill=_TEXT_MUTED, anchor="rm")
    draw.line((left * scale, 42 * scale, right * scale, 42 * scale), fill=_RULE, width=scale)

    # Rotated vertical Y-axis title
    _paste_rotated_label(
        image,
        Image,
        ImageDraw,
        clean("Y (µm)"),
        font(12, bold=True),
        _TEXT_PRI,
        max(22, left - 62) * scale,
        ((top + bottom) / 2) * scale,
    )

    plot = Image.new("RGB", (w * scale, h * scale), _SURFACE)
    grid = ImageDraw.Draw(plot, "RGBA")
    tick_len = 5 * scale
    for x in _ticks(x0, x1, max(1, w // 110)):
        p = px(x)
        grid.line((p * scale, 0, p * scale, h * scale), fill=_GRID, width=scale)
        grid.line((p * scale, h * scale - tick_len, p * scale, h * scale), fill=_SPINE, width=scale)
        grid.line((p * scale, 0, p * scale, tick_len // 2), fill=_SPINE, width=scale)
        draw.text(((left + p) * scale, (bottom + 15) * scale), f"{x:.6g}", font=font(11), fill=_TEXT_SEC, anchor="mm")
    for y in _ticks(y0, y1, max(1, h // 85)):
        p = py(y)
        grid.line((0, p * scale, w * scale, p * scale), fill=_GRID, width=scale)
        grid.line((0, p * scale, tick_len, p * scale), fill=_SPINE, width=scale)
        grid.line((w * scale - tick_len // 2, p * scale, w * scale, p * scale), fill=_SPINE, width=scale)
        draw.text(((left - 9) * scale, (top + p) * scale), f"{y:.6g}", font=font(11), fill=_TEXT_SEC, anchor="rm")
    draw.text(((left + w / 2) * scale, (bottom + 42) * scale), clean("X (µm)"), font=font(12, bold=True), fill=_TEXT_PRI, anchor="mm")

    def points(ring):
        return [(round(px(p.x * dbu) * scale), round(py(p.y * dbu) * scale)) for p in ring]

    # Compact flat layer legend (square outline swatches, zero pills)
    for n, (layer, region) in enumerate(zip(layers, regions)):
        row, col = divmod(n, columns)
        lx = left + col * ((right - left) / columns)
        ly = 57 + 22 * row
        color, label, pair = layer["color"], layer["name"], layer["pair"]
        draw.rectangle(
            (lx * scale, (ly - 5) * scale, (lx + 11) * scale, (ly + 5) * scale),
            fill=color,
            outline=_TEXT_PRI,
            width=max(1, scale // 2),
        )
        draw.text(
            ((lx + 17) * scale, ly * scale),
            clean(pair if label == pair else f"{label[:16]} ({pair})"),
            font=font(11, mono=True),
            fill=_TEXT_SEC,
            anchor="lm",
        )

        base_mask = Image.new("L", plot.size, 0)
        fill = ImageDraw.Draw(base_mask)
        for poly in sorted(region.each(), key=lambda p: p.bbox().area(), reverse=True):
            fill.polygon(points(poly.each_point_hull()), 76)
            for i in range(poly.holes()):
                fill.polygon(points(poly.each_point_hole(i)), 0)
        plot.paste(color, (0, 0, *plot.size), base_mask)

        hatch_tile = _make_hatch_tile(Image, ImageDraw, n, scale, alpha=135)
        tw, th = hatch_tile.size
        hatch_full = Image.new("L", plot.size, 0)
        for hy in range(0, plot.size[1], th):
            for hx in range(0, plot.size[0], tw):
                hatch_full.paste(hatch_tile, (hx, hy))
        clipped_hatch = Image.composite(hatch_full, Image.new("L", plot.size, 0), base_mask)
        plot.paste(color, (0, 0, *plot.size), clipped_hatch)

    edges = ImageDraw.Draw(plot, "RGBA")
    for layer, region in zip(layers, regions):
        for poly in region.each():
            for i in range(-1, poly.holes()):
                ring = points(poly.each_point_hull() if i == -1 else poly.each_point_hole(i))
                edges.line(ring + ring[:1], fill=layer["color"], width=scale + 1, joint="curve")

    if not hide_labels and texts:
        _draw_non_overlapping_labels(
            edges,
            texts,
            x0=x0,
            y0=y0,
            x1=x1,
            y1=y1,
            px=px,
            py=py,
            w=w,
            h=h,
            scale=scale,
            lbl_font=font(max(7.5, min(float(label_size or 10.5), 18.0)), mono=True),
            clean=clean,
        )

    image.paste(plot, (left * scale, top * scale))
    draw.rectangle(
        (left * scale, top * scale, right * scale, bottom * scale), outline=_SPINE, width=scale
    )

    # Crisp rectangular scale bar placed OUTSIDE the plot box in the bottom-right footer
    # so it NEVER covers bottom-row pins or active geometry.
    bar_um = _scale_bar_um(dx)
    bar_px = max(28, min(round(bar_um / dx * w), max(60, w // 3))) * scale
    bx1 = right * scale
    bx0 = max((left + w // 2 + 56) * scale, bx1 - bar_px)
    by = (bottom + 46) * scale
    draw.line((bx0, by, bx1, by), fill=_TEXT_PRI, width=2 * scale)
    draw.line((bx0, by - 5 * scale, bx0, by + 1 * scale), fill=_TEXT_PRI, width=scale)
    draw.line((bx1, by - 5 * scale, bx1, by + 1 * scale), fill=_TEXT_PRI, width=scale)
    draw.text(
        ((bx0 + bx1) / 2, by - 10 * scale),
        clean(f"{bar_um:g} µm"),
        font=font(10.5, mono=True),
        fill=_TEXT_PRI,
        anchor="mm",
    )

    # Crisp rectangular DRC violation markers + numeric tag
    markers = []
    for i, original in enumerate(drc, 1):
        a, b, c, d = original
        a, b, c, d = max(a, x0), max(b, y0), min(c, x1), min(d, y1)
        if a >= c or b >= d:
            continue
        rect = [left + round(px(a)), top + round(py(d)), left + round(px(c)), top + round(py(b))]
        center = [left + round(px((a + c) / 2)), top + round(py((b + d) / 2))]
        rule_name = drc_labels[i - 1] if i - 1 < len(drc_labels) else None
        markers.append(dict(id=i, rule=rule_name, bbox=original, bbox_px=rect, pixel=center))
        draw.rectangle([v * scale for v in rect], outline="#ef4444", width=2 * scale)
        tag = f"#{i}" + (f" {rule_name}" if rule_name else "")
        tb = draw.textbbox((0, 0), clean(tag), font=font(10, mono=True))
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        tx0 = min((right - 4) * scale - (tw + 8 * scale), rect[0] * scale)
        ty0 = max((top + 2) * scale, rect[1] * scale - (th + 6 * scale))
        draw.rectangle(
            (tx0, ty0, tx0 + tw + 8 * scale, ty0 + th + 5 * scale),
            fill="#991b1b",
            outline="#f87171",
            width=scale,
        )
        draw.text((tx0 + 4 * scale, ty0 + (th + 5 * scale) / 2), clean(tag), font=font(10, mono=True), fill="#ffffff", anchor="lm")

    buffer = BytesIO()
    image.resize((width, height), Image.Resampling.LANCZOS).save(buffer, "PNG", optimize=True)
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
