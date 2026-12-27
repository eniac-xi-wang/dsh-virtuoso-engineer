# Snapshots

```sh
vh snap wave ID in,out --analysis tran.tran --window 0,100ns
vh snap wave ID out --analysis acOp.ac --window 1kHz,100MHz
vh snap layout LIB CELL layout --roi=-1,0,20,12 --layers 11/0,12/0 --render-side remote
vh snap layout LIB CELL layout --roi=0,0,20,12 --layers M1,M2 \
  --layer-map project.layermap --lyp project.lyp --drc=4,5,6,7
```

Both commands save a PNG in the client's `.vh_cache/`. Open `data.local_path`. Use the measured values for quantitative claims.

- **Wave.** Choose up to eight signals from one successful run and analysis. Window bounds use seconds or Hz, with optional units. Omit the window for the full sweep. Check `window`, `axis` and `plots` in the reply.
- **Layout.** Use a saved OA view. The ROI is `x1,y1,x2,y2` in µm. Use `--roi=...` for a negative first coordinate. Layers can be numeric layer/datatype pairs or mapped names. The daemon reads the Cadence layer map and KLayout colors. Repeat `--drc` to overlay known boxes. This command performs no DRC and KLayout is read-only.
- **Transfer.** Use `--render-side remote` when only PNGs may leave the server. The default `auto` can fall back to `local` if server dependencies are missing. Local rendering transfers the complete compressed GDS temporarily. Check `render_side`, `cache_hit` and `export_warnings`.
- **Coordinates.** For layout `plot_px=[L,T,R,B]` and `roi=[x1,y1,x2,y2]`, map µm to pixels with `u=L+(x-x1)*(R-L)/(x2-x1)` and `v=B-(y-y1)*(B-T)/(y2-y1)`.
