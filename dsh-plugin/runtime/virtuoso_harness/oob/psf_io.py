"""Read binary PSF on the daemon and expose a paged catalogue without trace samples."""

import os
import re
import subprocess
from fnmatch import fnmatchcase
from glob import escape
from itertools import chain
from tempfile import TemporaryFile

from virtuoso_bridge.spectre import parsers, parsers_fast, psf

_DECL = re.compile(r'^"([^"]+)"\s+(?:"([^"]+)"|(FLOAT|INT|COMPLEX|STRING|STRUCT)\b)')
_KINDS = {"FLOAT": "real", "INT": "integer", "COMPLEX": "complex", "STRING": "string"}


def result_file(root, name):
    # The bridge accepts globs. A name returned by list must also work for buses.
    try:
        return psf.result_file(root, escape(name))
    except ValueError as exc:
        raise ValueError(
            f"Expected one result named {name!r}. Use vh sim list {root.name} and select a relative path."
        ) from exc


def _metadata(lines, data):
    """Resolve trace types and per-instance STRUCT units from actual declarations."""
    section = struct = current = None
    types, signals, axis = {}, {}, {}
    for raw in lines:
        line = raw.strip()
        if line in parsers_fast._SECTIONS:
            section, current, struct = line, None, None
            continue
        if line.startswith('"units" ') and current is not None:
            unit = re.match(r'^"units"\s+"([^"]+)"', line)
            if unit:
                current["unit"] = unit[1]
            continue
        if line.startswith(") PROP("):
            struct = current = None
        elif line == ")":
            current = None
        elif current is None and (match := _DECL.match(line)):
            name, ref, kind = match.groups()
            if section == "TYPE":
                if kind == "STRUCT":
                    struct = name
                    continue
                current = types[struct, name] = {"type": _KINDS.get(kind, "unknown")}
            elif section in ("SWEEP", "TRACE", "VALUE"):
                current = dict(types.get((None, ref), {}))
                if section == "SWEEP":
                    axis = {"name": name, **current}
                    current = axis
                elif kind != "STRUCT":
                    signals[name] = current
                    if ref:
                        current["_ref"] = ref
            if "PROP(" not in line:
                current = None

    items = {}
    for name in signals if axis else data:
        info = signals.get(name, {})
        if not info and ":" in name:
            inst, field = name.rsplit(":", 1)
            info = types.get((signals.get(inst, {}).get("_ref"), field), {})
        item = {"name": name, "type": info.get("type", "unknown")}
        if "unit" in info:
            item["unit"] = info["unit"]
        items[name] = item
    return axis or None, items


def _point_values(stream, signals):
    # psf -t can emit every DC value. Keep only selected scalars or their parent STRUCT.
    wanted = set(signals) | {name.rpartition(":")[0] for name in signals}
    depth, keep = 0, False
    for line in stream:
        text, depth = parsers_fast._strip_prop_from_line(line, depth)
        if match := parsers_fast._RE_KV.match(text):
            keep = match[1] in wanted
        if keep and text:
            yield text


def decode(path, signals=(), *, catalog=False, op_only=False):
    cmd = [os.getenv("VH_PSF", "psf"), "-f", "%.17g"]
    if signals and path.suffix not in (".info", ".dcOpInfo"):
        cmd.append("-s")
        for name in dict.fromkeys(signals):
            cmd.extend(["-t", name])
    with (
        TemporaryFile() as err,
        subprocess.Popen(
            [*cmd, "-i", path],
            stdout=subprocess.PIPE,
            stderr=err,
            text=True,
            errors="replace",
        ) as proc,
    ):
        with proc.stdout as stream:
            header = []
            for line in stream:
                header.append(line)
                if line.strip() == "VALUE":
                    break
            swept = any(line.strip() == "SWEEP" for line in header)
            if swept and header[-1].strip() != "VALUE":
                raise ValueError(f"Cannot decode {path.name}: missing VALUE section")
            if swept and op_only:
                raise ValueError(
                    f"{path.name} is a sweep. Select a single operating point with --analysis"
                )
            if swept and catalog:
                # Stop the reader at VALUE. No waveform is materialized for discovery.
                return _metadata(header, {})
            if swept and signals:
                data = parsers_fast._parse_stream(chain(header, stream), set(signals))
            else:
                # The full parser handles both single-point .dc and nested STRUCT fields.
                body = "\n".join(_point_values(stream, signals)) if signals else stream.read()
                text = "".join(header) + body
                data = parsers._parse_psf_ascii_content(text)
        if proc.wait() or not data:
            err.seek(0)
            reason = err.read().decode(errors="replace").strip().splitlines()
            raise ValueError(f"Cannot decode {path.name}: {reason[-1] if reason else 'empty PSF'}")
    if catalog:
        return _metadata(text.splitlines(), data)
    return data


def files(root):
    # Binary PSF has a Clarissa trailer. Check only the fixed footer, including for
    # nonstandard OCEAN filenames, and skip simulator logs and job bookkeeping.
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink() or path.stat().st_size < 12:
            continue
        with path.open("rb") as stream:
            stream.seek(-12, os.SEEK_END)
            if stream.read(8) == b"Clarissa":
                yield path.relative_to(root).as_posix()


def catalogue(root, analysis=None, match="*", limit=20, offset=0):
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("Use --limit 1..100 and --offset >= 0")
    result = {}
    if analysis:
        path = result_file(root, analysis)
        axis, items = decode(path, catalog=True)
        result.update(analysis=analysis, axis=axis)
    else:
        items = {name: {"name": name, "type": "file"} for name in files(root)}
    names = sorted(
        name
        for name in items
        if fnmatchcase(name, match)
        or (not analysis and fnmatchcase(name.rsplit("/", 1)[-1], match))
    )
    end = offset + limit
    return dict(
        result,
        matched=len(names),
        items=[items[name] for name in names[offset:end]],
        next_offset=end if end < len(names) else None,
    )
