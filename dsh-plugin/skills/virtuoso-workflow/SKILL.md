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
- All OA edits (schematic and layout) go through Scratch: inspect, `vh ws diff`, fork (`--create-lib` if starting a blank project), edit via `vh edit set-param` or declarative `vh edit patch` ops with verification, report, then ask before committing. Do not bypass a guarded path with direct source edits or `eval` when a safer path exists.
- For multi-round topology exploration (e.g., comparing Miller vs. feedforward compensation, or trying alternative circuit/layout structures): save a named Scratch checkpoint (`vh ws snapshot <label> --note "<key metrics>"`) whenever a candidate reaches a working milestone, then `vh ws restore base` or `vh ws restore <label>` to branch/switch non-destructively between topologies without losing earlier candidates.
- Note on schematic display labels: `analogLib` symbols hide parameters that equal their CDF default value (e.g. `res` `r=1K`); verify effective values via `vh inspect cdf` or netlist rather than assuming a missing canvas label means an unset parameter.
- For analog back-end closure (layout → DRC/LVS → PEX → post-layout simulation): place/route structured geometry via `vh edit patch` in Scratch (or yield to human **Take Over** for fine manual routing), queue DRC/LVS/PEX via `vh sim run --engine drc|lvs|pex` + `virtuoso_track_sim`, inspect violations with `vh snap layout --drc-report`, and verify parasitic impact with `vh snap wave PRE_ID ... --compare POST_ID`.
- `vh eval` and `vh sim eval` are privileged. Use them only when needed, keep timeouts and inputs small, and say what they will change or measure. Never hide a destructive action inside one.
- Keep PSF, GDS, and large job files on the daemon host. Bring back bounded results, IDs, paths, and local snapshots. Cite the exact run, analysis, signal, and window.
- When submitting an async simulation with `vh sim run`, call `virtuoso_track_sim` if available so the Session panel tracks it and background completion wakes this session automatically.
- After generating a key waveform or layout PNG with `vh snap wave` or `vh snap layout`, call `virtuoso_stage_show` if available so the user sees it immediately on the right-sidebar Live Stage (in addition to `read_image` when you need to inspect it yourself).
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
