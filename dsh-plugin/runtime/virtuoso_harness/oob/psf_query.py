"""Decode Spectre results in the run directory. Only projections leave this process."""

import ast
import cmath
import math
import operator
import re
import shlex
from collections import defaultdict
from difflib import get_close_matches

from virtuoso_bridge.spectre import parsers_fast, psf

from ..core.protocol import HarnessError
from . import psf_io
from .psf_io import decode as _decode

_OP = (
    "dcOpInfo.info",
    "*.info.dcOpInfo",
    "*OpInfo.info",
    "op.info",
    "dcOp.info",
    "finalTimeOP.info",
    "*oppoint*.info",
)
_WAVE = ("*.tran", "*.ac", "*.dc")
_COMPARE = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def _predicate(where):
    """Build functions only for known nodes. Never execute user-supplied Python."""
    fields = set()

    def operand(node):
        if isinstance(node, ast.Name):
            fields.add(node.id)
            return lambda row: row[node.id]
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, int, float)):
            return lambda row: node.value
        if (
            isinstance(node, ast.UnaryOp)
            and isinstance(node.op, (ast.USub, ast.UAdd))
            and isinstance(node.operand, ast.Constant)
            and isinstance(node.operand.value, (float, int))
        ):
            sign = -1 if isinstance(node.op, ast.USub) else 1
            return lambda row: sign * node.operand.value
        raise ValueError("Expected an OP field name or literal")

    def visit(node):
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            test = visit(node.operand)
            return lambda row: not test(row)
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _COMPARE:
            left, right = operand(node.left), operand(node.comparators[0])
            compare = _COMPARE[type(node.ops[0])]
            return lambda row: compare(left(row), right(row))
        if isinstance(node, ast.BoolOp):
            combine = all if isinstance(node.op, ast.And) else any
            terms = [visit(item) for item in node.values]
            return lambda row: combine(t(row) for t in terms)
        raise ValueError("Only comparisons and logical operators are allowed in --where")

    if not where:
        return lambda row: True, fields
    # Preserve punctuation inside quoted instance names such as "vdd!".
    operators = {"&&": " and ", "||": " or ", "!": " not "}
    expr = re.sub(
        r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|&&|\|\||!(?!=)""",
        lambda m: operators.get(m[0], m[0]),
        where,
    )
    try:
        tree = ast.parse(expr.strip(), mode="eval")
        return visit(tree.body), fields
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("Invalid --where expression") from exc


def _result(root, analysis, patterns):
    if analysis:
        return psf_io.result_file(root, analysis)
    for pattern in patterns:
        if next(root.rglob(pattern), None):
            return psf.result_file(root, pattern)
    raise ValueError(
        f"No default PSF result. Use vh sim list {root.name} and select a file with --analysis"
    )


def _names(text):
    names = [s.strip() for s in text.split(",")]
    if not all(names):
        raise ValueError("Expected comma-separated names")
    return names


def _missing(label, missing, available, analysis, run_id):
    key = sorted(missing)[0]
    nearby = get_close_matches(key, sorted(available), n=3)
    hint = f" Nearby: {', '.join(nearby)}." if nearby else ""
    return ValueError(
        f"{label}: {key}.{hint} Try vh sim list {run_id} --analysis {shlex.quote(analysis)}"
    )


def operating_points(root, analysis=None):
    path = _result(root, analysis, (*_OP, "*.dc"))
    devices = defaultdict(dict)
    for key, value in _decode(path, op_only=True).items():
        name, sep, field = key.rpartition(":")
        if sep and not isinstance(value, (list, complex)):
            devices[name][field] = value
    if not devices:
        raise ValueError(
            f"No device operating points in {path.name}. Check the analysis and save instance:oppoint"
        )
    return path.name, dict(devices)


def _op(root, analysis, where=None, fields=None, limit=50, run_id="ID"):
    test, used = _predicate(where)
    if not 1 <= limit <= 1000:
        raise ValueError("--limit must be between 1 and 1000")
    file, devices = operating_points(root, analysis)
    available = {"inst"} | {key for row in devices.values() for key in row}
    columns = _names(fields) if fields else sorted(used - {"inst"})
    missing = (used | set(columns)) - available
    if missing:
        raise _missing("Unknown OP fields", missing, available, analysis or file, run_id)
    rows, count = [], 0
    for inst, params in devices.items():
        row = dict(params, inst=inst)
        try:
            if not test(row):
                continue
        except (KeyError, TypeError):
            continue  # Device models expose different sets and types of fields.
        count += 1
        if len(rows) < limit:
            rows.append({"inst": inst, **{k: row[k] for k in columns if k in row}})
    return {"analysis": analysis or file, "matched": count, "rows": rows}


def _metric(expr):
    match = re.fullmatch(r"(min|max|mean|rms|first|last|pp|freq|period)\((.+)\)", expr)
    return match.groups() if match else (None, expr)


def select(path, names, run_id):
    # A filtered point file can be empty on a complete miss. Consult its
    # unfiltered catalogue only on the error path, just like a swept file.
    try:
        data = _decode(path, names)
        missing = set(names) - data.keys()
        if not missing:
            return data
        raise ValueError(f"Missing samples in {path.name}: {sorted(missing)[0]}")
    except ValueError:
        axis, available = _decode(path, catalog=True)
        missing = set(names) - available.keys()
        if axis:
            missing.discard(axis["name"])
        if missing:
            raise _missing(
                f"Missing in {path.name}", missing, available, path.name, run_id
            ) from None
        raise


def _read(root, analysis, names, wave, run_id="ID"):
    patterns = (*_WAVE, *_OP)
    if all(":" in name for name in names):
        patterns = (*_OP, *_WAVE)
    path = _result(root, analysis, _WAVE if wave else patterns)
    data = select(path, names, run_id)
    # Bridge returns the sweep variable first, including arbitrary DC sweep names.
    first = next(iter(data))
    axis = first if isinstance(data[first], list) else None
    series = {name: data[name] for name in names}
    if axis and not all(math.isfinite(v) for v in data[axis]):
        raise ValueError("Non-finite sweep axis")
    for name, value in series.items():
        if isinstance(value, str):
            continue
        samples = value if isinstance(value, list) else [value]
        if not samples or not all(map(cmath.isfinite, samples)):
            raise ValueError(f"Missing or non-finite samples in {name}")
    return analysis or path.name, axis, data.get(axis), series


def _magnitudes(values):
    if isinstance(values, list):
        return [abs(v) if isinstance(v, complex) else v for v in values]
    return values


def _measure(metric, values, axis, x):
    if not isinstance(values, list):
        if metric:
            raise ValueError(f"{metric} needs a waveform")
        if isinstance(values, complex):
            return {"real": values.real, "imag": values.imag}
        return values
    if metric in ("period", "freq"):
        if axis != "time":
            raise ValueError(f"{metric} needs a time sweep")
        result = parsers_fast.measure_period(x, values)
        if not result:
            raise ValueError("Fewer than two rising crossings")
        return result["period_s" if metric == "period" else "freq_hz"]
    stats = parsers_fast.signal_stats(values)
    if metric == "pp":
        return stats["max"] - stats["min"]
    return stats[metric] if metric else stats


def _resample_onto(src_x, src_y, dst_x):
    from bisect import bisect_left

    out = []
    n = len(src_x)
    for xv in dst_x:
        i = bisect_left(src_x, xv)
        if i <= 0:
            out.append(src_y[0])
        elif i >= n:
            out.append(src_y[-1])
        elif src_x[i] == xv:
            out.append(src_y[i])
        else:
            f = (xv - src_x[i - 1]) / (src_x[i] - src_x[i - 1])
            out.append(src_y[i - 1] + f * (src_y[i] - src_y[i - 1]))
    return out


def _finite(values):
    if any(isinstance(v, float) and not math.isfinite(v) for v in values):
        raise ValueError("Non-finite PSF result")


def request(directory, method, params):
    analysis = params.get("analysis")
    run_id = params["run_id"]
    if method == "sim.list":
        return psf_io.catalogue(
            directory,
            analysis,
            params.get("match", "*"),
            params.get("limit", 20),
            params.get("offset", 0),
        )
    if method == "sim.op":
        result = _op(
            directory,
            analysis,
            params.get("where"),
            params.get("fields"),
            params.get("limit", 50),
            run_id,
        )
        for row in result["rows"]:
            _finite(row.values())
        return result
    if method == "snap.wave":
        from .wave_snap import export_data, render

        names = _names(params["signals"])
        file, axis, x, data = _read(directory, analysis, names, True, run_id)
        if axis not in ("time", "freq", "frequency"):
            raise HarnessError("E_RENDER", "Select a transient or AC sweep")

        compare_pairs = []
        overlay = bool(params.get("overlay", False))
        if params.get("_compare_dir") is not None:
            cmp_dir = params["_compare_dir"]
            cmp_run = params["_compare_run_id"]
            cmp_an = params.get("_compare_analysis") or analysis
            _, cmp_axis, cmp_x, cmp_data = _read(cmp_dir, cmp_an, names, True, cmp_run)
            if cmp_axis != axis:
                raise HarnessError("E_RENDER", f"Compare run axis {cmp_axis} differs from {axis}")
            merged = {}
            for name in names:
                base_lbl = f"{name} ({run_id[:6]})"
                cmp_lbl = f"{name} ({cmp_run[:6]})"
                merged[base_lbl] = data[name]
                # Resample compare signal onto primary sweep x if grids differ
                if cmp_x == x:
                    merged[cmp_lbl] = cmp_data[name]
                else:
                    merged[cmp_lbl] = _resample_onto(cmp_x, cmp_data[name], x)
                compare_pairs.append((base_lbl, cmp_lbl))
            data = merged
            overlay = True

        fmt = params.get("format", "png")
        if fmt == "json":
            return export_data(
                run_id,
                file,
                axis,
                x,
                data,
                params.get("window"),
                mode=params.get("mode", "auto"),
                x_scale=params.get("x_scale", "auto"),
                overlay=overlay,
                compare_pairs=compare_pairs,
            )
        return render(
            run_id,
            file,
            axis,
            x,
            data,
            params.get("window"),
            mode=params.get("mode", "auto"),
            x_scale=params.get("x_scale", "auto"),
            overlay=overlay,
            markers=bool(params.get("markers", True)),
            compare_pairs=compare_pairs,
            theme=params.get("theme", "light"),
        )
    terms = {expr: _metric(expr) for expr in _names(params["expr"])}
    names = [name for metric, name in terms.values()]
    file, axis, x, data = _read(directory, analysis, names, False, run_id)
    projected = {name: _magnitudes(values) for name, values in data.items()}
    values = {
        expr: _measure(metric, projected[name], axis, x) for expr, (metric, name) in terms.items()
    }
    for value in values.values():
        _finite(value.values() if isinstance(value, dict) else [value])
    return {"analysis": file, "values": values}
