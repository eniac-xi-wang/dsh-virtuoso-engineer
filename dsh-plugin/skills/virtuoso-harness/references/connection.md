# Connections and lifecycle

If the project is already connected, use its current target. For a new setup, start the service **on the target host** after loading its Cadence environment. Use the selected profile consistently.

```sh
# On the target, from the project root
vh daemon start --work-dir . --idle-timeout 1800
vh daemon status

# On a remote client, using an OpenSSH host alias
vh --profile lab connect HOST --work-dir /absolute/target/project
vh --profile lab daemon status
```

Local start selects the project. `vh connect local --work-dir DIR` selects an existing local daemon. SSH uses the configured alias and the target's actual project path. Running a local start with `--work-dir` creates or selects a local service.

- Virtuoso starts on demand for OA or SKILL operations. A null `virtuoso_pid` is normal for a simulation-only session. The idle timer releases Virtuoso. The Python service stays available. OCEAN may require its own license.
- Configure binaries on the daemon host via `PATH` or `VH_VIRTUOSO`, `VH_SPECTRE`, `VH_OCEAN`, `VH_PSF` and `VH_STRMOUT`. Cadence `psf` decodes binary results on the server. `VH_SIM_SLOTS` defaults to one. Extra submitted jobs can queue.
- For authorized recording use `vh daemon start --work-dir . --record DIR`. Inspect `data.journal` and `data.record` in status and `meta.recorded` per request. `DIR/skill.jsonl` may contain design information even after token redaction.
- `vh daemon unlock DIR` checks for stale same-host, same-user locks under the project. Use only for a confirmed stale-lock issue. Stop the selected service with `vh daemon stop` only when it is yours to stop. Stopping the daemon is not a job cancellation mechanism.
