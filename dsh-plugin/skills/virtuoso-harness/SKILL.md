---
name: virtuoso-harness
description: Use Virtuoso Harness (vh) for headless Cadence Virtuoso and Spectre work. Inspect OA connectivity and CDF, edit a Scratch copy, run standalone Spectre or OCEAN jobs, measure PSF results, render waveforms and layout regions, or look up and run Cadence SKILL locally or over SSH.
---

# Virtuoso Harness

`vh` is the **Virtuoso Harness** command-line client. Run it in a terminal. It sends requests to a project daemon on the same machine or over SSH. The daemon runs Cadence tools on the target host and returns results as JSON.

Use `vh --help` to list commands and `vh sim run --help` to see the arguments for a specific operation.

Start with `vh daemon status`. Confirm `data.running`, `data.work_dir` and `meta.workspace`. Use the existing project and profile when supplied. Replace example paths, names, analysis files and `ID` with the exact values from that project.

Use the quick reference below for routine commands. Open only the task-specific files you need, resolving paths relative to this SKILL.md.

| Task | Start here |
| --- | --- |
| Run a netlist or iterate a design from scratch | [Simulation loop and Python batch example](references/simulation.md). Standalone Spectre needs no OA library, Scratch workspace or Virtuoso session. |
| Analyze a completed run | [PSF measurements](references/psf.md). Use quick queries or write Python for complex AC, crossings and device checks. |
| Understand a cell or change instance parameters | [Inspect OA and CDF](references/oa.md), then [edit in Scratch](references/oa.md#edit-in-scratch) if needed. |
| Build/edit layout, run DRC/LVS/PEX, or compare pre/post-layout | [Analog back-end: layout & verification](references/layout-and-verify.md). |
| Examine a waveform, layout or known DRC location | [Snapshots](references/snapshots.md). Open the returned PNG. |
| Set up a target or troubleshoot a connection | [Connections and lifecycle](references/connection.md). Run `vh daemon doctor` for read-only preflight checks. |
| Use functionality outside the dedicated commands | [Cadence SKILL](references/eval.md). Direct evaluation can modify the source library. |

**Response contract.** Commands emit one JSON object on stdout by default. Check `ok` before reading `data`. On failure read `error.code` and `error.message` even when the process exits nonzero. `meta` contains `cmd`, `elapsed_ms`, `workspace` and `recorded`. Use `--human` for interactive inspection only. Argument errors can print usage on stderr.

**Path contract.** The daemon resolves project inputs on the target host. Native `vh connect` establishes a control channel. Stage netlists, includes, models and OCEAN scripts on the target unless the site handles this. `vh sim eval --file` reads a UTF-8 script on the client and sends its source. Snapshot `data.local_path` is on the client.

## Command quick reference

| Group | Purpose | Examples |
| --- | --- | --- |
| `connect` / `daemon` | Select a project, manage its service, read GUI selection, and draw non-destructive highlights. | `vh daemon status` · `vh daemon selection` · `vh daemon highlight LIB CELL layout --inst MNINP --color cyan --cross-probe --zoom` · `vh daemon highlight LIB CELL layout --clear` |
| `ws` | Manage isolated multi-project workspaces, Scratch forks, branches, checkpoints, diffs and selective commits. | `vh ws projects` · `vh ws new ota_65n --tech tsmcN65` · `vh ws use ota_65n` · `vh ws fork LIB --project NAME` · `vh ws branch v2` · `vh ws diff --cell CELL` · `vh ws commit --cell CELL --keep` |
| `inspect` | Read libraries, connectivity, geometry, CDF, spatial ROI regions, schematic↔layout 1:N cross-probe maps, offline PDK catalog, and native Spectre/SPICE netlists. | `vh inspect pdk --query 'nch*'` · `vh inspect cell LIB CELL VIEW --geo` · `vh inspect region LIB CELL layout --bbox 10,5,30,20` · `vh inspect crossprobe LIB CELL --inst XDUT.MNINP` · `vh inspect netlist LIB CELL --out dut.scs` |
| `edit` | Change CDF parameters (numeric SI equivalence + aggregated batch errors) or apply schematic/layout/analog primitives & auto-routing in Scratch. | `vh edit set-param SCRATCH CELL schematic R0 r=2k` · `vh edit patch PATCH_JSON` (supports `auto_route`, `move_inst`, `copy_group`, `replace`, `create_symbol`, `place_matched_pair`, `bus_multifinger`, `add_guard_ring`, `route_bus`) |
| `sim` | Submit jobs, sweeps, Monte Carlo mismatch/yield, ADE Maestro bridge, unified DRC/LVS/PEX verification, and Pre/Post Spec Scorecards. | `vh sim run bench.scs` · `vh sim mc tb.scs --samples 30 --ac-signal vout` · `vh sim verify LIB CELL layout --mode drc\|lvs\|pex` · `vh sim maestro LIB CELL --action inspect` · `vh sim scorecard ID --post-run POST_ID` |
| `snap` | Save a waveform, high-DPI OA schematic, or KLayout layout PNG to `.vh_cache/`. | `vh snap wave ID in,out --window 0,100ns` · `vh snap schematic LIB CELL --hide-params` · `vh snap layout LIB CELL layout --render-side remote` |
| `api` / `eval` | Look up Cadence functions or execute SKILL directly. | `vh api search dbGetOverlaps` · `vh eval 'getVersion(t)' --timeout 10` |

## Safety and measurement checks

- **Scratch.** Inspect any existing workspace with `vh ws diff`. Fork before editing and use the returned `data.workspace` as `SCRATCH`. Check `data.verified`, saved values and callback changes in the diff. Commit only verified, authorized changes. Never retry a conflict automatically with `--force`. Roll back only when the copy may be discarded.
- **Netlisting is separate.** `vh sim run` reads an existing file. After OA edits, regenerate or update the netlist and verify it reflects the saved Scratch values.
- **Async jobs.** Keep `data.run_id`. Poll and measure inside the same script. Only read results when `data.state == "succeeded"`, even if `ok` is true. On failure read `data.diagnostic` and `data.error` before opening `data.log`.
- **OP truncation.** Compare `len(data.rows)` with `data.matched` before drawing conclusions. The default limit is 50. Check every expected instance and required field. A filter can skip devices missing a field, so zero violations alone cannot prove coverage.
- **Python measurements.** `vh sim eval ID 'op()["M1"]["gm"]'` returns the expression value in `data`. For scripts assign `result`. Use `files()`, `signals(analysis)`, `read(analysis, *names)` and `op()` in the job directory. Run trusted code only. It has daemon user privileges. Return compact JSON (64 KiB max). Keep waveforms and logs on the target.
- **AC phasors.** Use `sim eval` to form complex ratios before taking magnitude or finding a unity crossing. Ordinary statistics and plots use magnitudes. `freq(out)` measures transient frequency.
- **Layout.** KLayout is read-only. `--drc` overlays supplied boxes. Use `--render-side remote` when only PNGs may leave the server. The default `auto` can transfer the full compressed GDS for local rendering.
- **Direct SKILL.** `vh eval` bypasses Scratch checks and can write the source library. Prefer read-only expressions. Limit authorized edits to the confirmed Scratch copy. Errors and timeouts do not undo writes. Inspect state before retrying.

## Failure triage

| Error / exit | Next action |
| --- | --- |
| `E_CONN` / 2 | Check the selected profile, target path and daemon. If a reply was lost, check whether the operation already happened. |
| `E_LOCK` / 3 | Check lock ownership and available slots. Preserve live sessions. |
| `E_SANDBOX` / 4 | Verify workspace, forked view and source conflicts. For `eval` check for blocked display calls. |
| `E_SKILL` / 5 | Check the signature, arguments and session state. For missing documentation check `CADENCE_DOC_ROOT` or `CDSHOME` on the target. |
| `E_CDF_VERIFY` / 6 | Compare requested and saved values, callback effects and the diff. |
| `E_SIM` / 7 | Check the job diagnostic. For a successful run with a query error, use `vh sim list ID --analysis dcOp.dc --match 'M1:*'` with the actual file and instance. Reuse the ID. |
| `E_RENDER` / 7 | Check analysis/window, ROI, selected layers and render dependencies. Preserve the requested transfer policy. |
