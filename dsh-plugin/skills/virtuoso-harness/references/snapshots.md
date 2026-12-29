# Snapshots

```sh
vh snap wave ID in,out --analysis tran.tran --window 0,100ns --overlay
vh snap wave ID out --analysis acOp.ac --window 1kHz,100MHz
vh snap wave PRE_ID out --analysis acOp.ac --compare POST_ID:acOp.ac
vh snap schematic LIB CELL schematic --theme light --hide-params
vh snap layout LIB CELL layout --render-side remote
vh snap layout LIB CELL layout --roi=0,0,20,12 --layers M1,M2 --hide-labels \
  --layer-map project.layermap --lyp project.lyp --drc-report drc.lyrdb
```

All snap commands save a PNG in the client's `.vh_cache/` and stream to Live Stage. Open `data.local_path` when inspecting visually.

- **Schematic.** `vh snap schematic LIB CELL [VIEW]` renders a crisp, high-DPI PNG directly from OA schematic geometry (no `schPlot` or X11 screenshot tool required). Use `--hide-params` on large transistor schematics to suppress parameter clutter, or `--theme dark`.
- **Wave.** Choose up to eight signals from one successful run and analysis. Window bounds use seconds or Hz, with optional units. Omit the window for the full sweep.
  - `--mode auto|bode|mag|phase|linear`: `auto` renders a dual-panel **Bode plot** (Magnitude in dB + unwrapped Phase in degrees) on a logarithmic frequency axis for complex AC sweeps, and linear waveforms for transient sweeps.
  - `--x-scale auto|log|linear`: defaults to `log` for multi-decade frequency sweeps and `linear` for time sweeps.
  - `--overlay`: plots multiple transient/linear signals on shared axes (Bode panels automatically overlay multiple signals with distinct colors).
  - `--compare RUN_ID[:ANALYSIS]`: overlays the same signal(s) from a second run (e.g. pre-layout vs post-layout) with automatic delta metrics (`data.deltas`).
  - `--format png|json`: `json` returns compact downsampled curve data for Live Stage's interactive oscilloscope/Bode viewer.
  - `--theme light|dark`: `light` (default) renders a clean white IEEE/datasheet figure; `dark` renders neutral charcoal.
  - `--no-markers`: hides automatic `-3 dB`, `0 dB / UGBW`, and `PM` callout markers (enabled by default; exact extracted values are also returned in `data.metrics`).
- **Layout.** Use a saved OA view. Omit `--roi` for automatic bounding-box ROI and omit `--layers` (or pass `auto`) to auto-discover active GDS layers. The scale bar sits outside the plot area in the footer and pin/net labels use collision-avoided placement; pass `--hide-labels` or `--label-size N` to tune annotations. Pass `--drc-report PATH` to parse Calibre RVE, KLayout `.lyrdb`, or JSON DRC reports directly, or repeat `--drc=x1,y1,x2,y2`. KLayout is read-only.
- **Transfer.** Use `--render-side remote` when only PNGs may leave the server. The default `auto` can fall back to `local` if server dependencies are missing. Local rendering transfers the complete compressed GDS temporarily. Check `render_side`, `cache_hit` and `export_warnings`.
- **Coordinates.** For layout `plot_px=[L,T,R,B]` and `roi=[x1,y1,x2,y2]`, map µm to pixels with `u=L+(x-x1)*(R-L)/(x2-x1)` and `v=B-(y-y1)*(B-T)/(y2-y1)`.
