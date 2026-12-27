"""Trusted Python measurement in a short-lived process on the PSF host."""

import json
import math
import os
import signal
import subprocess
import sys
from collections import UserList
from fnmatch import fnmatchcase
from pathlib import Path
from tempfile import TemporaryFile

_LIMIT = 64 * 1024


class Waveform(UserList):
    """Wrap decoded samples without copying or implicitly exporting them as JSON."""

    def __init__(self, samples):
        self.data = samples


def evaluate(directory, code, timeout=30):
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Expected a positive finite timeout in seconds")
    if not code.strip():
        raise ValueError("Supply Python code or --file SCRIPT.py")
    # Neither script prints nor native library output share the result channel.
    with TemporaryFile() as result:
        fd = result.fileno()
        with subprocess.Popen(
            [sys.executable, "-P", "-m", __name__, str(fd)],
            cwd=directory,
            start_new_session=True,
            pass_fds=(fd,),
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as proc:
            try:
                proc.communicate(code.encode(), timeout=timeout)
            except subprocess.TimeoutExpired:
                # The unreaped session leader owns this process group, including psf.
                os.killpg(proc.pid, signal.SIGKILL)
                raise ValueError(f"Python measurement timed out after {timeout:g} s") from None
        result.seek(0)
        payload = result.read(_LIMIT + 1)
    if len(payload) > _LIMIT:
        raise ValueError(f"Result exceeds {_LIMIT} bytes. Return a compact summary.")
    if not payload:
        raise ValueError(
            f"Python measurement exited with status {proc.returncode} without a result"
        )
    if proc.returncode:
        raise ValueError(payload.decode(errors="replace"))
    return json.loads(payload)


def _measure(code):
    from . import psf_io, psf_query

    root = Path.cwd()

    def signals(analysis, match="*"):
        _, fields = psf_io.decode(psf_io.result_file(root, analysis), catalog=True)
        return sorted(k for k in fields if fnmatchcase(k, match))

    def read(analysis, *names):
        if not names:
            raise ValueError("Select signal names with read(analysis, *names)")
        data = psf_query.select(psf_io.result_file(root, analysis), names, root.name)
        axis = next(iter(data))
        keys = (axis, *names) if isinstance(data[axis], list) else names
        return {k: Waveform(data[k]) if isinstance(data[k], list) else data[k] for k in keys}

    scope = dict(
        __name__="__main__",
        files=lambda: sorted(psf_io.files(root)),
        signals=signals,
        read=read,
        op=lambda analysis=None: psf_query.operating_points(root, analysis)[1],
    )
    try:
        expression = compile(code, "<sim.eval>", "eval")
    except SyntaxError:
        exec(compile(code, "<sim.eval>", "exec"), scope)
        if "result" not in scope:
            raise ValueError("Assign result in the script or supply a Python expression")
        return scope["result"]
    return eval(expression, scope)


if __name__ == "__main__":
    with os.fdopen(int(sys.argv[1]), "wb") as channel:
        try:
            value = _measure(sys.stdin.buffer.read().decode())
            encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            payload = bytearray()
            for part in encoder.iterencode(value):
                payload.extend(part.encode())
                if len(payload) > _LIMIT:
                    break
            channel.write(payload[: _LIMIT + 1])
        except Exception as exc:
            channel.write(f"{type(exc).__name__}: {exc}".encode(errors="replace")[:1024])
            sys.exit(1)
