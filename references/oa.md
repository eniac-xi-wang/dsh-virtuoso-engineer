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

## Edit in Scratch

One persistent Scratch workspace can be active per project. If `meta.workspace` is already set, inspect `vh ws diff` before deciding whether that workspace belongs to this task. Preserve unrelated work.

1. Fork the smallest suitable scope with `vh ws fork LIB --cell CELL`. Omitting `--cell` copies the library's eligible OA views. Read `data.source`, `data.cell`, `data.tech_lib` and `data.workspace`. Copied instances retain their master references.
2. Replace `SCRATCH` below with that exact workspace name. Choose the single edit or the inline JSON patch. Derive editable parameter names and units from the instance CDF.
3. Check the saved result and review the diff before simulation or writeback.

```sh
vh edit set-param SCRATCH CELL schematic R0 r=2k
vh edit patch '[{"lib":"SCRATCH","cell":"CELL","view":"schematic","inst":"R0","params":{"r":"2k"}}]'
vh ws diff
```

`set-param` accepts several unique `PARAM=VALUE` assignments. `patch` accepts one JSON object or an array of objects, including changes to multiple forked views. Specify each instance parameter once. Use JSON strings for engineering suffixes.

Check `data.verified`. For a single edit inspect `before`, `after`, `properties` and `callbacks`. For a patch inspect `changes`. Look for callback-derived differences in `ws diff`. On a verification error inspect the saved CDF and diff before retrying. The diff covers instance parameters and properties. It is not a full layout or connectivity comparison.

**Netlisting is separate.** The simulation command reads an existing input file. Regenerate or update the deck through the project's workflow and confirm it reflects the verified Scratch values before using its results.

- `vh ws commit` writes changed views to the source and retires the workspace. Use it only for authorized writeback after verification. Check `data.committed` and re-read the source.
- A source conflict requires review. `--force` can overwrite concurrent source changes. Never add it as an automatic retry.
- `vh ws rollback` discards the active copy. Use it only when the changes may be discarded. If the user wants review first, leave Scratch intact.

## Multi-step checkpoints for topology exploration

`vh ws fork` automatically saves the clean forked state as checkpoint `s000` (`base`). During multi-round topology exploration, save named checkpoints inside Scratch before trying competing architectures or risky structural changes:

```sh
vh ws snapshot miller-comp --note "UGBW=85MHz, PM=64deg"
vh ws restore base
vh ws snapshot folded-cascode --note "UGBW=140MHz, PM=58deg"
vh ws snapshots
vh ws restore miller-comp
```

- Checkpoints live inside the Scratch directory (`_snapshots/`), exclude `.cdslck` lock files, and are removed automatically on `ws commit` or `ws rollback`.
- `vh ws restore TARGET` accepts either a checkpoint `id` (`s001`) or `label` (`base`, `miller-comp`). Restoring never deletes other checkpoints, so you can switch freely between candidate topologies. In GUI mode with `auto_follow`, Live Stage refreshes to the restored view automatically.
