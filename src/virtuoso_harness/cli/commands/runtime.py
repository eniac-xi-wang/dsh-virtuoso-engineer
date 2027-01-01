"""Register argument names that map directly to daemon request fields."""

import argparse
from pathlib import Path

from ...transport.session import invoke


def _script(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _patch_arg(value):
    if isinstance(value, str) and value.startswith("@") and len(value) > 1:
        local = Path(value[1:]).expanduser()
        if local.is_file():
            return _script(local)
        # Allow daemon-side @path resolution for remote profiles
        return value
    return value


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
    focus.add_argument("--bbox", metavar="X1,Y1,X2,Y2", help="Optional micron bounding box to zoom into")
    command(
        daemon,
        "selection",
        "daemon.selection",
        help="Read currently selected objects, nets, CDF params, and viewport bbox from active Virtuoso GUI",
    )
    hl = command(
        daemon,
        "highlight",
        "daemon.highlight",
        help="Draw non-destructive multi-color highlights in Virtuoso GUI and sync SVG overlays to Live Stage",
    )
    for name in ("lib", "cell", "view"):
        hl.add_argument(name)
    hl.add_argument("--inst", action="append", help="Instance name(s) to highlight (supports 1:N split units)")
    hl.add_argument("--net", action="append", help="Net name(s) to highlight")
    hl.add_argument("--bbox", action="append", metavar="X1,Y1,X2,Y2", help="Micron bounding box(es) to highlight")
    hl.add_argument("--items-json", dest="items", help="JSON array of {kind,target,bbox,color,label} highlight specs")
    hl.add_argument(
        "--color",
        choices=("amber", "yellow", "cyan", "blue", "green", "magenta", "pink", "red", "orange", "purple"),
        default="cyan",
        help="Highlight color packet (default: cyan)",
    )
    hl.add_argument("--label", help="Optional short annotation label for highlighted target(s)")
    hl.add_argument("--append", action="store_true", help="Keep existing highlights instead of clearing first")
    hl.add_argument("--zoom", action="store_true", help="Zoom GUI window to fit highlighted target(s)")
    hl.add_argument(
        "--cross-probe",
        dest="cross_probe",
        action="store_true",
        help="Also highlight mapped counterpart(s) in schematic/layout (supports analog 1:N split units)",
    )
    hl.add_argument("--clear", action="store_true", help="Clear existing highlights for this cellview")
    jobs = command(daemon, "jobs", "daemon.jobs", help="List recent simulation jobs")
    jobs.add_argument("--limit", type=int, default=30)
    jobs.add_argument("--project", help="Filter jobs to a specific named project workspace")
    events = command(daemon, "events", "daemon.events", help="List recent Live Stage events")
    events.add_argument("--since", type=int, default=0)
    events.add_argument("--limit", type=int, default=50)
    command(
        daemon,
        "doctor",
        "daemon.doctor",
        help="Run read-only preflight checks on the daemon host without checking out licenses",
    )

    ws = group(
        "ws",
        "Manage isolated project workspaces, Scratch forks, branches, checkpoints, diffs and commits",
    )
    command(
        ws, "projects", "ws.projects", help="List all named project workspaces in this Cadence environment"
    )
    ws_new = command(
        ws,
        "new",
        "ws.new",
        help="Create a new isolated project workspace (dedicated OA library, Scratch, and projects/<name>/ dir)",
    )
    ws_new.add_argument("name", help="Project workspace name (e.g. ota_65n, bandgap_v1)")
    ws_new.add_argument("--lib", help="Optional Cadence OA library name (defaults to sanitized project name)")
    ws_new.add_argument("--tech", help="Technology / PDK library to bind (e.g. tsmcN65)")
    ws_new.add_argument("--cell", help="Optional specific cell to fork if reusing an existing library")
    ws_new.add_argument("--seed-cell", dest="seed_cell", help="Optional initial seed cell name")
    ws_new.add_argument(
        "--no-fork", dest="no_fork", action="store_true", help="Create library and project folder without forking Scratch yet"
    )
    ws_use = command(
        ws,
        "use",
        "ws.use",
        help="Hot-switch active project workspace without restarting Virtuoso or releasing License",
    )
    ws_use.add_argument("name", help="Target project workspace name")
    ws_del_proj = command(
        ws,
        "delete-project",
        "ws.delete-project",
        help="Unregister a project workspace (keeps formal OA library on disk)",
    )
    ws_del_proj.add_argument("name", help="Project workspace name to unregister")
    ws_del_proj.add_argument(
        "--discard-scratch",
        dest="discard_scratch",
        action="store_true",
        help="Discard any active Scratch draft belonging to this project",
    )
    fork = command(ws, "fork", "ws.fork")
    fork.add_argument("lib")
    fork.add_argument("--cell")
    fork.add_argument("--project", help="Optional named project workspace to fork into (isolates from other projects)")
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
    ws_branch = command(
        ws, "branch", "ws.branch", help="Create a named parallel candidate branch inside Scratch"
    )
    ws_branch.add_argument("name", help="New branch name (e.g. folded-cascode-v2)")
    ws_branch.add_argument(
        "--from",
        dest="from_ref",
        help="Optional existing branch name or checkpoint id/label to branch from",
    )
    ws_branch.add_argument("--note", help="Short engineering note for this branch")
    ws_branch.add_argument(
        "--stay", action="store_true", help="Create the branch without switching to it"
    )
    command(ws, "branches", "ws.branches", help="List named candidate branches in Scratch")
    ws_switch = command(
        ws, "switch", "ws.switch", help="Switch active Scratch working tree to another branch"
    )
    ws_switch.add_argument("name", help="Target branch name")
    ws_compare = command(
        ws, "compare", "ws.compare", help="Compare two Scratch branches without mutating active state"
    )
    ws_compare.add_argument("branch_a", help="First branch name (or 'current')")
    ws_compare.add_argument("branch_b", help="Second branch name (or 'current')")
    ws_compare.add_argument("--cell", action="append", help="Filter comparison to specific cell(s)")
    ws_compare.add_argument("--view", help="Filter comparison to a specific view")
    ws_diff = command(ws, "diff", "ws.diff")
    ws_diff.add_argument(
        "--cell", action="append", help="Filter diff to specific cell(s) (repeatable or comma-separated)"
    )
    ws_diff.add_argument("--view", help="Filter diff to a specific view (e.g. schematic, layout)")
    ws_diff.add_argument(
        "--all", action="store_true", help="Include empty/default CDF parameters on added/removed instances"
    )
    command(ws, "rollback", "ws.rollback")
    commit = command(ws, "commit", "ws.commit")
    commit.add_argument(
        "--cell", action="append", help="Selectively commit specific cell(s) (repeatable or comma-separated)"
    )
    commit.add_argument("--view", help="Selectively commit a specific view (e.g. schematic, layout)")
    commit.add_argument(
        "--keep", action="store_true", help="Keep Scratch alive after committing selected view(s)"
    )
    commit.add_argument("--force", action="store_true", help="Overwrite conflicting source views")

    edit = group("edit", "Change CDF parameters or apply structural schematic/layout ops in Scratch")
    change = command(edit, "set-param", "edit.set-param")
    for name in ("lib", "cell", "view", "inst"):
        change.add_argument(name)
    change.add_argument("params", nargs="+", metavar="PARAM=VAL")
    command(edit, "patch", "edit.patch").add_argument(
        "patch",
        type=_patch_arg,
        metavar="PATCH_JSON|@FILE",
        help='JSON object/array or @file.json of parameter edits or structural schematic/layout {"ops":[...]}',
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
    cell.add_argument(
        "--terminals",
        action="store_true",
        help="For layout views, return transformed PCell/block terminal metal geometry & recommended tap/via pads",
    )
    cell.add_argument("--layers", help="Comma-separated layout layer names/LPPs to filter")
    cell.add_argument("--bbox", metavar="X1,Y1,X2,Y2", help="Spatial filter in microns")
    cdf = command(inspect, "cdf", "inspect.cdf")
    cdf.add_argument("lib")
    cdf.add_argument("cell")
    cdf.add_argument("--inst")
    cdf.add_argument("--all", action="store_true")
    netlist = command(
        inspect,
        "netlist",
        "inspect.netlist",
        help="Export native Spectre netlist from an OA schematic and optionally audit parity",
    )
    netlist.add_argument("lib")
    netlist.add_argument("cell")
    netlist.add_argument("view", nargs="?", default="schematic")
    netlist.add_argument(
        "--flat",
        dest="subckt",
        action="store_false",
        default=True,
        help="Emit top cell as flat top-level instances instead of a subckt wrapper",
    )
    netlist.add_argument(
        "--format",
        choices=("spectre", "spice"),
        default="spectre",
        help="Output netlist syntax: spectre (default) or spice (CDL/.SUBCKT for LVS/PEX)",
    )
    netlist.add_argument("--out", metavar="FILE", help="Write exported netlist on daemon host")
    netlist.add_argument(
        "--check-against",
        dest="check_against",
        metavar="FILE",
        help="Audit OA schematic instance/net/parameter parity against an existing Spectre netlist",
    )
    netlist.add_argument(
        "--strict",
        action="store_true",
        help="With --check-against, require 1:1 file parity without ignoring testbench stimuli/loads or omitted derived OA params",
    )
    pdk = command(
        inspect,
        "pdk",
        "inspect.pdk",
        help="Offline PDK/library/cell/model/corner/rule-deck discovery from cds.lib (no Virtuoso license needed)",
    )
    pdk.add_argument("--lib", help="Filter to a specific library name")
    pdk.add_argument("--query", help="Cell name substring or glob pattern (e.g. 'nch*', 'res', 'mim')")
    pdk.add_argument("--limit", type=int, default=40, help="Max matched cells to return (default 40)")
    region = command(
        inspect,
        "region",
        "inspect.region",
        help="Spatially query OA instances, nets, layers, and CDF params inside a micron bounding box",
    )
    for name in ("lib", "cell", "view"):
        region.add_argument(name)
    region.add_argument("--bbox", required=True, metavar="X1,Y1,X2,Y2", help="Micron ROI box x1,y1,x2,y2")
    xprobe = command(
        inspect,
        "crossprobe",
        "inspect.crossprobe",
        help="Resolve analog-aware 1:N mapping between schematic instances/nets and layout split units/routing",
    )
    xprobe.add_argument("lib")
    xprobe.add_argument("cell")
    xprobe.add_argument("--inst", help="Schematic, layout, or hierarchical OP instance name (e.g. XDUT.MNINP)")
    xprobe.add_argument("--net", help="Net name to cross-probe across schematic and layout")

    sim = group("sim", "Queue simulations or DRC/LVS/PEX verification jobs and query results")
    run = command(sim, "run", "sim.run", help="Submit simulation asynchronously (or synchronously with --wait)")
    run.add_argument("input", metavar="INPUT_FILE")
    run.add_argument(
        "--engine",
        choices=("auto", "spectre", "ocean", "drc", "lvs", "pex"),
        default="auto",
        help="Execution engine (auto infers from extension)",
    )
    run.add_argument("--wait", action="store_true", help="Wait for job completion and return final status")
    run.add_argument("--timeout", type=float, default=180.0, metavar="SEC", help="Wait timeout in seconds (default 180)")
    run.add_argument("--detach", action="store_true", help="Optional, asynchronous by default")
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
    scorecard = command(
        sim,
        "scorecard",
        "sim.scorecard",
        help="Audit MOSFET OP saturation/headroom, AC/Tran metrics, and spec Pass/Fail margins",
    )
    scorecard.add_argument("run_id", help="Primary completed run_id")
    scorecard.add_argument("--ac-run", dest="ac_run", help="Optional AC run_id[:analysis]")
    scorecard.add_argument("--ac-signal", dest="ac_signal", help="AC output node name (e.g. vout)")
    scorecard.add_argument("--tran-run", dest="tran_run", help="Optional transient run_id[:analysis]")
    scorecard.add_argument("--tran-signal", dest="tran_signal", help="Transient output node name")
    scorecard.add_argument(
        "--op-runs",
        dest="op_runs",
        help="Comma-separated [label=]run_id[:analysis] points for multi-endpoint/corner OP audit",
    )
    scorecard.add_argument(
        "--spec",
        help='JSON spec rules or @path.json (e.g. \'{"av0_db":">=80","ugbw_hz":">=120M","pm_deg":">=60","all_sat":true}\')',
    )
    scorecard.add_argument(
        "--vds-margin", dest="vds_margin", type=float, default=0.04, help="Vds-Vdsat warning margin in V"
    )
    scorecard.add_argument("--title", help="Custom Review Card title")
    scorecard.add_argument("--focus-lib", dest="focus_lib", help="Optional OA lib for clickable device focus")
    scorecard.add_argument("--focus-cell", dest="focus_cell", help="Optional OA cell for clickable device focus")
    scorecard.add_argument("--focus-view", dest="focus_view", help="Optional OA view for clickable device focus")
    scorecard.add_argument(
        "--out-card",
        dest="out_card",
        metavar="FILE",
        help="Optional path to save Live Stage Review Card JSON (e.g. .vh_cache/scorecard.card.json)",
    )
    scorecard.add_argument(
        "--post-run",
        dest="post_run",
        help="Completed post-layout (PEX) run_id for side-by-side Pre vs. Post comparison",
    )
    scorecard.add_argument("--post-ac-run", dest="post_ac_run", help="Optional post-layout AC run_id[:analysis]")
    scorecard.add_argument("--post-tran-run", dest="post_tran_run", help="Optional post-layout transient run_id[:analysis]")
    scorecard.add_argument(
        "--pex-netlist",
        dest="pex_netlist",
        metavar="FILE",
        help="PEX parasitic netlist file (counts R/C and, with --testbench/--subckt, auto-runs post-layout Spectre)",
    )
    scorecard.add_argument(
        "--testbench",
        metavar="FILE",
        help="Base Spectre testbench to substitute --subckt with --pex-netlist and run post-layout simulation",
    )
    scorecard.add_argument("--subckt", help="DUT subckt name to substitute with --pex-netlist")
    scorecard.add_argument("--timeout", type=float, default=180.0, metavar="SEC")

    verify = command(
        sim,
        "verify",
        "sim.verify",
        help="Unified DRC/LVS/PEX pipeline: OA export, foundry runsets (Calibre/Assura/PVS), or OA Techfile+KLayout pre-signoff with OA back-annotation",
    )
    verify.add_argument("lib")
    verify.add_argument("cell")
    verify.add_argument("view", nargs="?", default="layout")
    verify.add_argument("--mode", choices=("drc", "lvs", "pex"), default="drc")
    verify.add_argument(
        "--engine",
        choices=("auto", "calibre", "assura", "pvs", "pegasus", "klayout", "precheck"),
        default="auto",
        help="auto uses configured foundry engine when --deck is given, else OA Techfile+KLayout precheck",
    )
    verify.add_argument("--deck", metavar="FILE", help="Foundry DRC/LVS/PEX rule deck path on daemon host")
    verify.add_argument("--schem-view", dest="schem_view", default="schematic", help="OA schematic view for LVS/PEX")
    verify.add_argument(
        "--define",
        action="append",
        metavar="KEY[=VAL]",
        help="Optional #DEFINE switch for Calibre runsets (repeatable)",
    )
    verify.add_argument("--layers", help="Optional comma-separated OA layer names to check in precheck DRC")
    verify.add_argument("--xcell", metavar="FILE", help="Optional Calibre PEX xcell map file")
    verify.add_argument(
        "--generate-only",
        dest="generate_only",
        action="store_true",
        help="Export GDS/netlist and generate foundry runset package without executing binary",
    )
    verify.add_argument(
        "--no-wait", dest="wait", action="store_false", default=True, help="Return run_id immediately for foundry jobs"
    )
    verify.add_argument("--timeout", type=float, default=300.0, metavar="SEC")
    verify.add_argument(
        "--out-card",
        dest="out_card",
        metavar="FILE",
        help="Optional path on daemon host to save Live Stage Verification Review Card JSON",
    )

    mc = command(
        sim,
        "mc",
        "sim.mc",
        help="Run Spectre Monte Carlo mismatch/process/yield analysis with Cpk stats, histogram PNG & Review Card",
    )
    mc.add_argument("input", metavar="BASE_NETLIST")
    mc.add_argument("--samples", type=int, default=30, help="Number of Monte Carlo samples (2..500, default 30)")
    mc.add_argument(
        "--variation",
        choices=("all", "mismatch", "process"),
        default="all",
        help="Statistical variation mode (default all)",
    )
    mc.add_argument("--seed", type=int, default=1, help="Random seed (default 1)")
    mc.add_argument("--section", help="Optional model include section override (e.g. mc, tt_mc)")
    mc.add_argument("--ac-signal", dest="ac_signal", help="AC output node name for gain/BW/PM distribution")
    mc.add_argument("--tran-signal", dest="tran_signal", help="Transient output node name")
    mc.add_argument(
        "--dc-signal",
        dest="dc_signal",
        help="DC scalar node or differential expression (e.g. out or outp-outn for offset Vos)",
    )
    mc.add_argument("--no-op", dest="audit_op", action="store_false", default=True, help="Skip per-sample MOSFET OP audit")
    mc.add_argument("--spec", help='JSON spec limits or @path.json for Yield %% and Cpk calculation')
    mc.add_argument("--vds-margin", dest="vds_margin", type=float, default=0.04)
    mc.add_argument("--no-wait", dest="wait", action="store_false", default=True)
    mc.add_argument("--timeout", type=float, default=300.0, metavar="SEC")
    mc.add_argument("--title", help="Custom title for histogram PNG and Review Card")
    mc.add_argument("--out-card", dest="out_card", metavar="FILE")
    mc.add_argument("--out-plot", dest="out_plot", metavar="FILE", help="Optional PNG path for Monte Carlo histogram")

    maestro = command(
        sim,
        "maestro",
        "sim.maestro",
        help="Inspect, configure (Scratch-guarded), run, or read results from an ADE Maestro / Assembler view",
    )
    maestro.add_argument("lib")
    maestro.add_argument("cell")
    maestro.add_argument("view", nargs="?", default="maestro")
    maestro.add_argument(
        "--action",
        choices=("inspect", "set-var", "set-corner", "run", "results"),
        default="inspect",
    )
    maestro.add_argument("--var", action="append", metavar="NAME=VAL", help="Design variable update (repeatable)")
    maestro.add_argument(
        "--corner", action="append", metavar="NAME=on|off", help="Corner enable/disable update (repeatable)"
    )
    maestro.add_argument("--history", help="Specific Maestro history name (e.g. Interactive.1)")
    maestro.add_argument("--timeout", type=float, default=600.0, metavar="SEC")
    maestro.add_argument("--out-card", dest="out_card", metavar="FILE")

    sweep = command(
        sim,
        "sweep",
        "sim.sweep",
        help="Run a bounded multi-parameter / corner / temperature Spectre sweep with automatic Scorecard",
    )
    sweep.add_argument("input", metavar="BASE_NETLIST")
    sweep.add_argument(
        "--param",
        action="append",
        metavar="NAME=v1,v2,...",
        help="Parameter sweep axis (repeatable, e.g. --param vcm=0.45,0.6,0.75)",
    )
    sweep.add_argument("--corners", help="Comma-separated PDK model corners (e.g. tt,ff,ss,sf,fs; preserves multi-Vt suffixes automatically)")
    sweep.add_argument(
        "--corner-map",
        dest="corner_map",
        help='Optional JSON map of base corner -> section suffix overrides (e.g. \'{"sf":{"_res":"tt_res"}}\')',
    )
    sweep.add_argument("--temps", help="Comma-separated temperatures in C (e.g. -40,27,125)")
    sweep.add_argument("--ac-signal", dest="ac_signal", help="Optional AC output signal to score across sweep")
    sweep.add_argument("--tran-signal", dest="tran_signal", help="Optional transient signal to score")
    sweep.add_argument("--spec", help="Optional JSON spec rules or @path.json")
    sweep.add_argument("--vds-margin", dest="vds_margin", type=float, default=0.04)
    sweep.add_argument("--max-runs", dest="max_runs", type=int, default=16, help="Safety cap (<=48)")
    sweep.add_argument(
        "--no-wait", dest="wait", action="store_false", default=True, help="Return run_ids immediately"
    )
    sweep.add_argument("--timeout", type=float, default=180.0, metavar="SEC")

    snap = group("snap", "Save a waveform, schematic, or layout PNG to .vh_cache/")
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
        "--hide-labels",
        dest="hide_labels",
        action="store_true",
        help="Hide GDS text/pin labels for an uncluttered view",
    )
    layout.add_argument(
        "--label-size",
        dest="label_size",
        type=float,
        default=10.5,
        help="Label font size in points (default 10.5)",
    )
    layout.add_argument(
        "--render-side",
        choices=("auto", "remote", "local"),
        default="auto",
        help="Auto prefers the daemon. Local rendering transfers the compressed GDS",
    )

    sch_snap = command(
        snap,
        "schematic",
        "snap.schematic",
        help="Render a high-DPI PNG directly from OA schematic geometry (no X11/schPlot needed)",
    )
    sch_snap.add_argument("lib")
    sch_snap.add_argument("cell")
    sch_snap.add_argument("view", nargs="?", default="schematic")
    sch_snap.add_argument("--theme", choices=("light", "dark"), default="light")
    sch_snap.add_argument(
        "--hide-params",
        dest="show_params",
        action="store_false",
        default=True,
        help="Hide instance CDF parameter annotations to reduce clutter on large schematics",
    )
    sch_snap.add_argument(
        "--hide-labels",
        dest="show_labels",
        action="store_false",
        default=True,
        help="Hide wire/pin text labels",
    )

    evaluate = command(commands, "eval", "eval", help="Run SKILL directly, outside edit guards")
    evaluate.add_argument("expr", help="SKILL expression or multiline block. Can modify designs.")
    evaluate.add_argument("--timeout", type=float, default=30, metavar="SEC")
    api = group("api", "Search Cadence signatures and docs on the daemon host")
    command(api, "search", "api.search").add_argument("keyword")
