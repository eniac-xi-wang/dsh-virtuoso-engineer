import { LayoutViewer, LAYER_META } from './layoutViewer.js';
import { BodeScope, TranScope } from './waveOscilloscope.js';

/* ==========================================================================
   Static Content Definitions (Install, Branches, Pipeline, 9 CLI Groups)
   ========================================================================== */
const INSTALL_MODES = {
  desktop: {
    prompt: 'AI ›',
    cmd: 'Install the local plugin bundle at /path/to/dsh-virtuoso-engineer/dsh-plugin into my desktop profile.',
    note: 'Zero-CLI setup for DeepSeek Harness Desktop (macOS / Linux / Windows)',
  },
  cli: {
    prompt: '$',
    cmd: 'git clone https://github.com/eniac-xi-wang/dsh-virtuoso-engineer.git && pip install -e ./dsh-virtuoso-engineer',
    note: 'Standalone vh CLI + Python daemon (Python 3.11+)',
  },
  skill: {
    prompt: '$',
    cmd: 'cp -r dsh-virtuoso-engineer/dsh-plugin/skills/* ~/.claude/skills/   # Works with Claude Code, Codex, Cursor',
    note: 'Portable SKILL.md agent integration for any coding agent',
  },
};

const BRANCH_DEMOS = {
  multi_vt: {
    cmd: 'vh ws compare main branch/multi_vt',
    lines: [
      { cls: 'diff-meta', text: '# Comparing Scratch branches — Source lib FC_OTA_20M untouched (0 mutations)' },
      { cls: 'diff-del',  text: '- MNINP/MNINN: nch (l=600n w=12u)       → VCM=0.45V MNTAIL hdrm: -29.5 mV (triode)' },
      { cls: 'diff-add',  text: '+ MNINP/MNINN: nch_lvt (l=1u w=12u nf=6) → VCM=0.45V MNTAIL hdrm: +53.2 mV (SAT)' },
      { cls: 'diff-del',  text: '- MNMIRR/MNMIRO: nch (l=1.2u w=12u)     → FF/85°C MNCASR hdrm: -18.8 mV' },
      { cls: 'diff-add',  text: '+ MNMIRR/MNMIRO: nch_hvt (l=1.2u w=16u) → ALL 15/15 PVT corners 100% SAT (+119 mV nom)' },
      { cls: 'diff-add',  text: '✓ Av0: 59.2 dB → 63.02 dB (+3.8 dB) | GBW: 42.83 MHz | MC Yield: 100% (50/50)' },
    ],
  },
  main: {
    cmd: 'vh ws diff --cell fc_ota_20m',
    lines: [
      { cls: 'diff-meta', text: '# Active Scratch: vh_scratch_u3evxzn9 vs Source: FC_OTA_20M' },
      { cls: 'diff-add',  text: '+ fc_ota_20m/schematic   (19 instances, 15 nets, 5 pins, orthogonal routed)' },
      { cls: 'diff-add',  text: '+ fc_ota_20m/symbol      (auto-generated canonical pin order)' },
      { cls: 'diff-add',  text: '+ fc_ota_20m/layout      (26 PCells, Double Guard Ring + Dual 2×2 Cross-Quad, 56.2 × 47.6 µm, 48/48 DRC)' },
      { cls: 'diff-meta', text: '# Snapshot s006 ("golden_v5", full 360° macro + RBIAS isolation) saved — rollback anytime' },
    ],
  },
  high_gbw: {
    cmd: 'vh ws branch exp_low_power && vh edit set-param ... RBIAS l=120u',
    lines: [
      { cls: 'diff-meta', text: '# Parallel exploration branch without losing golden_v5 state' },
      { cls: 'diff-del',  text: '- RBIAS: l=100u (IDD=182.1 µA, GBW=42.83 MHz, SR=+26.3 V/µs)' },
      { cls: 'diff-add',  text: '+ RBIAS: l=120u (IDD=147.7 µA, GBW=38.43 MHz, SR=+21.2 V/µs)' },
      { cls: 'diff-meta', text: '# Instant 1-command switch back: vh ws switch main' },
    ],
  },
};

const PIPELINE_STAGES = [
  {
    num: '01', title: 'OA Schematic', cmd: 'vh edit patch',
    desc: 'Declarative atomic structural edits build symmetrical multi-Vt schematics, enforce real PDK CDF callback validation (catching tsmcN65 RBIAS length limits automatically), route orthogonal wires, and auto-generate symbols.',
    code: `$ vh edit patch @schematic_patch.json\n{\n  "cell": "fc_ota_20m", "view": "schematic",\n  "ops_applied": 94, "created_symbol": true,\n  "pins": ["vinp", "vinm", "out", "vdd", "gnd"]\n}`,
  },
  {
    num: '02', title: 'Native Netlist', cmd: 'vh inspect netlist',
    desc: 'Exports runnable Spectre (.scs) and SPICE/CDL (.cdl) subcircuits straight from OpenAccess using authentic simInfo->spectre termOrder, propMapping (w→wf, nf→fingers), and PDK-derived ad/as/pd/ps/nrd/nrs parasitics.',
    code: `$ vh inspect netlist vh_scratch fc_ota_20m --out fc_ota_20m.scs\n// OA Fingerprint: 1a2ad119961e0939\nsubckt fc_ota_20m (vinp vinm out vdd gnd)\n  MNINP (X1 vinp tail gnd) nch_lvt l=1u w=12.0u nf=6 ...\n  MNMIRR (Y1 Z1 gnd gnd)   nch_hvt l=1.2u w=16.0u nf=8 ...`,
  },
  {
    num: '03', title: 'Smart Parity', cmd: '--check-against',
    desc: 'Mathematically proves schematic-to-testbench consistency: separates external testbench stimuli/loads (VDD, VIN, CL, LFB) from DUT devices and ignores omitted unity defaults or derived PDK callbacks unless --strict is passed.',
    code: `$ vh inspect netlist vh_scratch fc_ota_20m --check-against tb_oa_mc.scs\n{\n  "consistent": true, "matched_instances": 19,\n  "model_mismatches": [], "net_mismatches": [],\n  "param_mismatches": [], "oa_hash": "1a2ad119961e0939"\n}`,
  },
  {
    num: '04', title: 'Scorecard & MC', cmd: 'vh sim scorecard / mc',
    desc: 'Computes publication-grade AC Bode, multi-edge 10–90% transient slew/settling, multi-endpoint MOSFET saturation audits, 15-corner PVT sweeps, and 50-sample Process+Mismatch Monte Carlo yield & Cpk histograms.',
    code: `$ vh sim mc tb_oa_mc.scs --samples 50 --variation all --ac-signal out\n{\n  "samples": 50, "overall_yield_pct": 100.0,\n  "av0_db": "62.84 ± 0.58 dB (Cpk 4.47)",\n  "ugbw_hz": "43.45 ± 2.43 MHz (Cpk 3.22)",\n  "pm_deg": "68.41 ± 0.30 deg (Cpk 9.26)"\n}`,
  },
  {
    num: '05', title: 'Verify & GDS', cmd: 'vh sim verify',
    desc: 'Streams out real GDS, executes OA Techfile + KLayout pre-signoff DRC and connectivity LVS with back-annotation to OA instances, and generates ready-to-run Calibre / Assura / PVS foundry verification decks.',
    code: `$ vh sim verify vh_scratch fc_ota_20m --mode lvs\n{\n  "status": "PRECHECK_MATCH",\n  "extracted_clusters": 15, "pin_parity_ok": true,\n  "short_count": 0, "open_count": 0\n}`,
  },
];

const REVIEW_MODES = [
  {
    id: 'grounding',
    num: '01 · Visual Grounding',
    tabTitle: 'AI Visual Grounding',
    tabSub: 'geCreateHilightSet + SVG',
    badge: 'Non-Destructive Multi-Color Highlights',
    title: 'AI Highlights Findings Live Inside Cadence Virtuoso & Live Stage',
    desc: 'When the agent explains a matching structure, parasitic path, or failing device, it calls virtuoso_stage_highlight to draw high-contrast native Cadence hilite overlays (and synchronized SVG overlays on static layout/schematic snapshots)—zero OA mutation and zero Scratch dirtiness.',
    chips: [
      { text: 'geCreateHilightSet', green: false },
      { text: '0 OA Mutations · 0 Dirty Scratch', green: true },
      { text: 'Live GUI + Static Snap SVG Sync', green: false },
    ],
    img: './assets/virtuoso_visual_grounding.png',
    imgAlt: 'Real Cadence Virtuoso IC618 multi-color AI Visual Grounding highlights',
    imgCaption: 'Real Cadence Virtuoso IC618 — AI-driven multi-color geCreateHilightSet highlights (IN+ Quad cyan, IN- Quad amber, Tail A/B green)',
    imgBadge: 'Real Cadence IC618 · Multi-Color Visual Grounding',
    footLeft: 'Cyan: IN+ Quad (MNINP_A/B) · Amber: IN- Quad (MNINN_A/B) · Green: Tail A/B',
    footRight: 'Click image to inspect 1440×900 capture',
    simPill: '',
    payloadLabel: 'virtuoso_stage_highlight / vh daemon highlight',
    cmd: 'vh daemon highlight vh_scratch_u3evxzn9 fc_ota_20m layout --items-json \'[{"kind":"inst","target":"MNINP","color":"cyan","label":"IN+ Quad"},{"kind":"inst","target":"MNINN","color":"amber","label":"IN- Quad"},{"kind":"inst","target":"MNTAIL","color":"green","label":"Tail A/B"}]\' --zoom --cross-probe',
    json: `{
  "ok": true,
  "data": {
    "lib": "vh_scratch_u3evxzn9",
    "cell": "fc_ota_20m",
    "view": "layout",
    "matched": 6,
    "items": [
      { "target": "MNINP",  "color": "cyan",  "label": "IN+ Quad", "matched_names": ["MNINP_A", "MNINP_B"] },
      { "target": "MNINN",  "color": "amber", "label": "IN- Quad", "matched_names": ["MNINN_B", "MNINN_A"] },
      { "target": "MNTAIL", "color": "green", "label": "Tail A/B", "matched_names": ["MNTAIL_B", "MNTAIL_A"] }
    ],
    "counterpart": { "view": "schematic", "matched": 3 },
    "scratch_dirty": null
  }
}`,
  },
  {
    id: 'selection',
    num: '02 · Click-to-Ask',
    tabTitle: 'Ask Selection',
    tabSub: 'Read-Only Browse · 2 ms',
    badge: 'Decoupled Read-Only Browse vs. Human Edit',
    title: 'Click Any Transistor on the Live Canvas—Ask AI Without Locking Writes',
    desc: 'In default Agent mode, Virtuoso stays in ?mode "r" while a Host-side RFB gate allows zoom, pan, and click-select (blocking all write keys). Clicking a device automatically floats an Ask AI / Cross-Probe pill populated with live geGetSelSet CDF parameters—so AI can immediately act on edit requests with zero E_LOCK friction.',
    chips: [
      { text: '2 ms geGetSelSet Read', green: true },
      { text: 'RFB Read-Only Key Whitelist', green: false },
      { text: 'Optional Handback-on-Send', green: false },
    ],
    img: './assets/layout_virtuoso_gui.png',
    imgAlt: 'Live Cadence Virtuoso Canvas with Click-to-Ask Selection Pill',
    imgCaption: 'Read-Only Browse on Live Virtuoso Canvas — click any device to surface structured CDF context & Ask AI pill',
    imgBadge: 'Read-Only Browse (?mode "r") · Click Any Device',
    footLeft: 'No mode switch needed to inspect or ask · Click "Edit in Virtuoso" only for manual layout edits',
    footRight: 'geGetSelSet → JSON in 2 ms',
    simPill: '<span class="rsp-dot"></span><span><strong>Selected:</strong> MNINP_A (nch_lvt, w=2u, l=1u)</span><span class="rsp-cta">Ask AI</span><span class="rsp-ghost">⇄ Schematic</span>',
    payloadLabel: 'vh daemon selection (allowed in both Browse & Edit modes)',
    cmd: 'vh daemon selection --json',
    json: `{
  "ok": true,
  "data": {
    "active": true,
    "lib": "vh_scratch_u3evxzn9",
    "cell": "fc_ota_20m",
    "view": "layout",
    "selection_count": 1,
    "items": [
      {
        "obj_type": "inst",
        "name": "MNINP_A",
        "cell": "nch_lvt",
        "orient": "R0",
        "bbox": [21.605, 11.56, 25.795, 14.51],
        "params": { "model": "nch_lvt", "l": "1u", "w": "2u", "fingers": "3" }
      }
    ]
  }
}`,
  },
  {
    id: 'crossprobe',
    num: '03 · 1:N Cross-Probe',
    tabTitle: 'Analog Cross-Probing',
    tabSub: 'Schematic ↔ Split Layout',
    badge: 'Analog-Aware 1:N Split Unit & OP Mapping',
    title: 'Map Hierarchical OP Rows, Schematic Devices & Split Cross-Quad Units',
    desc: 'Analog layouts split single schematic transistors into interdigitated or common-centroid fingers. vh inspect crossprobe strips Spectre hierarchy prefixes (XDUT.MNINP → MNINP), resolves 1:N layout units (MNINP_A + MNINP_B) and vhSchInst tags, and highlights both schematic and layout views simultaneously.',
    chips: [
      { text: 'XDUT.MNINP → MNINP_A + MNINP_B', green: true },
      { text: 'OP Table Click → Dual Highlight', green: false },
      { text: '28 ms OA Resolution', green: false },
    ],
    img: './assets/schematic_dark.png',
    imgAlt: 'Schematic to Layout 1:N Analog Cross-Probing',
    imgCaption: 'Schematic MNINP (nch_lvt, w=2u, nf=6) cross-probed to 2×2 Cross-Quad layout units MNINP_A & MNINP_B',
    imgBadge: '1:N Analog Mapping · Schematic ↔ Layout ↔ OP Table',
    footLeft: 'Supports exact match, _A/_B/.1 split suffixes, vhSchInst properties & net fanout',
    footRight: 'Synced dual-view highlight',
    simPill: '<span class="rsp-dot"></span><span><strong>Cross-Probe:</strong> SCH MNINP ⇄ LAY MNINP_A, MNINP_B</span><span class="rsp-ghost">View Layout</span>',
    payloadLabel: 'vh inspect crossprobe (strips XDUT. / I0. prefixes)',
    cmd: 'vh inspect crossprobe vh_scratch_u3evxzn9 fc_ota_20m --inst XDUT.MNINP',
    json: `{
  "ok": true,
  "data": {
    "query": {
      "input": "XDUT.MNINP",
      "normalized": "MNINP",
      "schematic_inst": {
        "name": "MNINP", "cell": "nch_lvt",
        "terminals": { "D": "X1", "G": "vinp", "S": "tail", "B": "gnd" },
        "params": { "l": "1u", "w": "2u", "wf": "12.0u", "fingers": "6" }
      },
      "layout_insts": [
        { "name": "MNINP_A", "bbox": [21.605, 11.56, 25.795, 14.51] },
        { "name": "MNINP_B", "bbox": [26.405, 4.76,  30.595, 7.71] }
      ],
      "connected_nets": ["X1", "gnd", "tail", "vinp"]
    }
  }
}`,
  },
  {
    id: 'region',
    num: '04 · Ask Region',
    tabTitle: 'Multimodal Region Box',
    tabSub: 'Exact ROI + 2× PNG Crop',
    badge: 'Spatial OA Query + High-DPI Local Visual Crop',
    title: 'Drag a Box on Any Layout, Schematic, or Live Canvas to Ask About a Local Area',
    desc: 'Every snap layout / snap schematic carries exact roi + plot_px sidecar metadata. Dragging a box simultaneously saves a high-DPI PNG crop for multimodal vision AND converts pixel bounds into exact OA microns to query overlapping instances, layers, and sibling-schematic nets.',
    chips: [
      { text: 'Exact roi + plot_px Transform', green: false },
      { text: 'Auto Sibling-Schematic Net Enrichment', green: true },
      { text: '.vh_cache/ High-DPI Crop PNG', green: false },
    ],
    img: './assets/layout_klayout.png',
    imgAlt: 'KLayout High-DPI Snapshot for Multimodal Region Query',
    imgCaption: 'Drag any ROI box on a KLayout or OA Schematic snap to send both exact OA objects and a high-DPI PNG crop',
    imgBadge: 'Drag-Box ROI · [21.0, 4.0, 31.0, 15.0] µm',
    footLeft: 'Works on KLayout layout snaps, OA schematic snaps & live noVNC canvas',
    footRight: '4 split units · 6 enriched nets · 14 layers',
    simPill: '<span class="rsp-dot"></span><span><strong>ROI [21, 4, 31, 15] µm:</strong> MNINP_A/B, MNINN_A/B · 6 nets</span><span class="rsp-cta">Ask AI</span>',
    payloadLabel: 'vh inspect region + local .vh_cache/review_crop_*.png',
    cmd: 'vh inspect region vh_scratch_u3evxzn9 fc_ota_20m layout --bbox 21,4,31,15',
    json: `{
  "ok": true,
  "data": {
    "bbox": [21.0, 4.0, 31.0, 15.0],
    "instances": [
      { "name": "MNINP_A", "sch_inst": "MNINP", "terminals": { "D": "X1", "G": "vinp", "S": "tail", "B": "gnd" } },
      { "name": "MNINP_B", "sch_inst": "MNINP", "terminals": { "D": "X1", "G": "vinp", "S": "tail", "B": "gnd" } },
      { "name": "MNINN_A", "sch_inst": "MNINN", "terminals": { "D": "X2", "G": "vinm", "S": "tail", "B": "gnd" } },
      { "name": "MNINN_B", "sch_inst": "MNINN", "terminals": { "D": "X2", "G": "vinm", "S": "tail", "B": "gnd" } }
    ],
    "nets": ["X2", "gnd", "vinm", "tail", "X1", "vinp"],
    "layers": ["M3", "M2", "M1", "VIA1", "VIA2", "PO", "OD", "CO", "NP", "VTL_N"]
  }
}`,
  },
  {
    id: 'waveform',
    num: '05 · Ask Waveform',
    tabTitle: 'Waveform Slice Q&A',
    tabSub: 'A/B Cursors + 2× Plot PNG',
    badge: 'Dual-Cursor / Zoom-Window Numerical Stats + Plot Crop',
    title: 'Place A/B Cursors on Bode or Transient Plots and Ask Why a Feature Happens',
    desc: 'Click directly inside the interactive Bode or transient oscilloscope to drop A/B cursors (or zoom into a settling ring), then click Ask Slice. Live Stage computes exact Δf/Δt, ΔdB/Δφ, min/max, peak-to-peak, and overshoot% alongside a 2× PNG snapshot for instant root-cause diagnosis.',
    chips: [
      { text: 'A/B Cursors & Zoom Window', green: false },
      { text: 'Exact ΔdB · Δφ · Overshoot% Stats', green: true },
      { text: '2× SVG→PNG Visual Evidence', green: false },
    ],
    img: './assets/bode_dark.png',
    imgAlt: 'Interactive AC Bode Plot with Waveform Slice Q&A',
    imgCaption: 'Interactive Bode & Transient Scope — A/B cursor slice stats + 2× PNG crop delivered straight to the Agent',
    imgBadge: 'Interactive Scope · A/B Cursor Slice Q&A',
    footLeft: 'One-click "Ask Slice" in both the scope toolbar and A/B cursor readout strip',
    footRight: 'Exact PSF numbers + visual curve',
    simPill: '<span class="rsp-dot"></span><span><strong>Slice:</strong> 31.6 kHz → 42.8 MHz · ΔdB=-60.0 dB · PM=68.5°</span><span class="rsp-cta">Ask Slice</span>',
    payloadLabel: 'Interactive Design Review — waveform slice payload',
    cmd: '# Live Stage Ask Slice → .vh_cache/review_crop_waveform.png + structured PSF stats',
    json: `{
  "mode": "waveform",
  "analysis": "ac.ac",
  "slice_source": "cursors_ab",
  "x_range_hz": [31580, 42834586.8],
  "traces": [
    {
      "signal": "out",
      "mag_start_db": 60.01,
      "mag_end_db": 0.0,
      "delta_db": -60.01,
      "phase_start_deg": -44.8,
      "phase_end_deg": -111.53,
      "delta_phase_deg": -66.73
    }
  ],
  "crop_png": ".vh_cache/review_crop_waveform_2x.png"
}`,
  },
];

const CLI_GROUPS = [
  {
    id: 'connect', badge: 'SSH / Local',
    title: 'vh connect — Bind Local, SSH, or VMware EDA Nodes',
    desc: 'Discovers Cadence IC618, Spectre, KLayout, and display backends once and persists reusable session profiles with zero hardcoded paths.',
    cmd: 'vh connect huawei-A100 --work-dir ~/chip --display gui',
    out: `{
  "ok": true,
  "data": {
    "profile": "default",
    "transport": "ssh",
    "virtuoso": "IC6.1.8-64b (Framework License OK)",
    "spectre": "18.1.0.421.isr9",
    "klayout": "0.29.x (pya native)",
    "display": "Xtigervnc :50 (1440x900)"
  }
}`,
  },
  {
    id: 'daemon', badge: 'Live Stage',
    title: 'vh daemon — Live Stage, Selection, Highlights & Human Control',
    desc: 'Manages the persistent Virtuoso/SKILL bridge, reads live GUI selection (geGetSelSet), draws non-destructive multi-color highlights synced to Live Stage, and toggles Read-Only Browse ⇄ Human Edit without restarting.',
    cmd: 'vh daemon highlight vh_scratch_u3evxzn9 fc_ota_20m layout --inst MNINP --color cyan --label "IN+ Quad" --cross-probe --zoom',
    out: `{
  "ok": true,
  "data": {
    "lib": "vh_scratch_u3evxzn9",
    "cell": "fc_ota_20m",
    "view": "layout",
    "matched": 2,
    "items": [
      { "kind": "inst", "target": "MNINP", "color": "cyan", "label": "IN+ Quad", "matched_names": ["MNINP_A", "MNINP_B"] }
    ],
    "counterpart": { "view": "schematic", "matched": 1 }
  }
}`,
  },
  {
    id: 'ws', badge: 'Sandbox',
    title: 'vh ws — Multi-Project Workspaces, Branches & Snapshots',
    desc: 'Every edit runs in an isolated Scratch OA library. Fork named projects, branch parallel topologies, diff cleanly, snapshot golden milestones, or commit selectively.',
    cmd: 'vh ws new fc_ota_20m --lib FC_OTA_20M --tech tsmcN65 && vh ws snapshot golden_v5',
    out: `{
  "ok": true,
  "data": {
    "project": "fc_ota_20m",
    "source": "FC_OTA_20M",
    "tech_lib": "tsmcN65",
    "workspace": "vh_scratch_u3evxzn9",
    "snapshot": { "id": "s006", "label": "golden_v5", "views": 4 }
  }
}`,
  },
  {
    id: 'edit', badge: 'OA Patch',
    title: 'vh edit — Atomic Schematic, Symbol & Layout Mutations',
    desc: 'Declarative JSON patches with automatic CDF callback verification, obstacle-avoiding orthogonal schematic routing, layout PCell placement, vias, pins, and undo safety.',
    cmd: 'vh edit patch @schematic_patch.json',
    out: `{
  "ok": true,
  "data": {
    "ops": [
      { "cell": "fc_ota_20m", "view": "schematic", "ops_applied": 94, "verified": true },
      { "cell": "fc_ota_20m", "view": "symbol", "created_symbol": true, "pins": 5 }
    ]
  }
}`,
  },
  {
    id: 'inspect', badge: 'Read-Only',
    title: 'vh inspect — OA Topology, 1:N Cross-Probe, Region ROI & Netlist Parity',
    desc: 'Inspect libraries, cell geometry, CDF values, spatial ROI boxes (inspect region), analog 1:N schematic↔layout maps (inspect crossprobe), offline PDK decks, and natively export & parity-check Spectre/SPICE netlists.',
    cmd: 'vh inspect crossprobe vh_scratch_u3evxzn9 fc_ota_20m --inst XDUT.MNINP',
    out: `{
  "ok": true,
  "data": {
    "query": {
      "input": "XDUT.MNINP",
      "normalized": "MNINP",
      "schematic_inst": { "name": "MNINP", "cell": "nch_lvt", "params": { "l": "1u", "w": "2u", "fingers": "6" } },
      "layout_insts": [
        { "name": "MNINP_A", "bbox": [21.605, 11.56, 25.795, 14.51] },
        { "name": "MNINP_B", "bbox": [26.405, 4.76,  30.595, 7.71] }
      ],
      "connected_nets": ["X1", "gnd", "tail", "vinp"]
    }
  }
}`,
  },
  {
    id: 'sim', badge: 'Spectre / MC',
    title: 'vh sim — Scorecard, PVT Sweeps, Monte Carlo & Verification',
    desc: 'Runs Spectre/OCEAN/Maestro jobs asynchronously, extracts edge-segmented 10–90% transient metrics, 18-MOS OP saturation audits, Monte Carlo Cpk, and DRC/LVS prechecks.',
    cmd: 'vh sim scorecard c50a11fb84bd --ac-signal out --tran-run f302830170c8 --tran-signal out',
    out: `{
  "ok": true,
  "data": {
    "metrics": {
      "av0_db": 63.017, "ugbw_hz": 42834586.8, "pm_deg": 68.47,
      "sr_pos_v_us": 26.319, "sr_neg_v_us": 28.06,
      "settling_1pct_s": 1.905e-08, "overshoot_pct": 3.36,
      "idd_a": 1.821e-04, "all_sat": true
    }
  }
}`,
  },
  {
    id: 'snap', badge: 'Visuals',
    title: 'vh snap — Publication-Grade Waveforms, Schematics & Layouts',
    desc: 'Renders crisp dark/light Bode & transient curves (PNG or interactive JSON), vector schematics, and KLayout GDS previews with optional DRC marker overlays.',
    cmd: 'vh snap wave c50a11fb84bd out --mode bode --theme dark',
    out: `{
  "ok": true,
  "data": {
    "mode": "bode", "theme": "dark",
    "markers": { "dc_db": 63.02, "f3db_khz": 31.58, "ugbw_mhz": 42.83, "pm_deg": 68.47 },
    "local_path": ".vh_cache/bode_dark.png"
  }
}`,
  },
  {
    id: 'eval', badge: 'SKILL REPL',
    title: 'vh eval — Guarded Live SKILL Escape Hatch',
    desc: 'Executes read-only or Scratch-scoped SKILL expressions directly inside the running Virtuoso process for deep PDK introspection and custom PCell probing.',
    cmd: "vh eval 'cdfGetBaseCellCDF(ddGetObj(\"tsmcN65\" \"nch\"))->simInfo->spectre->propMapping'",
    out: `{
  "ok": true,
  "data": {
    "value": [null, "m", "simM", "nf", "fingers", "w", "wf"]
  }
}`,
  },
  {
    id: 'api', badge: 'Docs Search',
    title: 'vh api — Offline Cadence SKILL & Tool Reference Lookup',
    desc: 'Searches local Cadence documentation indices and bundled bridge/SKILL API references so agents never hallucinate undocumented SKILL signatures.',
    cmd: 'vh api search dbCreateParamInstByMasterName',
    out: `{
  "ok": true,
  "data": {
    "matches": [
      { "fn": "dbCreateParamInstByMasterName", "sig": "(d_cv t_lib t_cell t_view t_name l_pt t_orient [x_num l_params])" }
    ]
  }
}`,
  },
];

/* ==========================================================================
   Helper Utilities
   ========================================================================== */
async function copyText(text, btn) {
  try {
    await navigator.clipboard.writeText(text);
    const orig = btn.textContent;
    btn.textContent = 'Copied ✓';
    btn.classList.add('copied');
    setTimeout(() => {
      btn.textContent = orig;
      btn.classList.remove('copied');
    }, 1700);
  } catch {
    // Fallback
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
  }
}

function openLightbox(src, caption) {
  const lb = document.getElementById('lightbox');
  const img = document.getElementById('lightboxImg');
  const cap = document.getElementById('lightboxCap');
  img.src = src;
  cap.textContent = caption || '';
  lb.classList.add('open');
}

/* ==========================================================================
   Main App Initialization
   ========================================================================== */
async function init() {
  // 1. Setup static interactive controls immediately (no waiting on JSON fetch)
  setupInstallBox();
  setupControlModeToggle();
  setupBranchWidget();
  setupPipelineWidget();
  setupDesignReviewWidget();
  setupCliExplorer();
  setupLightbox();
  setupBibtexCopy();

  // 2. Fetch real 65nm silicon showcase datasets in parallel
  const [manifest, waveforms, layoutData, netlistText] = await Promise.all([
    fetch('./data/showcase_manifest.json').then((r) => r.json()),
    fetch('./data/waveforms.json').then((r) => r.json()),
    fetch('./data/layout_layers.json').then((r) => r.json()),
    fetch('./data/fc_ota_20m.scs').then((r) => r.text()),
  ]);

  // 3. Hydrate Hero Live Stage + Full Showcase Dashboard
  setupHeroStage(layoutData, waveforms);
  setupShowcaseDashboard(manifest, waveforms, layoutData, netlistText);
}

function setupInstallBox() {
  const tabs = document.querySelectorAll('.install-tab');
  const cmdEl = document.getElementById('installCmdText');
  const symEl = document.getElementById('installPromptSym');
  const noteEl = document.getElementById('installNote');
  const copyBtn = document.getElementById('installCopyBtn');
  let activeKey = 'desktop';

  const render = (key) => {
    activeKey = key;
    const cfg = INSTALL_MODES[key];
    symEl.textContent = cfg.prompt;
    cmdEl.textContent = cfg.cmd;
    noteEl.textContent = cfg.note;
    tabs.forEach((b) => b.classList.toggle('active', b.dataset.install === key));
  };

  tabs.forEach((btn) => btn.addEventListener('click', () => render(btn.dataset.install)));
  copyBtn.addEventListener('click', () => copyText(INSTALL_MODES[activeKey].cmd, copyBtn));
  render('desktop');
}

function setupControlModeToggle() {
  const win = document.getElementById('heroStageWindow');
  const btn = document.getElementById('controlModeBtn');
  const label = document.getElementById('controlModeLabel');
  let human = false;
  btn.addEventListener('click', () => {
    human = !human;
    win.classList.toggle('human-mode', human);
    label.textContent = human ? 'HUMAN TAKEOVER · X11 LIVE' : 'AGENT RUNNING · SCRATCH SAFE';
  });
}

function setupHeroStage(layoutData, waveforms) {
  const heroLayoutCanvas = document.getElementById('heroLayoutCanvas');
  const heroCoordEl = document.getElementById('heroCoordReadout');
  const heroViewer = new LayoutViewer(heroLayoutCanvas, layoutData, {
    compact: true,
    initial3d: true,
    autoOrbit: true,
    explode: 0.80,
    onHover: (x, y) => {
      heroCoordEl.textContent = `X: ${x.toFixed(2)} µm · Y: ${y.toFixed(2)} µm`;
    },
  });

  // Hero 3D / 2D toggle button (starts in 3D Metal Stack mode!)
  const btn3d = document.getElementById('heroToggle3d');
  let is3d = true;
  btn3d.classList.add('active');
  btn3d.textContent = '3D Metal Stack ✓';
  heroCoordEl.textContent = '3D Live · Drag to orbit · Scroll to zoom';

  btn3d.addEventListener('click', () => {
    is3d = !is3d;
    heroViewer.setMode3D(is3d, { autoOrbit: is3d });
    btn3d.classList.toggle('active', is3d);
    btn3d.textContent = is3d ? '3D Metal Stack ✓' : '2D Planar (Switch 3D)';
    heroCoordEl.textContent = is3d ? '3D Live · Drag to orbit · Scroll to zoom' : '2D Planar · Drag to pan · Scroll to zoom';
  });

  document.getElementById('heroResetView').addEventListener('click', () => heroViewer.resetView());

  // Hero quick layer toggles
  document.querySelectorAll('[data-hero-layer]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const ids = btn.dataset.heroLayer.split(',');
      let on = false;
      ids.forEach((id) => { on = heroViewer.toggleLayer(id); });
      btn.classList.toggle('active', on);
    });
  });

  // Hero Scope (switchable Bode / Transient)
  const heroScopeReadout = document.getElementById('heroScopeReadout');
  let heroScopeMode = 'bode';
  let heroScopeInst = null;

  const mountHeroScope = (mode) => {
    heroScopeMode = mode;
    const current = document.getElementById('heroScopeCanvas');
    if (!current || !current.parentNode) return;
    const fresh = current.cloneNode(true);
    current.parentNode.replaceChild(fresh, current);
    const target = document.getElementById('heroScopeCanvas');
    if (mode === 'bode') {
      heroScopeReadout.textContent = 'Hover to measure · DC 63.02 dB · UGBW 42.83 MHz · PM 68.47°';
      heroScopeInst = new BodeScope(target, waveforms.ac_bode, (r) => {
        heroScopeReadout.textContent = r
          ? `${r.freq}  |  |H| = ${r.mag}  |  ∠H = ${r.phase}`
          : 'Hover to measure · DC 63.02 dB · UGBW 42.83 MHz · PM 68.47°';
      });
    } else {
      heroScopeReadout.textContent = 'Hover to measure · SR +26.3 / -28.1 V/µs · ts,1% 19.05 ns';
      heroScopeInst = new TranScope(target, waveforms.tran_step, waveforms.tran_edges, (r) => {
        heroScopeReadout.textContent = r
          ? `t = ${r.time}  |  vinp = ${r.vin}  |  out = ${r.vout}`
          : 'Hover to measure · SR +26.3 / -28.1 V/µs · ts,1% 19.05 ns';
      });
    }
    document.querySelectorAll('[data-hero-scope]').forEach((b) =>
      b.classList.toggle('active', b.dataset.heroScope === mode)
    );
  };

  document.querySelectorAll('[data-hero-scope]').forEach((btn) =>
    btn.addEventListener('click', () => mountHeroScope(btn.dataset.heroScope))
  );

  // Hero Schematic mode switch (Vector Dark vs Real IC618 GUI)
  const heroSchImg = document.getElementById('heroSchImg');
  document.querySelectorAll('[data-hero-sch]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const m = btn.dataset.heroSch;
      heroSchImg.src = m === 'dark' ? './assets/schematic_dark.png' : './assets/schematic_virtuoso_gui.png';
      heroSchImg.dataset.caption = m === 'dark'
        ? 'fc_ota_20m — Orthogonal-Routed OA Schematic (19 devices, 15 nets, 5 pins)'
        : 'Cadence Virtuoso IC618 Live Schematic Editor — fc_ota_20m';
      document.querySelectorAll('[data-hero-sch]').forEach((b) => b.classList.toggle('active', b === btn));
    });
  });

  // Hero Virtuoso GUI switch (AI Visual Grounding vs Clean Layout Canvas)
  const heroGuiImg = document.getElementById('heroGuiImg');
  const heroGuiBadge = document.getElementById('heroGuiBadge');
  document.querySelectorAll('[data-hero-gui]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const m = btn.dataset.heroGui;
      if (heroGuiImg) {
        heroGuiImg.src = m === 'grounding' ? './assets/virtuoso_visual_grounding.png' : './assets/layout_virtuoso_gui.png';
        heroGuiImg.dataset.caption = m === 'grounding'
          ? 'Live Cadence Virtuoso IC618 — Non-destructive multi-color geCreateHilightSet highlights (IN+ Quad cyan, IN- Quad amber, Tail A/B green)'
          : 'Live Cadence Virtuoso IC618 Layout Suite (1440×900 VNC stream) controlled via Virtuoso Harness';
      }
      if (heroGuiBadge) {
        heroGuiBadge.textContent = m === 'grounding'
          ? 'Real Cadence IC618 · Non-Destructive AI Visual Grounding'
          : 'Real Cadence Virtuoso IC618 · Live Xtigervnc Stream';
      }
      document.querySelectorAll('[data-hero-gui]').forEach((b) => b.classList.toggle('active', b === btn));
    });
  });

  // Hero Stage Top Tabs
  const stageTabs = document.querySelectorAll('.stage-tab');
  const stagePanels = document.querySelectorAll('.stage-panel');
  stageTabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      const key = tab.dataset.stageTab;
      stageTabs.forEach((t) => t.classList.toggle('active', t === tab));
      stagePanels.forEach((p) => p.classList.toggle('active', p.dataset.stagePanel === key));
      if (key === 'layout') {
        requestAnimationFrame(() => { heroViewer.resize(); heroViewer.render(); });
      } else if (key === 'scope') {
        requestAnimationFrame(() => {
          if (!heroScopeInst) mountHeroScope(heroScopeMode);
          else { heroScopeInst.resize(); heroScopeInst.render(); }
        });
      }
    });
  });
}

function setupShowcaseDashboard(manifest, waveforms, layoutData, netlistText) {
  // ---- Tab 1: Full GDS 2D / 3D Metal Stack Explorer (defaults to 3D!) ----
  const fullCanvas = document.getElementById('fullLayoutCanvas');
  const fullCoord = document.getElementById('fullCoordReadout');
  const yawSlider = document.getElementById('yawSlider');
  const fullViewer = new LayoutViewer(fullCanvas, layoutData, {
    compact: false,
    initial3d: true,
    autoOrbit: false,
    explode: 0.78,
    onHover: (x, y) => {
      fullCoord.textContent = `Cursor: (${x.toFixed(2)} µm, ${y.toFixed(2)} µm)`;
    },
    onYawChange: (yaw) => {
      if (yawSlider) yawSlider.value = Math.max(-1.55, Math.min(1.55, yaw)).toFixed(2);
    },
  });

  // Build individual layer toggle chips for all 12 real GDS layers
  const layerListEl = document.getElementById('fullLayerList');
  LAYER_META.slice().reverse().forEach((layer) => {
    const cnt = (layoutData.layers[layer.id] || []).length;
    if (!cnt) return;
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'layer-chip';
    chip.dataset.layerId = layer.id;
    chip.innerHTML = `<span class="layer-swatch" style="background:${layer.stroke}"></span><span>${layer.id}</span><span class="layer-count">${cnt}</span>`;
    chip.addEventListener('click', () => {
      const isOn = fullViewer.toggleLayer(layer.id);
      chip.classList.toggle('off', !isOn);
    });
    layerListEl.appendChild(chip);
  });

  const syncLayerChips = () => {
    layerListEl.querySelectorAll('.layer-chip').forEach((c) => {
      c.classList.toggle('off', !fullViewer.visible.has(c.dataset.layerId));
    });
  };

  // 2D / 3D Segmented buttons + Sliders
  const mode2dBtn = document.getElementById('btnMode2d');
  const mode3dBtn = document.getElementById('btnMode3d');
  const explodeSlider = document.getElementById('explodeSlider');
  const explodeVal = document.getElementById('explodeVal');

  mode2dBtn.addEventListener('click', () => {
    fullViewer.setMode3D(false);
    mode2dBtn.classList.add('active');
    mode3dBtn.classList.remove('active');
    fullCoord.textContent = '2D Planar · Drag to pan · Scroll to zoom';
  });
  mode3dBtn.addEventListener('click', () => {
    fullViewer.setMode3D(true);
    mode3dBtn.classList.add('active');
    mode2dBtn.classList.remove('active');
    fullCoord.textContent = '3D Metal Stack · Drag to orbit · Scroll to zoom';
  });

  explodeSlider.addEventListener('input', () => {
    const v = Number(explodeSlider.value);
    explodeVal.textContent = `${Math.round(v * 100)}%`;
    fullViewer.setExplode(v);
    if (fullViewer.targetMode3d < 0.5) {
      mode3dBtn.click();
    }
  });

  yawSlider.addEventListener('input', () => {
    fullViewer.setYaw(Number(yawSlider.value));
    if (fullViewer.targetMode3d < 0.5) {
      mode3dBtn.click();
    }
  });

  document.getElementById('btnAllLayers').addEventListener('click', () => {
    fullViewer.setAllLayers(true);
    syncLayerChips();
  });

  document.getElementById('btnMetalsOnly').addEventListener('click', () => {
    fullViewer.setAllLayers(false);
    ['M1', 'VIA1', 'M2', 'VIA2', 'M3'].forEach((id) => fullViewer.visible.add(id));
    fullViewer.render();
    syncLayerChips();
  });

  document.getElementById('btnFullReset').addEventListener('click', () => {
    fullViewer.resetView();
    yawSlider.value = '-0.58';
    explodeSlider.value = '0.72';
    explodeVal.textContent = '72%';
  });

  // ---- Tab 2: Interactive Bode + Transient + Monte Carlo ----
  let fullBode = null;
  let fullTran = null;
  const initFullScopes = () => {
    if (!fullBode) {
      const bodeReadout = document.getElementById('fullBodeReadout');
      fullBode = new BodeScope(document.getElementById('fullBodeCanvas'), waveforms.ac_bode, (r) => {
        bodeReadout.textContent = r ? `${r.freq} · ${r.mag} · ∠${r.phase}` : 'DC +63.02 dB · UGBW 42.83 MHz · PM 68.47°';
      });
    } else {
      fullBode.resize();
      fullBode.render();
    }
    if (!fullTran) {
      const tranReadout = document.getElementById('fullTranReadout');
      fullTran = new TranScope(document.getElementById('fullTranCanvas'), waveforms.tran_step, waveforms.tran_edges, (r) => {
        tranReadout.textContent = r ? `${r.time} · in ${r.vin} · out ${r.vout}` : '4 Edges · SR +26.32 / -28.06 V/µs · ts,1% 19.05 ns';
      });
    } else {
      fullTran.resize();
      fullTran.render();
    }
  };

  // Populate 4-edge 10-90% breakdown table
  const edgeBody = document.getElementById('tranEdgeTbody');
  edgeBody.innerHTML = manifest.tran_edges.map((e) => `
    <tr>
      <td>Edge #${e.index + 1}</td>
      <td><span class="status-pill ${e.direction === 'rising' ? 'pass' : 'warn'}">${e.direction.toUpperCase()}</span></td>
      <td>${e.v0_v.toFixed(4)} V → ${e.v1_v.toFixed(4)} V</td>
      <td>${(e.t_10_90_s * 1e9).toFixed(2)} ns</td>
      <td style="color:var(--m1);font-weight:600">${e.sr_10_90_v_us.toFixed(2)} V/µs</td>
      <td>${e.overshoot_pct.toFixed(2)}%</td>
      <td>${(e.settling_1pct_s * 1e9).toFixed(2)} ns</td>
    </tr>
  `).join('');

  // Populate Monte Carlo Stat Cards
  const mcOrder = ['ugbw_hz', 'av0_db', 'pm_deg', 'min_headroom_v'];
  const mcLabels = {
    ugbw_hz: 'Unity-Gain BW (GBW)',
    av0_db: 'DC Open-Loop Gain (Av0)',
    pm_deg: 'Phase Margin (PM)',
    min_headroom_v: 'Min Vds−Vdsat Headroom',
  };
  const mcMap = Object.fromEntries(manifest.monte_carlo_summary.stats.map((s) => [s.metric, s]));
  document.getElementById('mcCardsGrid').innerHTML = mcOrder.map((k) => {
    const s = mcMap[k];
    if (!s) return '';
    const badge = s.cpk ? `Cpk ${s.cpk.toFixed(2)}` : '50/50 SAT';
    const sub = s.target_fmt ? `${s.target_fmt} · 100% Yield` : `min ${s.min_fmt} · max ${s.max_fmt}`;
    return `
      <div class="mc-stat-card">
        <div class="mc-stat-head"><span>${mcLabels[k]}</span><span class="cpk-badge">${badge}</span></div>
        <div class="mc-stat-val">${s.mean_fmt} <span style="font-size:0.78rem;color:var(--text-2);font-weight:500">± ${s.std_fmt}</span></div>
        <div class="mc-stat-sub">3σ: ${s.three_sigma_fmt} · ${sub}</div>
      </div>
    `;
  }).join('');

  // ---- Tab 3: 15-Corner PVT Matrix ----
  const pvtBody = document.getElementById('pvtTbody');
  const renderPvt = (filterCorner = 'ALL') => {
    const rows = manifest.pvt_summary.matrix.filter((r) => filterCorner === 'ALL' || r.corner === filterCorner);
    pvtBody.innerHTML = rows.map((r) => {
      const pct = Math.min(100, Math.max(8, (r.min_headroom_mv / 130) * 100));
      return `
        <tr>
          <td style="font-weight:600;color:var(--text-0)">${r.corner}</td>
          <td>${r.temp_c > 0 ? '+' : ''}${r.temp_c} °C</td>
          <td style="color:${r.av0_db >= 60 ? 'var(--active)' : 'var(--poly)'};font-weight:600">${r.av0_db.toFixed(2)} dB</td>
          <td style="color:var(--m1);font-weight:600">${r.gbw_mhz.toFixed(2)} MHz</td>
          <td>${r.pm_deg.toFixed(2)}°</td>
          <td>${r.idd_ua.toFixed(1)} µA <span style="color:var(--text-3)">(${r.power_uw.toFixed(0)} µW)</span></td>
          <td>
            <div class="hdrm-bar-wrap">
              <div class="hdrm-track"><div class="hdrm-fill" style="width:${pct}%"></div></div>
              <span>+${r.min_headroom_mv.toFixed(1)} mV</span>
            </div>
          </td>
          <td><span class="status-pill pass">18/18 SAT</span></td>
          <td style="color:var(--text-2)">${(r.worst_inst || '').replace('XDUT.', '')}</td>
        </tr>
      `;
    }).join('');
  };
  renderPvt('ALL');
  document.querySelectorAll('[data-pvt-filter]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-pvt-filter]').forEach((b) => b.classList.toggle('active', b === btn));
      renderPvt(btn.dataset.pvtFilter);
    });
  });

  // ---- Tab 4: 18-MOSFET Operating Point Audit ----
  const opBody = document.getElementById('opTbody');
  const opSearch = document.getElementById('opSearchInput');
  const renderOp = (query = '') => {
    const q = query.trim().toLowerCase();
    const devs = manifest.nominal_devices_op
      .filter((d) => !q || d.inst.toLowerCase().includes(q))
      .sort((a, b) => a.headroom_v - b.headroom_v);
    opBody.innerHTML = devs.map((d) => {
      const hdrmMv = d.headroom_v * 1e3;
      const pct = Math.min(100, Math.max(8, (hdrmMv / 400) * 100));
      return `
        <tr>
          <td style="font-weight:600;color:var(--text-0)">${d.inst.replace('XDUT.', '')}</td>
          <td><span class="status-pill pass">${d.region_name.toUpperCase()}</span></td>
          <td>${(Math.abs(d.ids_a) * 1e6).toFixed(2)} µA</td>
          <td>${Math.abs(d.vds_v).toFixed(3)} V</td>
          <td>${Math.abs(d.vdsat_v).toFixed(3)} V</td>
          <td>
            <div class="hdrm-bar-wrap">
              <div class="hdrm-track"><div class="hdrm-fill" style="width:${pct}%"></div></div>
              <span style="color:var(--active)">+${hdrmMv.toFixed(1)} mV</span>
            </div>
          </td>
          <td>${d.gm_id.toFixed(1)} V⁻¹</td>
          <td style="color:var(--m1)">${d.gm_ro.toFixed(1)} V/V</td>
        </tr>
      `;
    }).join('');
  };
  renderOp('');
  opSearch.addEventListener('input', () => renderOp(opSearch.value));

  // ---- Tab 5: OA Netlist & Verification ----
  document.getElementById('oaNetlistCode').textContent = netlistText.trim();
  document.getElementById('copyNetlistBtn').addEventListener('click', (e) => copyText(netlistText.trim(), e.target));

  // ---- Dashboard Tab Switcher ----
  const dashTabs = document.querySelectorAll('.dash-tab');
  const dashPanels = document.querySelectorAll('.dash-panel');
  dashTabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      const key = tab.dataset.dashTab;
      dashTabs.forEach((t) => t.classList.toggle('active', t === tab));
      dashPanels.forEach((p) => p.classList.toggle('active', p.dataset.dashPanel === key));
      if (key === 'gds') {
        requestAnimationFrame(() => { fullViewer.resize(); fullViewer.render(); });
      } else if (key === 'scope') {
        requestAnimationFrame(() => initFullScopes());
      }
    });
  });
}

function setupBranchWidget() {
  const pills = document.querySelectorAll('[data-branch]');
  const out = document.getElementById('branchDiffBox');
  const render = (key) => {
    const b = BRANCH_DEMOS[key];
    out.innerHTML = `<div style="color:var(--m1);margin-bottom:6px">$ ${b.cmd}</div>` +
      b.lines.map((l) => `<div class="${l.cls}">${l.text}</div>`).join('');
    pills.forEach((p) => p.classList.toggle('active', p.dataset.branch === key));
  };
  pills.forEach((p) => p.addEventListener('click', () => render(p.dataset.branch)));
  render('multi_vt');
}

function setupPipelineWidget() {
  const stepsWrap = document.getElementById('pipelineSteps');
  const detailTitle = document.getElementById('pipeDetailTitle');
  const detailDesc = document.getElementById('pipeDetailDesc');
  const detailCode = document.getElementById('pipeDetailCode');

  stepsWrap.innerHTML = PIPELINE_STAGES.map((s, idx) => `
    <button type="button" class="pipe-node ${idx === 0 ? 'active' : ''}" data-pipe-idx="${idx}">
      <div class="pipe-num">STAGE ${s.num}</div>
      <div class="pipe-title">${s.title}</div>
      <div class="pipe-cmd">${s.cmd}</div>
    </button>
  `).join('');

  const select = (idx) => {
    const s = PIPELINE_STAGES[idx];
    detailTitle.textContent = `${s.num} · ${s.title}`;
    detailDesc.textContent = s.desc;
    detailCode.textContent = s.code;
    stepsWrap.querySelectorAll('.pipe-node').forEach((n, i) => n.classList.toggle('active', i === idx));
  };

  stepsWrap.querySelectorAll('.pipe-node').forEach((n) =>
    n.addEventListener('click', () => select(Number(n.dataset.pipeIdx)))
  );
  select(0);
}

function setupDesignReviewWidget() {
  const rail = document.getElementById('reviewModeRail');
  if (!rail) return;
  const badge = document.getElementById('reviewModeBadge');
  const title = document.getElementById('reviewModeTitle');
  const desc = document.getElementById('reviewModeDesc');
  const chips = document.getElementById('reviewModeChips');
  const img = document.getElementById('reviewVisualImg');
  const imgBadge = document.getElementById('reviewVisualBadge');
  const simPill = document.getElementById('reviewSimPill');
  const foot = document.getElementById('reviewVisualFoot');
  const payloadLabel = document.getElementById('reviewPayloadLabel');
  const cmdLine = document.getElementById('reviewCmdLine');
  const jsonPre = document.getElementById('reviewJsonPre');
  const copyBtn = document.getElementById('reviewCopyBtn');
  let curCmd = '';

  rail.innerHTML = REVIEW_MODES.map((m, idx) => `
    <button type="button" role="tab" class="review-mode-btn ${idx === 0 ? 'active' : ''}" data-review-idx="${idx}">
      <span class="rm-num">${m.num}</span>
      <strong>${m.tabTitle}</strong>
      <span class="rm-sub">${m.tabSub}</span>
    </button>
  `).join('');

  const select = (idx) => {
    const m = REVIEW_MODES[idx];
    if (!m) return;
    curCmd = m.cmd;
    badge.textContent = m.badge;
    title.textContent = m.title;
    desc.textContent = m.desc;
    chips.innerHTML = m.chips
      .map((c) => `<span class="review-head-chip ${c.green ? 'green' : ''}">${c.text}</span>`)
      .join('');
    img.src = m.img;
    img.alt = m.imgAlt;
    img.dataset.caption = m.imgCaption;
    imgBadge.textContent = m.imgBadge;
    if (m.simPill) {
      simPill.innerHTML = m.simPill;
      simPill.style.display = 'inline-flex';
    } else {
      simPill.style.display = 'none';
    }
    foot.innerHTML = `<span>${m.footLeft}</span><span>${m.footRight}</span>`;
    payloadLabel.textContent = m.payloadLabel;
    cmdLine.textContent = m.cmd.startsWith('#') ? m.cmd : `$ ${m.cmd}`;
    jsonPre.textContent = m.json;
    rail.querySelectorAll('.review-mode-btn').forEach((b, i) => b.classList.toggle('active', i === idx));
  };

  rail.querySelectorAll('.review-mode-btn').forEach((btn) =>
    btn.addEventListener('click', () => select(Number(btn.dataset.reviewIdx)))
  );
  if (copyBtn) {
    copyBtn.addEventListener('click', () => copyText(curCmd, copyBtn));
  }
  select(0);
}

function setupCliExplorer() {
  const rail = document.getElementById('cliRail');
  const title = document.getElementById('cliTitle');
  const desc = document.getElementById('cliDesc');
  const cmd = document.getElementById('cliCmd');
  const out = document.getElementById('cliOut');
  const copyBtn = document.getElementById('cliCopyBtn');
  let curCmd = '';

  rail.innerHTML = CLI_GROUPS.map((g, i) => `
    <button type="button" class="cli-group-btn ${i === 0 ? 'active' : ''}" data-cli-idx="${i}">
      <strong>vh ${g.id}</strong><span>${g.badge}</span>
    </button>
  `).join('');

  const select = (idx) => {
    const g = CLI_GROUPS[idx];
    curCmd = g.cmd;
    title.textContent = g.title;
    desc.textContent = g.desc;
    cmd.textContent = `$ ${g.cmd}`;
    out.textContent = g.out;
    rail.querySelectorAll('.cli-group-btn').forEach((b, i) => b.classList.toggle('active', i === idx));
  };

  rail.querySelectorAll('.cli-group-btn').forEach((b) =>
    b.addEventListener('click', () => select(Number(b.dataset.cliIdx)))
  );
  copyBtn.addEventListener('click', () => copyText(curCmd, copyBtn));
  select(5); // Default to `vh sim` to showcase live scorecard!
}

function setupLightbox() {
  const lb = document.getElementById('lightbox');
  lb.addEventListener('click', () => lb.classList.remove('open'));
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') lb.classList.remove('open');
  });
  document.querySelectorAll('[data-zoomable]').forEach((el) => {
    el.addEventListener('click', () => {
      const img = el.tagName === 'IMG' ? el : el.querySelector('img');
      if (img) openLightbox(img.src, img.dataset.caption || img.alt);
    });
  });
}

function setupBibtexCopy() {
  const btn = document.getElementById('copyBibtexBtn');
  const pre = document.getElementById('bibtexPre');
  if (btn && pre) {
    btn.addEventListener('click', () => copyText(pre.textContent.trim(), btn));
  }
}

init().catch((err) => {
  console.error('Virtuoso Harness homepage initialization failed:', err);
});
