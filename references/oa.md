# OA inspection and Scratch edits

## Inspect OA and CDF

Start with the smallest known scope. If the library, cell and view are already known, query that view directly.

```sh
vh inspect libs
vh inspect cells LIB --filter 'amp*'
vh inspect cell LIB CELL schematic
vh inspect cell LIB CELL layout --geo
vh inspect cdf LIB CELL --inst R0
vh inspect cdf LIB DEVICE --all
```

- `libs` returns visible library names and technology bindings. `cells` returns matching names and views. Quote the case-sensitive glob to prevent shell expansion.
- `cell` returns `instances` with master references and terminal-to-net connections, `pins` and `nets`. `--geo` adds the view bounding box, instance placement, orientation, boxes and pin boxes. Inspect the intended view before assigning a role to a device.
- `cdf LIB CELL --inst INST` reads the instance CDF in the **parent schematic**. Without `--inst` it reads the named cell's CDF. Use `--all` for a missing field or hidden default. Parameters include `name`, `type`, `value`, `default`, `editable` and `display`.
- `vh inspect netlist LIB CELL [VIEW] [--flat] [--out FILE] [--check-against FILE]` natively exports a runnable Spectre `.scs` subcircuit (or flat netlist) directly from the OA schematic hierarchy (using real `simInfo->spectre` `termOrder`, `propMapping`, and `model` parameters), returns a deterministic `oa_hash`, and with `--check-against` verifies 1-to-1 instance, model, terminal net, and SI-equivalent parameter parity against an existing Spectre testbench.

## Multi-project named workspaces (isolated projects in one environment)

One Cadence environment (one `cds.lib` / PDK / single Virtuoso license) supports **multiple isolated named project workspaces**. Each project gets its own formal OA library, its own isolated Scratch copy, its own branches/checkpoints, and its own remote file directory (`projects/<name>/{netlists,scripts,reports}`):

```sh
vh ws projects
vh ws new ota_65n --tech tsmcN65             # creates OTA_65N lib + projects/ota_65n/ + isolated Scratch
vh ws use dec38_65n                          # hot-switches Scratch via vhUseLib (no Virtuoso restart)
vh ws fork EXISTING_LIB --project my_proj    # fork an existing library into a dedicated named project
vh ws delete-project old_proj                # unregister project (keeps formal OA library on disk)
```

## Edit in Scratch

Always check `vh ws projects` and `vh daemon status` first. Never mix a brand-new unrelated circuit into another project's Scratch — create a dedicated project with `vh ws new <NAME> --tech <PDK>` (or switch to the right project via `vh ws use <NAME>`).

1. Fork or create a project with `vh ws new NAME --tech PDK` or `vh ws fork LIB --cell CELL --project NAME`. Read `data.project`, `data.project_dir`, `data.source`, `data.tech_lib` and `data.workspace`. Copied instances retain their master references.
2. Replace `SCRATCH` below with that exact workspace name. Choose the single edit or the inline JSON patch. Derive editable parameter names and units from the instance CDF. Numeric SI equivalence (`72.0u` == `72u`, `0.7u` == `700n`) is accepted automatically, and batch patches report ALL parameter mismatches in a single error.
3. Check the saved result and review the diff before simulation or writeback.

```sh
vh edit set-param SCRATCH CELL schematic R0 r=2k
vh edit patch '[{"lib":"SCRATCH","cell":"CELL","view":"schematic","inst":"R0","params":{"r":"2k"}}]'
vh ws diff --cell CELL --view schematic
```

- Selective `vh ws diff --cell CELL [--view VIEW]` filters out unrelated cells in Scratch.
- Selective `vh ws commit --cell CELL [--view VIEW] --keep` commits only the chosen cell/view(s) back to the source library, refreshes their baseline in Scratch, and keeps remaining uncommitted cells alive in Scratch.
- `vh ws commit` (without `--keep` or remaining unselected cells) writes all changed views to the source and retires the workspace. Never retry a conflict automatically with `--force`.
- `vh ws rollback` discards the active copy.

## Parallel candidate branches & multi-step checkpoints

`vh ws fork` starts on branch `main` and automatically saves checkpoint `s000` (`base`). For parallel topology exploration, create independent named branches inside Scratch and compare them non-destructively:

```sh
vh ws branch folded-cascode --note "Gain-boosted candidate"
vh ws branch telescopic --from main --note "Lower power candidate"
vh ws branches
vh ws compare main folded-cascode --cell ota_top
vh ws switch folded-cascode
```

You can also capture linear checkpoints on any branch with `vh ws snapshot <label> --note "..."`, `vh ws snapshots`, and `vh ws restore <target>`. Both `_branches/` and `_snapshots/` live inside Scratch and are cleaned up automatically on full `ws commit` or `ws rollback`.
