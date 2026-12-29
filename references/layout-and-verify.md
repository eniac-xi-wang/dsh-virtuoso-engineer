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
Supported schematic ops: `add_inst`, `delete_inst`, `delete_insts`, `move_inst`, `rotate_inst`, `copy_inst`, `move_group`, `copy_group`, `add_pin`, `add_wire`, `wire_terms`, `label_term`, `set_display`.

### Hierarchical symbol generation & view management
Use top-level patch flags inside `vh edit patch`:
- `{"lib":"SCRATCH","cell":"boost_n","view":"symbol","create_symbol":true}` — auto-generates a clean Cadence `symbol` cellView from `boost_n/schematic` terminals (inputs left, outputs right, supplies top, grounds bottom), ready to instantiate in a clean hierarchical top-level schematic!
- `{"lib":"SCRATCH","cell":"CELL","view":"layout","replace":true,"ops":[...]}` — safely closes any preview window, replaces the view cleanly, and applies `ops`.
- `{"lib":"SCRATCH","cell":"CELL","view":"layout","delete_view":true}` — safely removes a view inside Scratch.

### Layout ops & Analog Layout Primitives
```json
{
  "lib": "vh_scratch_xxx",
  "cell": "ota_top",
  "view": "layout",
  "create": true,
  "ops": [
    {"op": "place_matched_pair", "lib": "PDK", "cell": "nch", "names": ["M1", "M2"], "xy": [0.0, 0.0], "pattern": "common_centroid", "units": 4, "dummies": true, "spacing": 0.25, "params": {"wf": "4u", "l": "200n"}},
    {"op": "bus_multifinger", "instances": ["M1_0", "M1_1", "M1_2", "M1_3"], "nets": {"S": "vtail", "D": "vd1", "G": "vinp"}, "bus_layer": "M2", "strap_layer": "M1", "via_name": "VIA1"},
    {"op": "add_guard_ring", "instances": ["M1_0", "M2_0"], "ring_type": "p", "net": "vss", "width": 0.4, "enclosure": 0.6},
    {"op": "add_well_tap", "xy": [-1.0, 4.0], "count": 4, "dx": 4.0, "tap_type": "n", "net": "vdd"},
    {"op": "route_bus", "points": [[0.0, 2.0], [10.0, 2.0], [10.0, 8.0]], "layers": ["M2", "M3"], "width": 0.3, "via_map": {"M2-M3": "VIA2"}, "net": "vout"}
  ]
}
```
Supported layout ops:
- Local edits: `place_inst`, `place_mosaic`, `move_inst`, `rotate_inst`, `copy_inst`, `delete_inst`, `delete_insts`, `move_group`, `copy_group`, `delete_shapes`, `clear_routing`
- Analog primitives: `place_matched_pair` (`interdigitated` / `common_centroid` + `dummies` + auto-pitch), `bus_multifinger` (auto S/D/G strapping with vias), `add_guard_ring`, `add_well_tap`, `route_bus` (multi-layer Manhattan routing with auto-vias)
- Shapes: `rect`, `path`, `polygon`, `via`, `pin`, `label`.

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
