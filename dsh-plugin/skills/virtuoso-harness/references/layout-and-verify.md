# Analog Back-End: Layout, Structural Patching & Verification (DRC / LVS / PEX)

All back-end edits stay strictly inside an active **Scratch** library, follow the `agent`/`human` control mode boundary, and stream live updates to Virtuoso Live Stage.

## 1. Inspecting a Layout

```sh
vh inspect cell LIB CELL layout --geo
vh inspect cell LIB CELL layout --layers M1,M2 --bbox 0,0,40,30
```

Returns `instances`, `pins`, `nets`, `layers` (shape counts per LPP), `vias`, `mosaics`, `pr_boundary`, and `bbox`.

## 2. Structural Edits in Scratch (`vh edit patch`)

Instead of raw `vh eval`, use `vh edit patch` with declarative `ops` inside Scratch (saves atomically and triggers GUI Auto-Follow):

### Schematic ops
```json
{
  "lib": "vh_scratch_xxx",
  "cell": "demo_rc_lpf",
  "view": "schematic",
  "create": true,
  "ops": [
    {"op": "add_inst", "lib": "analogLib", "cell": "res", "name": "R0", "xy": [1.0, 0.0], "params": {"r": "1k"}},
    {"op": "add_inst", "lib": "analogLib", "cell": "cap", "name": "C0", "xy": [3.0, -1.0], "params": {"c": "15.9p"}},
    {"op": "add_pin", "name": "in", "direction": "input", "xy": [0.0, 0.0]},
    {"op": "add_pin", "name": "out", "direction": "output", "xy": [4.0, 0.0]},
    {"op": "wire_terms", "from": ["R0", "MINUS"], "to": ["C0", "PLUS"], "label": "out"},
    {"op": "label_term", "inst": "C0", "term": "MINUS", "net": "gnd!"}
  ]
}
```
Supported schematic ops: `add_inst`, `delete_inst`, `add_pin`, `add_wire`, `wire_terms`, `label_term`.

### Layout ops
```json
{
  "lib": "vh_scratch_xxx",
  "cell": "demo_rc_lpf",
  "view": "layout",
  "create": true,
  "ops": [
    {"op": "place_inst", "lib": "PDK", "cell": "nmos", "name": "M0", "xy": [0.0, 0.0], "params": {"w": "2u", "l": "0.18u"}},
    {"op": "place_mosaic", "lib": "PDK", "cell": "cap_unit", "name": "C_ARR", "xy": [10.0, 0.0], "rows": 2, "cols": 2, "dx": 4.0, "dy": 4.0},
    {"op": "rect", "layer": "M1", "purpose": "drawing", "bbox": [0.0, 1.0, 8.0, 1.4]},
    {"op": "path", "layer": "M2", "purpose": "drawing", "width": 0.4, "points": [[1.0, 1.2], [1.0, 5.0], [6.0, 5.0]]},
    {"op": "via", "via_name": "M1_M2", "xy": [1.0, 1.2], "rows": 2, "cols": 2},
    {"op": "pin", "name": "out", "direction": "output", "layer": "M2", "bbox": [5.6, 4.8, 6.4, 5.2]}
  ]
}
```
Supported layout ops: `place_inst`, `place_mosaic`, `rect`, `path`, `polygon`, `via`, `pin`, `label`, `clear_routing`.

## 3. High-Res Layout Snapshots with Auto-ROI & DRC Reports

```sh
# Auto-discovers active layers and cell bounding box (no manual --roi needed):
vh snap layout SCRATCH CELL layout --render-side remote

# Directly overlay a Calibre RVE (.drc.results), KLayout (.lyrdb), or JSON DRC report:
vh snap layout SCRATCH CELL layout --drc-report /path/to/drc.lyrdb --render-side remote
```

## 4. Async DRC / LVS / PEX & Pre/Post-Layout Comparison

Submit site verification scripts (or KLayout `.drc`/`.lvs` scripts, or commands configured via `VH_DRC_CMD` / `VH_LVS_CMD` / `VH_PEX_CMD`) through the existing async `sim` queue:

```sh
vh sim run verify_drc.sh --engine drc
vh sim run verify_lvs.sh --engine lvs
vh sim run extract_pex.sh --engine pex
vh sim status RUN_ID   # includes compact `data.summary` (violations, MATCH/MISMATCH, netlist_path)
```

Call `virtuoso_track_sim` after submitting so DSH tracks progress in the Session panel and wakes you upon completion.

Once PEX produces a parasitic netlist (`data.summary.netlist_path`), run post-layout Spectre simulation (`POST_ID`) and compare directly against pre-layout (`PRE_ID`):

```sh
vh snap wave PRE_ID out --analysis ac.ac --compare POST_ID:ac.ac
```

The overlay plot shows both curves together and reports automatic degradation deltas (`Δf-3dB`, `ΔUGBW`, `ΔPM`, `ΔVpp`) in the header and `data.deltas`.
