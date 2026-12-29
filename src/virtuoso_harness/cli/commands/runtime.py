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
    if "auto_follow" in params:
        params["auto_follow"] = params["auto_follow"] == "on"
    return invoke(args.profile, args.method, params, params.pop("work_dir", None))


def register(commands, options):
    def command(group, name, method, **kwargs):
        parser = group.add_parser(name, parents=[options], **kwargs)
        parser.set_defaults(run=_call, method=method)
        return parser

    def group(name, summary):
        parser = commands.add_parser(name, parents=[options], help=summary)
        return parser.add_subparsers(required=True)

    daemon = group("daemon", "Manage the service, display, mode, jobs and stale locks")
    start = command(daemon, "start", "daemon.start")
    start.add_argument("--work-dir", help="Local project directory to serve")
    start.add_argument("--idle-timeout", type=int, default=argparse.SUPPRESS, metavar="SEC")
    start.add_argument("--record", metavar="DIR", help="Record SKILL calls on the daemon host")
    start.add_argument(
        "--display",
        choices=("headless", "gui"),
        default=argparse.SUPPRESS,
        help="Virtuoso display mode (default: headless)",
    )
    start.add_argument(
        "--geometry",
        default=argparse.SUPPRESS,
        metavar="WxH",
        help="GUI display size when --display gui (default: 1440x900)",
    )
    start.add_argument(
        "--restart-display",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Gracefully restart Virtuoso when switching between headless and gui modes",
    )
    command(daemon, "status", "daemon.status")
    command(daemon, "stop", "daemon.stop")
    command(daemon, "unlock", "daemon.unlock").add_argument("directory", nargs="?", default=".")
    command(daemon, "profiles", "daemon.profiles", help="List saved local connection profiles")
    mode = command(daemon, "mode", "daemon.mode", help="Inspect or switch agent/human control mode")
    mode.add_argument("mode", nargs="?", choices=("agent", "human"))
    mode.add_argument("--controller", help="Controller identifier (e.g. DSH session ID)")
    mode.add_argument("--auto-follow", choices=("on", "off"), default=argparse.SUPPRESS)
    mode.add_argument("--save-unsaved", action="store_true")
    mode.add_argument("--discard-unsaved", action="store_true")
    mode.add_argument("--force", action="store_true")
    display = command(
        daemon, "display", "daemon.display", help="Inspect, keep alive, or forward GUI VNC display"
    )
    display.add_argument("action", nargs="?", choices=("status", "ping", "tunnel"), default="status")
    display.add_argument("--ensure", action="store_true", help="Lazily start GUI Virtuoso if idle")
    display.add_argument("--ttl", type=int, default=90, metavar="SEC")
    display.add_argument(
        "--gui-action",
        choices=("fit", "check_save", "undo", "lib_manager"),
        default=argparse.SUPPRESS,
        help="Run a safe Cadence GUI convenience action",
    )
    focus = command(daemon, "focus", "daemon.focus", help="Open and highlight a view in GUI preview")
    for name in ("lib", "cell", "view"):
        focus.add_argument(name)
    focus.add_argument("--inst", help="Instance name to highlight")
    jobs = command(daemon, "jobs", "daemon.jobs", help="List recent simulation jobs")
    jobs.add_argument("--limit", type=int, default=30)
    events = command(daemon, "events", "daemon.events", help="List recent Live Stage events")
    events.add_argument("--since", type=int, default=0)
    events.add_argument("--limit", type=int, default=50)
    command(
        daemon,
        "doctor",
        "daemon.doctor",
        help="Run read-only preflight checks on the daemon host without checking out licenses",
    )

    ws = group("ws", "Fork, checkpoint, restore, compare, roll back or commit a Scratch library")
    fork = command(ws, "fork", "ws.fork")
    fork.add_argument("lib")
    fork.add_argument("--cell")
    fork.add_argument(
        "--create-lib",
        action="store_true",
        help="Initialize a new project library (and cds.lib if missing) before forking Scratch",
    )
    fork.add_argument("--tech", help="Optional technology library to bind with --create-lib")
    fork.add_argument("--seed-cell", help="Optional initial empty cell name when using --create-lib")
    ws_snap = command(
        ws, "snapshot", "ws.snapshot", help="Save a named checkpoint of the active Scratch library"
    )
    ws_snap.add_argument("label", nargs="?", help="Optional checkpoint label (e.g. miller-comp)")
    ws_snap.add_argument("--note", help="Short engineering note (e.g. UGBW=120MHz, PM=62deg)")
    command(
        ws, "snapshots", "ws.snapshots", help="List saved Scratch checkpoints in chronological order"
    )
    ws_restore = command(
        ws,
        "restore",
        "ws.restore",
        help="Restore Scratch to a previous checkpoint without deleting other checkpoints",
    )
    ws_restore.add_argument("target", help="Checkpoint id (e.g. s001) or label (e.g. base)")
    ws_diff = command(ws, "diff", "ws.diff")
    ws_diff.add_argument(
        "--all", action="store_true", help="Include empty/default CDF parameters on added/removed instances"
    )
    command(ws, "rollback", "ws.rollback")
    commit = command(ws, "commit", "ws.commit")
    commit.add_argument("--force", action="store_true", help="Overwrite conflicting source views")

    edit = group("edit", "Change CDF parameters or apply structural schematic/layout ops in Scratch")
    change = command(edit, "set-param", "edit.set-param")
    for name in ("lib", "cell", "view", "inst"):
        change.add_argument(name)
    change.add_argument("params", nargs="+", metavar="PARAM=VAL")
    command(edit, "patch", "edit.patch").add_argument(
        "patch",
        metavar="PATCH_JSON",
        help='JSON object or array of parameter edits or structural schematic/layout {"ops":[...]}',
    )

    inspect = group("inspect", "Read OA libraries, connectivity, geometry, layout layers and CDF")
    command(inspect, "libs", "inspect.libs")
    cells = command(inspect, "cells", "inspect.cells")
    cells.add_argument("lib")
    cells.add_argument("--filter", default="*", metavar="GLOB")
    cell = command(inspect, "cell", "inspect.cell")
    for name in ("lib", "cell", "view"):
        cell.add_argument(name)
    cell.add_argument("--geo", action="store_true")
    cell.add_argument("--layers", help="Comma-separated layout layer names/LPPs to filter")
    cell.add_argument("--bbox", metavar="X1,Y1,X2,Y2", help="Spatial filter in microns")
    cdf = command(inspect, "cdf", "inspect.cdf")
    cdf.add_argument("lib")
    cdf.add_argument("cell")
    cdf.add_argument("--inst")
    cdf.add_argument("--all", action="store_true")

    sim = group("sim", "Queue simulations or DRC/LVS/PEX verification jobs and query results")
    run = command(sim, "run", "sim.run", help="Submit asynchronously and return a run ID")
    run.add_argument("input", metavar="INPUT_FILE")
    run.add_argument(
        "--engine",
        choices=("auto", "spectre", "ocean", "drc", "lvs", "pex"),
        default="auto",
        help="Execution engine (auto infers from extension)",
    )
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
    wave.add_argument(
        "--mode",
        choices=("auto", "bode", "mag", "phase", "linear"),
        default="auto",
        help="Plot mode: auto uses Bode (dB + Phase) for AC complex sweeps and linear for transient",
    )
    wave.add_argument(
        "--x-scale",
        dest="x_scale",
        choices=("auto", "log", "linear"),
        default="auto",
        help="X-axis scale (auto uses log for multi-decade frequency sweeps)",
    )
    wave.add_argument(
        "--overlay",
        action="store_true",
        help="Plot multiple linear/transient signals on shared axes",
    )
    wave.add_argument(
        "--no-markers",
        dest="markers",
        action="store_false",
        default=True,
        help="Disable automatic -3 dB / UGBW / PM callout markers",
    )
    wave.add_argument(
        "--compare",
        metavar="RUN_ID[:ANALYSIS]",
        help="Overlay the same signal(s) from a second run (e.g. pre-layout vs post-layout) with delta metrics",
    )
    wave.add_argument(
        "--format",
        choices=("png", "json"),
        default="png",
        help="Output PNG snapshot (default) or compact downsampled JSON for interactive viewers",
    )
    wave.add_argument(
        "--theme",
        choices=("light", "dark"),
        default="light",
        help="Plot theme: light (publication/datasheet white, default) or dark (neutral charcoal)",
    )

    layout = command(snap, "layout", "snap.layout", help="View a read-only GDS export")
    for name in ("lib", "cell", "view"):
        layout.add_argument(name)
    layout.add_argument(
        "--roi",
        metavar="X1,Y1,X2,Y2",
        help="Bounds in microns (omit for auto-ROI covering the cell or DRC boxes)",
    )
    layout.add_argument(
        "--layers",
        default="auto",
        help="GDS pairs, layer names, or 'auto' (default: auto-discover active layers)",
    )
    layout.add_argument("--drc", action="append", metavar="X1,Y1,X2,Y2", help="Repeat for each box")
    layout.add_argument(
        "--drc-report",
        dest="drc_report",
        help="Daemon-side DRC report file (.lyrdb, Calibre RVE ASCII, or JSON) to overlay",
    )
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
