"""Detached workers own their liveness locks independently of the socket server."""

import fcntl
import json
import os
import re
import secrets
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep, time

from ..oob import psf_eval, sim_runner
from ..output import json_line
from .protocol import HarnessError


def _save(directory, status, state, **fields):
    status.update(state=state, **fields)
    temp = directory / "status.tmp"
    temp.write_text(json_line(status), encoding="utf-8")
    temp.replace(directory / "status.json")


@contextmanager
def _slot(runtime, slots):
    while True:
        for i in range(slots):
            with (runtime / f"vh-sim-{i}.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                yield lock.fileno()
                return
        sleep(0.2)


def _worker(directory, runtime, slots, command):
    status = json.loads((directory / "status.json").read_text())
    try:
        with _slot(runtime, slots) as slot:
            _save(directory, status, "running", started_at=time())
            rc, error, diagnostic = sim_runner.execute(directory, command, slot, status["engine"])
    except (OSError, ValueError) as exc:
        rc, error, diagnostic = None, f"Engine failed to start: {exc}", None
    if error:
        status["diagnostic"] = diagnostic
    if status.get("engine") in {"drc", "lvs", "pex"}:
        from ..oob import verify_runner

        summary = verify_runner.summarize(status["engine"], directory, directory / "run.log")
        if summary is not None:
            status["summary"] = summary
    _save(
        directory,
        status,
        "failed" if error else "succeeded",
        finished_at=time(),
        returncode=rc,
        error=error,
    )


class JobQueue:
    methods = {
        "sim.run",
        "sim.status",
        "sim.list",
        "sim.op",
        "sim.query",
        "sim.eval",
        "sim.scorecard",
        "sim.sweep",
        "sim.mc",
        "snap.wave",
    }

    def __init__(self, work_dir, state, runtime):
        self.work_dir, self.state, self.root, self.runtime = work_dir, state, state / "runs", runtime

    def _resolve_input(self, input_path, project_dir: Path | None = None) -> Path:
        raw = Path(input_path).expanduser()
        if raw.is_absolute():
            return raw.resolve()
        if project_dir is not None:
            cand = (project_dir / raw).resolve()
            if cand.is_file():
                return cand
        return (self.work_dir / raw).resolve()

    def submit(self, input, detach=True, args=(), engine="auto", project=None, project_dir=None):
        source = self._resolve_input(input, project_dir=project_dir)
        if not source.is_file():
            raise HarnessError("E_SIM", f"Simulation input not found: {source}")
        slots = int(os.getenv("VH_SIM_SLOTS", "1"))
        if slots < 1:
            raise HarnessError("E_SIM", "VH_SIM_SLOTS must be positive")
        run_id = secrets.token_hex(6)
        directory = self.root / run_id
        resolved_engine, argv = sim_runner.command(source, directory, args, engine=engine)
        (directory / "raw").mkdir(parents=True)
        status = dict(
            run_id=run_id,
            engine=resolved_engine,
            input_name=source.name,
            project=project,
            submitted_at=time(),
            log=str(directory / "run.log"),
        )
        with (directory / "worker.lock").open("a") as lock:
            # Transfer the locked open file description with no unlocked startup gap.
            fcntl.flock(lock, fcntl.LOCK_EX)
            _save(directory, status, "queued")
            with (directory / "run.log").open("ab") as log:
                worker = subprocess.Popen(
                    [sys.executable, "-m", __name__, directory, self.runtime, str(slots), *argv],
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    pass_fds=(lock.fileno(),),
                    env=dict(os.environ, VH_INPUT_DIR=str(source.parent)),
                )
            threading.Thread(target=worker.wait, daemon=True).start()
        return {"run_id": run_id}

    def status(self, run_id):
        if not re.fullmatch(r"[0-9a-f]{12}", run_id):
            raise HarnessError("E_SIM", "Invalid run ID")
        directory = self.root / run_id
        if not directory.is_dir():
            raise HarnessError("E_SIM", f"No such run: {run_id}")
        with (directory / "worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return json.loads((directory / "status.json").read_text())
            status = json.loads((directory / "status.json").read_text())
            if status["state"] in ("queued", "running"):
                _save(directory, status, "unknown", error="Worker exited without a final status")
            if status["state"] == "failed" and "diagnostic" not in status:
                # Jobs from before the diagnostic field keep their original status file.
                log = directory / "run.log"
                if log.is_file():
                    status["diagnostic"] = sim_runner.diagnostics(log)[1]
            return status

    def list_jobs(self, limit: int = 30, *, project: str | None = None) -> list[dict]:
        if not self.root.is_dir():
            return []
        capped = max(1, min(int(limit), 100))
        rows = []
        for entry in self.root.iterdir():
            if not entry.is_dir() or not re.fullmatch(r"[0-9a-f]{12}", entry.name):
                continue
            if not (entry / "status.json").is_file():
                continue
            try:
                st = self.status(entry.name)
                if project and st.get("project") and st.get("project") != project:
                    continue
                rows.append(st)
            except (HarnessError, OSError, ValueError):
                continue
        rows.sort(key=lambda item: item.get("submitted_at") or 0, reverse=True)
        return rows[:capped]

    def dispatch(self, method, params):
        try:
            if method == "sim.run":
                submitted = self.submit(
                    params["input"],
                    detach=params.get("detach", True),
                    args=params.get("args", ()),
                    engine=params.get("engine", "auto"),
                    project=params.get("_project"),
                    project_dir=params.get("_project_dir"),
                )
                if not params.get("wait"):
                    return submitted
                run_id = submitted["run_id"]
                timeout = max(5.0, float(params.get("timeout", 180.0)))
                deadline = monotonic() + timeout
                st = self.status(run_id)
                while st["state"] in ("queued", "running") and monotonic() < deadline:
                    sleep(0.25)
                    st = self.status(run_id)
                if st["state"] in ("queued", "running"):
                    raise HarnessError(
                        "E_SIM",
                        f"Simulation {run_id} timed out after {timeout:g}s (still {st['state']})",
                    )
                if st["state"] != "succeeded":
                    reason = st.get("diagnostic") or st.get("error") or ""
                    raise HarnessError("E_SIM", f"Simulation {run_id} {st['state']}: {reason}".strip())
                return {**st, "waited": True}
            if method == "sim.sweep":
                from ..oob import scorecard

                base_dir = params.get("_project_dir") or self.work_dir
                in_path = self._resolve_input(params["input"], project_dir=params.get("_project_dir"))
                return scorecard.run_sweep(
                    self,
                    base_dir,
                    self.state,
                    input_file=str(in_path),
                    param_specs=params.get("param"),
                    corners=params.get("corners"),
                    corner_map=params.get("corner_map"),
                    temps=params.get("temps"),
                    ac_signal=params.get("ac_signal"),
                    tran_signal=params.get("tran_signal"),
                    spec=params.get("spec"),
                    vds_margin=float(params.get("vds_margin", 0.04)),
                    max_runs=int(params.get("max_runs", 16)),
                    wait=bool(params.get("wait", True)),
                    timeout=float(params.get("timeout", 180.0)),
                )
            if method == "sim.mc":
                from ..oob import montecarlo

                base_dir = params.get("_project_dir") or self.work_dir
                in_path = self._resolve_input(params["input"], project_dir=params.get("_project_dir"))
                out_card_raw = params.get("out_card")
                out_card = (
                    (self.work_dir / Path(out_card_raw).expanduser()).resolve()
                    if out_card_raw
                    else None
                )
                out_plot_raw = params.get("out_plot")
                out_plot = (
                    (self.work_dir / Path(out_plot_raw).expanduser()).resolve()
                    if out_plot_raw
                    else None
                )
                return montecarlo.run_monte_carlo(
                    self,
                    base_dir,
                    self.state,
                    input_file=str(in_path),
                    samples=int(params.get("samples", 30)),
                    variation=str(params.get("variation") or "all"),
                    seed=int(params.get("seed", 1)),
                    section=params.get("section"),
                    ac_signal=params.get("ac_signal"),
                    tran_signal=params.get("tran_signal"),
                    dc_signal=params.get("dc_signal"),
                    audit_op=bool(params.get("audit_op", True)),
                    spec=params.get("spec"),
                    vds_margin=float(params.get("vds_margin", 0.04)),
                    wait=bool(params.get("wait", True)),
                    timeout=float(params.get("timeout", 300.0)),
                    title=params.get("title"),
                    out_card=out_card,
                    out_plot=out_plot,
                )
            if method == "sim.scorecard":
                from ..oob import scorecard

                out_card_raw = params.get("out_card")
                out_card = (
                    (self.work_dir / Path(out_card_raw).expanduser()).resolve()
                    if out_card_raw
                    else None
                )
                proj_dir = params.get("_project_dir")
                pex_raw = params.get("pex_netlist")
                pex_path = self._resolve_input(pex_raw, project_dir=proj_dir) if pex_raw else None
                tb_raw = params.get("testbench")
                tb_path = self._resolve_input(tb_raw, project_dir=proj_dir) if tb_raw else None
                return scorecard.build_scorecard(
                    self,
                    run_id=params["run_id"],
                    ac_run=params.get("ac_run"),
                    ac_signal=params.get("ac_signal"),
                    tran_run=params.get("tran_run"),
                    tran_signal=params.get("tran_signal"),
                    op_runs=params.get("op_runs"),
                    spec=params.get("spec"),
                    vds_margin=float(params.get("vds_margin", 0.04)),
                    title=params.get("title"),
                    focus_lib=params.get("focus_lib"),
                    focus_cell=params.get("focus_cell"),
                    focus_view=params.get("focus_view"),
                    out_card=out_card,
                    post_run=params.get("post_run"),
                    post_ac_run=params.get("post_ac_run"),
                    post_tran_run=params.get("post_tran_run"),
                    pex_netlist=pex_path,
                    testbench=tb_path,
                    subckt=params.get("subckt"),
                    state_dir=self.state,
                    timeout=float(params.get("timeout", 180.0)),
                )
            status = self.status(params["run_id"])
            if method == "sim.status":
                return status
            if status["state"] != "succeeded":
                reason = status.get("diagnostic") or status.get("error")
                raise HarnessError("E_SIM", reason or f"Run is {status['state']}")
            directory = self.root / status["run_id"]
            if method == "sim.eval":
                return psf_eval.evaluate(directory, params["code"], params.get("timeout", 30))
            from ..oob import psf_query

            if method == "snap.wave" and params.get("compare"):
                cmp_spec = str(params["compare"])
                cmp_run, _, cmp_analysis = cmp_spec.partition(":")
                cmp_status = self.status(cmp_run)
                if cmp_status["state"] != "succeeded":
                    raise HarnessError("E_SIM", f"Compare run {cmp_run} is {cmp_status['state']}")
                params = {
                    **params,
                    "_compare_dir": self.root / cmp_run,
                    "_compare_run_id": cmp_run,
                    "_compare_analysis": cmp_analysis or None,
                }
            return psf_query.request(directory, method, params)
        except (ValueError, OSError, KeyError, TypeError, ArithmeticError) as exc:
            raise HarnessError("E_RENDER" if method == "snap.wave" else "E_SIM", str(exc)) from exc


if __name__ == "__main__":
    _worker(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4:])
