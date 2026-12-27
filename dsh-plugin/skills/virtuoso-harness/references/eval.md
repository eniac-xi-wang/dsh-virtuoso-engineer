# Cadence SKILL

Use `vh api search dbGetOverlaps` to retrieve signatures or documentation from the target installation. Use `vh eval` when a dedicated command cannot express the operation. It accepts a single shell argument containing one expression or a multiline block. Read the final value from `data.value`.

```sh
vh eval 'getVersion(t)' --timeout 10
vh eval 'let((lib)
  lib = ddGetObj("analogLib")
  when(lib lib~>name)
)' --timeout 10
```

**Direct evaluation bypasses Scratch checks.** It can write production data. Prefer read-only expressions. Scope any authorized design edits to the confirmed Scratch copy. Explicit `hiDisplay*` calls are blocked, a form watcher handles unexpected dialogs, and `errset` catches evaluation errors. A timeout or error cannot undo earlier writes. Inspect the current state before retrying.
