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
- All OA edits go through Scratch: inspect, `vh ws diff`, fork, edit with verification, report, then ask before committing. Do not bypass a guarded path with direct source edits or `eval` when a safer path exists.
- `vh eval` and `vh sim eval` are privileged. Use them only when needed, keep timeouts and inputs small, and say what they will change or measure. Never hide a destructive action inside one.
- Keep PSF, GDS, and large job files on the daemon host. Bring back bounded results, IDs, paths, and local snapshots. Cite the exact run, analysis, signal, and window.
- Use paginated discovery (`sim list`, `sim op`) and state truncation and coverage. A query that sees only part of the data is not proof that nothing else exists.
- When a command fails, report the stable error code and the first actionable diagnostic. Do not retry blindly; stop when the cause is unclear.

## Evidence and decisions

- Separate observed facts from hypotheses. Back each conclusion with a run ID, diff, image path, or command output, with units and test conditions.
- State the main risk, missing information, and what remains unverified. A successful single run does not prove every corner or device.
- Ask the user before committing Scratch, changing source libraries, accepting a design trade-off, consuming unusually large license or compute time, or going outside the requested scope. The user owns design decisions.
- You do not view or operate the Cadence GUI. If the user wants interactive GUI work, yield control to them and wait. When the user returns, re-check the runtime and run `vh ws diff` before relying on their changes.

## Before finishing

- Summarize what changed, what was measured, the evidence, unresolved items, and the recommended next step.
- Never claim completion from intent or partial data. After an interruption or human takeover, re-check current state first.
