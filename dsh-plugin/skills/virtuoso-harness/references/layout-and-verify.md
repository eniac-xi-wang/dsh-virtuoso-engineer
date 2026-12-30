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
Supported schematic ops: `add_inst`, `delete_inst`, `delete_insts`, `move_inst`, `rotate_inst`, `copy_inst`, `move_group`, `copy_group`, `add_pin`, `add_wire`, `wire_terms`, `label_term`, `set_display`, `auto_route`.

`auto_route` runs an obstacle-avoiding orthogonal A* schematic wire router over existing instances/pins (skipping supply rails `vdd`/`vss`/`gnd` by default so supplies stay clean stubs, replacing redundant stub wires on routed nets, adding one clean net label per net, and running `schCheck`):
```json
{"op": "auto_route", "skip_nets": ["vdd", "vss", "gnd", "gnd!"], "replace_existing_wires": true, "grid": 0.125}
```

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

## 4. Unified DRC / LVS / PEX Verification (`vh sim verify`) & Pre/Post-Layout Comparison

Run unified verification directly from OA layout/schematic via `vh sim verify`:

```sh
# 1. Unified DRC (auto-selects Calibre/Assura/PVS when --deck + binary exist, or OA Techfile + KLayout pre-signoff):
vh sim verify SCRATCH CELL layout --mode drc
vh sim verify SCRATCH CELL layout --mode drc --engine calibre --deck /path/to/calibre.drc

# 2. Unified LVS (exports GDS + SPICE/CDL source netlist, checks connectivity shorts/opens & OA parity, or runs foundry LVS):
vh sim verify SCRATCH CELL layout --mode lvs --schem-view schematic
vh sim verify SCRATCH CELL layout --mode lvs --engine calibre --deck /path/to/calibre.lvs

# 3. Generate reproducible Calibre/Assura/PVS runset package without executing binary (useful for offline/staging):
vh sim verify SCRATCH CELL layout --mode pex --engine calibre --deck /path/to/calibre.rcx --generate-only

# 4. Overlay DRC report directly onto high-DPI layout snapshot:
vh snap layout SCRATCH CELL layout --drc-report <data.drc_report_path> --render-side remote

# 5. Zoom Live Virtuoso directly onto a violation box (also happens on click in Live Stage Review Card):
vh daemon focus SCRATCH CELL layout --bbox X1,Y1,X2,Y2
```

Every `vh sim verify` run:
- Automatically exports GDSII (`strmout`) and (for LVS/PEX) SPICE/CDL source netlist (`vh inspect netlist --format spice`).
- Back-annotates DRC violation boxes onto overlapping OA instances and nets (`annotated_violations`).
- Emits an interactive Live Stage Review Card with clickable rows that zoom live Virtuoso to the exact violation box, clearly distinguishing `foundry-signoff` vs `pre-signoff` (`OA techfile + KLayout`).

For standalone site verification scripts, you can still queue them directly via `vh sim run verify_drc.sh --engine drc` (configured via `VH_DRC_CMD` / `VH_LVS_CMD` / `VH_PEX_CMD`).

### Pre-Layout vs. Post-Layout (PEX) Scorecard & Waveform Comparison

Once PEX produces a parasitic netlist (`*.pex.netlist`, `*.dspf`, `*.pex.scs`), either compare an existing post-layout run (`POST_ID`) or let `vh sim scorecard` automatically substitute the DUT subckt in your testbench, run post-layout Spectre, count parasitic R/C elements, and push a side-by-side comparison Review Card:

```sh
# Auto-substitute subckt with PEX netlist, run post-layout Spectre, and compare deltas (ΔAv0, ΔUGBW, ΔPM):
vh sim scorecard PRE_ID --pex-netlist cell.pex.netlist --testbench tb.scs --subckt ota_top --ac-signal vout --spec '{"av0_db":">=80","pm_deg":">=60"}'

# Or compare two completed runs directly:
vh sim scorecard PRE_ID --post-run POST_ID --ac-signal vout
vh snap wave PRE_ID out --analysis ac.ac --compare POST_ID:ac.ac
```

The Scorecard comparison flags any spec regression (`Pre PASS -> Post FAIL/WARN`), while the overlay wave plot reports automatic degradation deltas (`Δf-3dB`, `ΔUGBW`, `ΔPM`, `ΔVpp`).
