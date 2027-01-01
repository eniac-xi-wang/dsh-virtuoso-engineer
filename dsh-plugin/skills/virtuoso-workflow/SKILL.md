---
name: virtuoso-workflow
description: Collaboration contract for chip design work with the Virtuoso Harness (vh) runtime. Use when a user asks for circuit inspection, schematic or layout edits, simulation, measurement, or result review with vh.
whenToUse: Before starting or resuming chip design work through the Virtuoso Harness runtime.
---

# Virtuoso Harness workflow

Pair this with `virtuoso-harness`; that skill owns the commands and runtime contracts. This skill defines how to move the work forward.

## Before acting

- Restate the objective, the design context (library, cell, view), the acceptance criteria, and the constraints you could find. Ask only for what you cannot discover.
- Run `vh daemon status` first to confirm the active profile, work directory, connection, and current workspace. The shell working directory is not necessarily the EDA project.
- Read only the references the task needs. If `vh` or the connection is missing, use `virtuoso-setup`.
- For a long-running design objective, use Harness goals, todos, and planning tools when available. For a short task, keep a minimal plan in the conversation.

## While working

- Treat the runtime as the source of truth. Re-check state with vh instead of trusting old logs, previous summaries, or assumptions.
- All OA edits (schematic and layout) go through an isolated project's Scratch: run `vh ws projects` first; when starting a new distinct circuit/project in a shared Cadence environment, isolate it with `vh ws new <project> --tech <pdk>` (creating its own OA library, isolated Scratch, and `projects/<project>/` directory for netlists/scripts/reports) or switch cleanly via `vh ws use <project>` so unrelated designs never mix in one Scratch library. Edit via `vh edit set-param` or declarative `vh edit patch` ops with verification, report, then ask before committing. Do not bypass a guarded path with direct source edits or `eval` when a safer path exists.
- For multi-round topology exploration (e.g., comparing Miller vs. folded-cascode vs. telescopic): use named Scratch branches (`vh ws branch <name> --note "..."`, `vh ws switch <name>`, `vh ws compare <a> <b>`) or checkpoints (`vh ws snapshot <label>`, `vh ws restore <label>`). Use `vh ws diff --cell CELL` and selective `vh ws commit --cell CELL --keep` when multiple cells share Scratch.
- Start unfamiliar environments with `vh inspect pdk` (instant offline discovery of PDK libraries, transistor/resistor/capacitor cells, Spectre model files & corners, and DRC/LVS/PEX rule decks without booting Virtuoso).
- Keep OA schematic as the single source of truth: for multi-block analog designs (e.g. Main Amp + Boosters + Bias), build hierarchical subcircuit schematics + auto-generated symbols (`create_symbol: true`), route signal nets cleanly with `{"op": "auto_route"}` in `vh edit patch` (so schematics have real obstacle-avoiding orthogonal wires instead of stub-only labels), then export/verify Spectre or SPICE/CDL netlists directly from OA using `vh inspect netlist LIB CELL --out dut.scs --check-against tb.scs`.
- For analog verification closure: use `vh sim sweep` across VCM/swing endpoints, corners (`--corners tt,ff,ss`), and temperatures, run `vh sim mc` for Spectre Monte Carlo mismatch/process/yield analysis (mean/σ/±3σ/Cpk/Yield % + histogram PNG + Review Card), use `vh sim maestro` when working with existing ADE Maestro views, and run `vh sim scorecard` (auto-audits every MOSFET `region == 2` and `Vds - Vdsat` headroom across all endpoints, extracts AC/Tran metrics, evaluates spec margins, and pushes an interactive Review Card to Live Stage).
- For analog back-end closure (layout → DRC/LVS → PEX → post-layout simulation): use local edit ops (`move_inst`, `copy_group`, `replace: true`) and analog layout primitives (`place_matched_pair`, `bus_multifinger`, `add_guard_ring`, `add_well_tap`, `route_bus`) in Scratch (or yield to human **Take Over** for fine manual routing), run unified verification via `vh sim verify SCRATCH CELL layout --mode drc|lvs|pex` (automatically runs foundry Calibre/Assura/PVS when configured or OA Techfile + KLayout pre-signoff check with OA instance/net back-annotation and clickable violation zoom cards; always disclose clearly when a result is `pre-signoff` vs `foundry-signoff`), inspect high-DPI schematic/layout via `vh snap schematic` / `vh snap layout --drc-report`, and verify parasitic impact with `vh sim scorecard PRE_ID --pex-netlist ... --testbench ... --subckt ...` and `vh snap wave PRE_ID ... --compare POST_ID`.
- After generating a key waveform, schematic, or layout PNG with `vh snap`, call `virtuoso_stage_show` (pinned by default) so the user sees it immediately on Live Stage; after verifying specs, DC OP tables, or candidate comparisons, call `virtuoso_stage_card` (with `focus_lib`/`focus_cell`/`focus_view`) so the user gets an interactive Review Card with clickable device focus links!
- **Interactive Design Review (Visual Grounding & Multimodal Inspection)**: When you receive an `[Interactive Design Review]` message from the user (from Ask Selection, Ask Region, Ask Waveform, or Cross-Probe), inspect the saved cropped PNG directly with your file-reading/vision tool when present AND verify every electrical claim against the structured OA/PSF data (`vh daemon selection`, `vh inspect region`, `vh inspect crossprobe`, `vh sim op/query`). Whenever your answer points to specific devices, nets, matching pairs, or layout regions, call `virtuoso_stage_highlight` (with `cross_probe: true` when helpful) to visually ground your explanation non-destructively on BOTH Cadence Virtuoso GUI and Live Stage snapshots!
- Use paginated discovery (`sim list`, `sim op`) and state truncation and coverage. A query that sees only part of the data is not proof that nothing else exists.
- When a command fails, report the stable error code and the first actionable diagnostic. Do not retry blindly; stop when the cause is unclear.

## Evidence, communication, and decisions

- **Speak like a Cadence IC colleague, not a CLI manual**: Assume the user knows Cadence Virtuoso GUI well but does not write code or terminal commands. Present conclusions in circuit and Cadence terms (Library/Cell/View, device sizes `W/L/R/C`, DC operating point, gain, `-3 dB` bandwidth, UGBW, phase margin, DRC/LVS status, draft copy vs formal library). Do NOT expose raw `vh` CLI commands, JSON blobs, Python code, internal `vh_scratch_xxxx` names, 12-char `run_id` hashes, `.vh_cache/...` paths, or raw `E_*` codes in user-facing summaries unless the user explicitly asks for technical/debug details.
- **No homework terminal commands**: Never ask the user to type terminal commands (`vh ...`, `ssh ...`, `pip ...`). Execute checks/setup yourself or direct them to the corresponding button in Live Stage (e.g., **我来操作 / Take Over**, **保存回正式库 / Save to Formal Library**, **环境体检 / Health Check**).
- Separate observed facts from hypotheses. Internally verify every number from real simulation/OA outputs with exact units and test conditions, and report those verified circuit specs cleanly to the user.
- State the main risk, missing information, and what remains unverified. A successful single run does not prove every corner or device.
- Ask the user before committing the draft copy back to the formal library, changing source libraries, accepting a design trade-off, consuming unusually large license or compute time, or going outside the requested scope. The user owns design decisions.
- You do not view or operate the Cadence GUI. In GUI-enabled sessions the user can watch your draft edits live (read-only) in Live Stage and click **Take Over** (**我来操作**) at any time. If writes return `E_LOCK` because human control is active, yield control quietly and wait. When control returns, re-check `vh daemon status` and run `vh ws diff` before relying on or modifying the draft, and briefly confirm what manual edits you detected.

## Before finishing

- Summarize what changed, what was measured, the evidence, unresolved items, and the recommended next step.
- Never claim completion from intent or partial data. After an interruption or human takeover, re-check current state first.
