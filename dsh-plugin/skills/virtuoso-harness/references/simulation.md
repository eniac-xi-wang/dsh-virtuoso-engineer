# Simulation loop

When iterating, put submission, waiting, measurement and compact reporting in **one script invocation**. Reuse it from the first candidate onward. Keep run IDs and measurements beside the candidate definitions. Send only a short row per candidate and the first actionable failure to the conversation.

```sh
vh sim run bench.scs
vh sim status ID
vh sim query ID 'min(out),max(out)' --analysis tran.tran
```

- Submission is always asynchronous. Save `data.run_id` immediately. The optional `--detach` flag is accepted for compatibility. A successful status request can describe a failed job. Only `data.state == "succeeded"` permits result queries.
- `queued` and `running` mean wait. On `failed`, read `data.diagnostic` for the first specific engine error, including wrapped source locations when available (up to 512 characters). Use `data.error`, `data.returncode` and the server-side `data.log` for context. A failed launch may have no engine diagnostic. On `unknown`, check the worker log before resubmitting. A worker can outlive the daemon. Resume polling the same ID after an interruption.
- Files ending in `.ocn`, `.ocean` or `.il` use `ocean -nograph -restore`. Other inputs use Spectre with binary PSF. Spectre exit 0 means success. OCEAN logs are checked for errors even on exit 0. Put extra engine arguments last, after `--args`. The harness owns `-format`, `-raw`, `+log`, `-restore` and `-replay`.
- Each job runs in a separate directory. Scripts can use `VH_INPUT_DIR`, `VH_JOB_DIR` and `VH_RAW_DIR`. Write queryable results under the job directory. Keep submitted inputs and their includes unchanged until the job finishes. Use distinct files for overlapping cases.

## Reusable Python example

Save the following as `vh_flow.py` in the task workspace if useful. It uses the installed CLI and Python's standard library. Set `CLI` to the supplied executable or add `"--profile", "lab"` when using a named profile.

```python
import json
import subprocess
import time

CLI = ["vh"]


def vh(*args):
    p = subprocess.run([*CLI, *args], capture_output=True, text=True)
    try:
        reply = json.loads(p.stdout)
    except json.JSONDecodeError:
        raise RuntimeError((p.stderr or p.stdout or "No vh reply")[:500]) from None
    if not reply["ok"]:
        error = reply["error"]
        raise RuntimeError(f"{error['code']}: {error['message'][:500]}")
    return reply["data"]


def wait(run_id, timeout=300):
    deadline = time.monotonic() + timeout
    delay = 0.25
    while True:
        status = vh("sim", "status", run_id)
        state = status["state"]
        if state == "succeeded":
            return run_id
        if state not in ("queued", "running"):
            reason = status.get("diagnostic") or status.get("error")
            raise RuntimeError(f"{run_id} {state}: {reason} "
                               f"log={status.get('log')}")
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Resume with vh sim status {run_id}")
        time.sleep(delay)
        delay = min(2.0, delay * 1.5)


def run(deck, timeout=300):
    rid = vh("sim", "run", deck)["run_id"]
    print(f"{deck} {rid}", flush=True)
    return wait(rid, timeout)


def query(rid, analysis, expr):
    return vh("sim", "query", rid, expr, "--analysis", analysis)["values"]


def measure(rid, script, timeout=30):
    return vh("sim", "eval", rid, "--file", script, "--timeout", str(timeout))


def checked_op(op, expected, fields):
    if op["matched"] != len(op["rows"]):
        raise ValueError("Truncated OP result. Increase the limit or select fewer devices.")
    rows = {row["inst"]: row for row in op["rows"]}
    selected = {}
    for name in expected:
        missing = set(fields) - rows.get(name, {}).keys()
        if name not in rows or missing:
            raise ValueError(f"Check saved OP for {name}, missing {sorted(missing)}")
        selected[name] = rows[name]
    return selected
```

For example, measure multiple completed analyses from one deck per candidate. Adjust the file and signal names to the analyses actually saved. Run the loop once per batch. For separate testbenches, call `run` once per deck inside the same loop and keep their IDs together.

```python
from vh_flow import checked_op, query, run, vh

fields = ["region", "vds", "vdsat"]
for deck in ("case_a.scs", "case_b.scs"):
    rid = run(deck)
    v = query(rid, "tran.tran", "min(out),max(out),pp(out)")
    op = vh("sim", "op", rid, "--analysis", "dcOp.dc",
            "--fields", ",".join(fields), "--limit", "50")
    devices = checked_op(op, ["M1", "M2"], fields)
    print(deck, v, {name: row["region"] for name, row in devices.items()})
```

For complex data, import `measure` from `vh_flow` and call `measure(rid, "ac.py")` inside the loop. See the [AC and OP scripts](psf.md#python-in-the-job-directory). The client reads the script. Python runs in the completed job directory with the daemon user's privileges. Only run trusted code. Assign a compact summary to `result` and keep waveforms on the target. The measurement timeout is separate from `wait` and a timeout cannot undo writes.

A failed job stops the example before measurement. When an input edit fails, stop before submission. For a bad measurement request, use `vh sim list ID` or `vh sim list ID --analysis FILE --match 'M1:*'`, fix the selection and query the existing ID. Rerun only if the simulation itself or the saved data must change.
