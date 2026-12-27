"""Register argument names that map directly to daemon request fields."""

import argparse
from pathlib import Path

from ...transport.session import invoke


def _script(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _call(args):
    params = vars(args).copy()
    for key in ("run", "human", "profile", "method"):
        params.pop(key)
    return invoke(args.profile, args.method, params, params.pop("work_dir", None))


def register(commands, options):
    def command(group, name, method, **kwargs):
        parser = group.add_parser(name, parents=[options], **kwargs)
        parser.set_defaults(run=_call, method=method)
        return parser

    def group(name, summary):
        parser = commands.add_parser(name, parents=[options], help=summary)
        return parser.add_subparsers(required=True)

    daemon = group("daemon", "Manage the service, recording and stale locks")
    start = command(daemon, "start", "daemon.start")
    start.add_argument("--work-dir", help="Local project directory to serve")
    start.add_argument("--idle-timeout", type=int, default=argparse.SUPPRESS, metavar="SEC")
    start.add_argument("--record", metavar="DIR", help="Record SKILL calls on the daemon host")
    command(daemon, "status", "daemon.status")
    command(daemon, "stop", "daemon.stop")
    command(daemon, "unlock", "daemon.unlock").add_argument("directory", nargs="?", default=".")

    ws = group("ws", "Fork, compare, roll back or commit a Scratch library")
    fork = command(ws, "fork", "ws.fork")
    fork.add_argument("lib")
    fork.add_argument("--cell")
    command(ws, "diff", "ws.diff")
    command(ws, "rollback", "ws.rollback")
    commit = command(ws, "commit", "ws.commit")
    commit.add_argument("--force", action="store_true", help="Overwrite conflicting source views")

    edit = group("edit", "Change and verify CDF parameters in Scratch")
    change = command(edit, "set-param", "edit.set-param")
    for name in ("lib", "cell", "view", "inst"):
        change.add_argument(name)
    change.add_argument("params", nargs="+", metavar="PARAM=VAL")
    command(edit, "patch", "edit.patch").add_argument(
        "patch",
        metavar="PATCH_JSON",
        help='JSON object or array of {"lib":...,"cell":...,"view":...,"inst":...,"params":{...}}',
    )

    inspect = group("inspect", "Read OA libraries, connectivity, geometry and CDF")
    command(inspect, "libs", "inspect.libs")
    cells = command(inspect, "cells", "inspect.cells")
    cells.add_argument("lib")
    cells.add_argument("--filter", default="*", metavar="GLOB")
    cell = command(inspect, "cell", "inspect.cell")
    for name in ("lib", "cell", "view"):
        cell.add_argument(name)
    cell.add_argument("--geo", action="store_true")
    cdf = command(inspect, "cdf", "inspect.cdf")
    cdf.add_argument("lib")
    cdf.add_argument("cell")
    cdf.add_argument("--inst")
    cdf.add_argument("--all", action="store_true")

    sim = group("sim", "Queue simulations and query PSF results")
    run = command(sim, "run", "sim.run", help="Submit asynchronously and return a run ID")
    run.add_argument("input", metavar="NETLIST_OR_OCEAN")
    run.add_argument("--detach", action="store_true", help="Optional, always asynchronous")
    run.add_argument("--args", nargs=argparse.REMAINDER, default=[], help="Remaining engine flags")
    status = command(sim, "status", "sim.status", help="Read job state and failure diagnostics")
    status.add_argument("run_id")
    listing = command(sim, "list", "sim.list", help="List result files or saved signal metadata")
    listing.add_argument("--match", default="*", metavar="GLOB", help="Filter names, e.g. 'M1:*'")
    listing.add_argument("--limit", type=int, default=20, help="Page size (default 20, max 100)")
    listing.add_argument("--offset", type=int, default=0, help="Start at this matching row")
    op = command(sim, "op", "sim.op", help="Filter and project device operating points")
    op.add_argument("--where", help='Device predicate, e.g. "region==2 && vdsat>0.2"')
    op.add_argument("--fields", help="Comma-separated OP fields to include")
    op.add_argument("--limit", type=int, default=50)
    query = command(sim, "query", "sim.query", help="Read scalars or waveform statistics")
    measure = command(
        sim,
        "eval",
        "sim.eval",
        help="Run trusted Python in a completed job on the daemon host",
        description="Use files(), signals(), read() and op(). Supply an expression or assign "
        "result in a script. Only compact JSON is returned (64 KiB). Runs with daemon user rights.",
    )
    measure.add_argument("run_id")
    source = measure.add_mutually_exclusive_group(required=True)
    source.add_argument("code", nargs="?", default=argparse.SUPPRESS, metavar="CODE")
    source.add_argument(
        "--file",
        dest="code",
        type=_script,
        metavar="SCRIPT.py",
        help="Read a UTF-8 script on the client",
    )
    measure.add_argument("--timeout", type=float, default=30, metavar="SEC", help="Default 30s")
    snap = group("snap", "Save a waveform or layout PNG to .vh_cache/")
    wave = command(snap, "wave", "snap.wave", help="Plot selected PSF signals")
    for parser in (listing, op, query, wave):
        parser.add_argument("run_id")
        parser.add_argument("--analysis", help="Exact PSF result filename")
    query.add_argument("expr", help="Signals or metrics, e.g. out,mean(out),rms(in)")
    wave.add_argument("signals", help="Comma-separated signal names")
    wave.add_argument("--window", metavar="START,STOP", help="Seconds or Hz, e.g. 1ns,10ns")

    layout = command(snap, "layout", "snap.layout", help="View a read-only GDS export")
    for name in ("lib", "cell", "view"):
        layout.add_argument(name)
    layout.add_argument("--roi", required=True, metavar="X1,Y1,X2,Y2", help="Bounds in microns")
    layout.add_argument("--layers", required=True, help="GDS pairs or layer names, e.g. 1/0,M2")
    layout.add_argument("--drc", action="append", metavar="X1,Y1,X2,Y2", help="Repeat for each box")
    layout.add_argument("--layer-map", help="Daemon-side Cadence stream-out layer map")
    layout.add_argument("--lyp", help="Daemon-side KLayout layer properties for names and colors")
    layout.add_argument(
        "--render-side",
        choices=("auto", "remote", "local"),
        default="auto",
        help="Auto prefers the daemon. Local rendering transfers the compressed GDS",
    )

    evaluate = command(commands, "eval", "eval", help="Run SKILL directly, outside edit guards")
    evaluate.add_argument("expr", help="SKILL expression or multiline block. Can modify designs.")
    evaluate.add_argument("--timeout", type=float, default=30, metavar="SEC")
    api = group("api", "Search Cadence signatures and docs on the daemon host")
    command(api, "search", "api.search").add_argument("keyword")
