"""Receive PNGs or temporarily spool gzip GDS for client-side rendering."""

import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..core.protocol import HarnessError

_META_KEYS = (
    "lib",
    "cell",
    "view",
    "width",
    "height",
    "roi",
    "plot_px",
    "theme",
    "top",
    "dbu",
    "layers",
    "run_id",
    "analysis",
    "signals",
)


def receive(stream, data):
    name, remaining = data["artifact_id"], data["byte_count"]
    if not re.fullmatch(r"[\w-]+", name) or remaining <= 0:
        raise HarnessError("E_RENDER", "Invalid artifact header")
    cache = Path.cwd() / ".vh_cache"
    cache.mkdir(mode=0o700, exist_ok=True)
    target = cache / f"{name}.png"
    local = data.pop("gds_gzip", None)
    with NamedTemporaryFile(dir=cache, suffix=".gds.gz" if local else ".png", delete=False) as out:
        temp = Path(out.name)
        try:
            while remaining:
                chunk = stream.read(min(remaining, 65536))
                if not chunk:
                    raise HarnessError("E_CONN", "Incomplete artifact transfer")
                out.write(chunk)
                remaining -= len(chunk)
            out.close()
            if local:
                from ..oob.layout_snap import render

                png = render(temp, **local)
                data.update(
                    png.metadata, transfer_bytes=data["byte_count"], byte_count=len(png.body)
                )
                temp.write_bytes(png.body)
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
    data["local_path"] = str(target)
    meta = {k: data[k] for k in _META_KEYS if k in data and data[k] is not None}
    if meta:
        try:
            (cache / f"{name}.meta.json").write_text(json.dumps(meta), encoding="utf-8")
        except OSError:
            pass
