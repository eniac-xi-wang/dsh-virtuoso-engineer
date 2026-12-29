<div align="center">

<a href="#quick-start">
  <img src="docs/assets/teaser.jpg" alt="Virtuoso Harness — AI-Native Runtime & Live Stage for Cadence Virtuoso" width="100%" />
</a>

<br />

# Virtuoso Harness

**AI-Native Runtime, CLI & Real-Time Live Stage for Cadence Virtuoso & Spectre**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![DeepSeek Harness](https://img.shields.io/badge/DeepSeek%20Harness-0.4.0--rc.1-2563EB?style=flat-square)](dsh-plugin/)
[![Cadence Virtuoso](https://img.shields.io/badge/Cadence-Virtuoso%20%2F%20Spectre%20%2F%20OA-10B981?style=flat-square)](#architecture)
[![License: MIT](https://img.shields.io/badge/License-MIT-D97706?style=flat-square)](LICENSE)

<p>
  <a href="#quick-start"><b>Quick Start</b></a> &nbsp;&middot;&nbsp;
  <a href="#option-1-zero-cli-desktop-studio-recommended">Desktop Studio</a> &nbsp;&middot;&nbsp;
  <a href="#option-2-standalone-cli--any-coding-agent">CLI &amp; Agent Skills</a> &nbsp;&middot;&nbsp;
  <a href="#key-capabilities">Capabilities</a> &nbsp;&middot;&nbsp;
  <a href="#architecture">Architecture</a> &nbsp;&middot;&nbsp;
  <a href="#repository-layout">Repo Layout</a>
</p>

</div>

---

**Virtuoso Harness** bridges coding agents and analog/mixed-signal IC designers directly to real **Cadence Virtuoso** (OpenAccess), **Spectre / OCEAN**, and **KLayout** workflows — locally or over SSH. Watch AI draw schematics and layouts live on a real Virtuoso canvas, inspect publication-grade interactive Bode plots and waveforms, and take over with mouse and keyboard in one click without restarting Virtuoso.

---

<a id="quick-start"></a>
## ⚡ Quick Start

Choose the workflow that fits you best:

- **Circuit Designer / Zero-CLI GUI** → Start with **[Option 1: DeepSeek Harness Desktop Studio](#option-1-zero-cli-desktop-studio-recommended)** (bundled runtime, no manual terminal setup).
- **Power User / Scripted & Multi-Agent** → Start with **[Option 2: Standalone `vh` CLI & Agent Skill](#option-2-standalone-cli--any-coding-agent)**.

---

### Option 1: Zero-CLI Desktop Studio (Recommended)

> **Works with Local Linux, Remote SSH Workstations, or Local VMs.** The plugin bundles a pure-Python `vh` runtime (`dsh-plugin/bin/vh` & `vh.cmd`) so you do not need to pre-install CLI tools on your laptop.

#### 1. Install the Plugin into DeepSeek Harness (`0.4.0-rc.1+`)

1. Download or clone this repository to your computer (e.g., `/path/to/dsh-virtuoso-engineer` or `C:\dsh-virtuoso-engineer`).
2. Open **DeepSeek Harness Desktop** (macOS, Linux, or Windows), start any chat, and paste this one sentence to its built-in assistant:

   ```text
   Install the local plugin bundle at /path/to/dsh-virtuoso-engineer/dsh-plugin into my desktop profile.
   ```

   *(Replace `/path/to/dsh-virtuoso-engineer` with the actual folder path. DeepSeek Harness's built-in Plugin Manager installs and enables `@local/virtuoso-harness` in place — no terminal or app restart needed.)*

3. Start a new conversation and switch the top-left preset selector to **Virtuoso Engineer**.

<details>
<summary><b>Prefer installing or uninstalling via CLI instead?</b></summary>

Open DeepSeek Harness Desktop once to initialize your `desktop` profile, **fully quit** the app, and run from the repository root:

```bash
# Install (if `dsh` is on PATH):
dsh plugin --profile desktop add "link:$(pwd)/dsh-plugin"

# macOS Desktop app (if `dsh` is not on PATH yet):
"/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh" \
  plugin --profile desktop add "link:$(pwd)/dsh-plugin"

# Uninstall later:
dsh plugin --profile desktop remove @local/virtuoso-harness
```

*(For `web` or `tui` profiles, replace `desktop` with `web` or `tui`.)*

</details>

#### 2. Connect with One Click (No SSH Commands Required)
1. Switch to the **Live Stage** tab (3rd view next to *Chat* & *Trajectory*).
2. Click the primary button **✨ Guided Setup with AI**.
3. Answer 2–3 plain-language choices (*Local Linux*, *Remote SSH Server*, or *Local VM*). The agent silently probes SSH, Python 3.11+, VNC/window manager, and `cds.lib` / PDKs, starts Virtuoso in GUI mode, and streams the live canvas — **never asking for your password in chat**.

> Already know your SSH host & project path? Expand **`▸ I know the server & directory — connect manually`** at the bottom of the welcome card to connect directly (auto-discovers aliases from `~/.ssh/config`).

#### 3. Try Your First Design Prompt
Paste any of these into the chat box (or click a starter card on the empty stage):

| Goal | Example Prompt |
| :--- | :--- |
| **Explore your PDK & libraries** | *"List the mounted PDKs and existing libraries in this project, explain them briefly, and open a schematic in Live Stage."* |
| **Analog filter + Bode plot** | *"Build a 10 MHz RC low-pass filter schematic, run a Spectre AC sweep from 100 kHz to 1 GHz, push the interactive Bode plot to Live Stage, and report the exact -3 dB frequency and phase."* |
| **Full-chain CMOS inverter** | *"Using our available MOS PDK, design a CMOS inverter: create the schematic, verify DC VTC and transient delay with Spectre, generate the layout, and show it live on canvas."* |

#### 4. Switch, Disconnect, or Release Cadence Licenses Anytime
Use the **top-left Environment Switcher** (`● default ▾`) in Live Stage at any time to:
- Switch between saved project environments or remove stale local bookmarks (remote files are never touched).
- Start **✨ Connect New Environment (Guided by AI)** for another server or VM.
- **Disconnect** cleanly (drops the VNC stream & polling; never silently reconnects).
- Run **Health Check** (`Virtuoso`, `Spectre`, `strmout`, `VNC`, `KLayout`, `DRC/LVS/PEX`).
- **Stop Remote Virtuoso (Release License)** with explicit 2-step confirmation.

---

### Option 2: Standalone CLI & Any Coding Agent

#### 1. Install `vh` (Python 3.11+)
Use [`uv`](https://docs.astral.sh/uv/) on the target EDA machine (and on the client machine if connecting over SSH; keep the same version on both sides):

```bash
git clone https://github.com/eniac-xi-wang/dsh-virtuoso-engineer.git
cd dsh-virtuoso-engineer

uv venv .venv
source .venv/bin/activate
uv pip install -e '.[snap]'   # includes KLayout + Pillow for layout & waveform PNGs
```

<details>
<summary><b>Using standard <code>pip</code> or minimal remote install?</b></summary>

`site-packages/` vendors [`virtuoso-bridge-lite 1.1.3`](site-packages/) (MIT), so no extra clone is needed:

```bash
# Standard pip with vendored bridge
python -m pip install ./site-packages -e '.[snap]'

# Minimal headless server install (if KLayout is unavailable on older EDA Linux)
uv pip install -e .
uv pip install 'Pillow>=10.1'   # optional: server-side waveform PNG rendering
```

</details>

#### 2. Start the Daemon & Connect

**On the EDA machine** (where `cds.lib`, Cadence tools, and licenses are configured):

```bash
cd /path/to/your/cadence/project

# Start with live GUI display (TigerVNC + Fluxbox) — omit --display gui for headless mode
vh daemon start --work-dir "$PWD" --display gui

# Verify connection & libraries
vh daemon status --human
vh inspect libs --human
```

**From your laptop over SSH** (after the daemon is running on the EDA workstation):

```bash
vh connect <ssh-host-alias> --work-dir /abs/path/to/your/cadence/project
vh daemon status --human
```

> Switch between multiple projects with `--profile <name>`. Every command returns machine-parseable single-line JSON by default; add `--human` for compact terminal output. Run `vh daemon stop` when finished to release the Cadence license.

#### 3. First 60 Seconds: Inspect, Edit Safely, Simulate & Plot

```bash
# 1. Inspect OpenAccess cells, connectivity, and geometry
vh inspect cell MY_LIB my_amp schematic
vh inspect cell MY_LIB my_amp layout --geo

# 2. Fork a Scratch workspace & checkpoint competing topologies (source stays read-only)
vh ws fork MY_LIB
vh edit set-param MY_LIB my_amp schematic M1 w=2u
vh ws snapshot miller-comp --note "UGBW=85MHz, PM=64deg"
vh ws restore base          # jump back to clean baseline without losing miller-comp
vh ws snapshots --human
vh ws diff --human

# 3. Queue an async Spectre / OCEAN simulation and query PSF results
vh sim run tb_ac.scs
vh sim status <RUN_ID> --human
vh sim list <RUN_ID> --analysis dcOp.dc --match 'M1:*' --limit 12
vh sim query <RUN_ID> 'min(out),max(out)'
vh sim eval <RUN_ID> 'op("dcOp.dc")["M1"]["gm"]'

# 4. Generate publication-grade Bode / transient & layout snapshots (.vh_cache/)
vh snap wave <RUN_ID> out --mode bode --theme light
vh snap wave <RUN_ID> in,out --window 0,100ns --overlay
vh snap layout MY_LIB my_amp layout --roi=-1,0,20,12 --drc-report cal.drc.results

# 5. Commit verified changes back to the formal library (or rollback)
vh ws commit   # or: vh ws rollback
```

#### 4. Use with Any Coding Agent (Skill Deployment)
Copy [`SKILL.md`](SKILL.md) together with the entire [`references/`](references/) folder into your agent's skill directory:

```bash
mkdir -p .agents/skills/virtuoso-harness
cp SKILL.md .agents/skills/virtuoso-harness/
cp -R references .agents/skills/virtuoso-harness/
```

Agents load `SKILL.md` by default and consult focused topic references ([`connection.md`](references/connection.md), [`oa.md`](references/oa.md), [`simulation.md`](references/simulation.md), [`psf.md`](references/psf.md), [`snapshots.md`](references/snapshots.md), [`layout-and-verify.md`](references/layout-and-verify.md), [`eval.md`](references/eval.md)) on demand.

---

<a id="key-capabilities"></a>
## ✨ Key Capabilities

| Feature | What It Gives You |
| :--- | :--- |
| **Live Virtuoso Canvas + 1-Click Take Over** | Real-time RFB stream over SSH (`@novnc/novnc`) with a **Host-side input gate** in Watch mode. Click **Take Over** to edit directly with mouse/keyboard (daemon locks out agent writes with `E_LOCK`), use quick Cadence actions (`Check & Save`, `Fit (f)`, `Undo (u)`, `Library Manager`), and **Save & Hand Back** without restarting Virtuoso. |
| **Scratch-First OpenAccess Safety + Checkpoints** | Every schematic/layout mutation runs inside an isolated OA Scratch library (`vh ws fork`). Save named multi-step checkpoints (`vh ws snapshot` / `vh ws restore`) for non-destructive topology exploration, inspect structured diffs visually or via `vh ws diff`, then explicitly **Commit** or **Discard** — formal libraries are never silently modified. |
| **Interactive Bode & Waveform Viewer** | Auto-detects AC complex sweeps (stacked Magnitude dB + Phase deg with `-3 dB` / UGBW / PM markers) vs. transient waveforms, with A/B delta cursors, drag-zoom, Log/Linear axes, `--compare` pre/post-layout overlays, Light/Dark themes, and 2x HiDPI PNG & CSV export. |
| **Built-In Library Browser & Doctor** | Browse categorized libraries (*Active Draft*, *Design*, *PDK*, *Built-in*) and focus any schematic/layout view in Virtuoso with one click. Run `doctor` anytime to verify Virtuoso, Spectre, `strmout`, VNC, Fluxbox, Pillow, KLayout, and DRC/LVS/PEX. |
| **Async Simulations & Python PSF Eval** | Spectre, OCEAN, and DRC/LVS/PEX jobs run asynchronously with live status badges and automatic agent follow-up on completion (paused while a human holds control). Run arbitrary Python measurements directly inside the job directory via `vh sim eval`. |
| **Auto Fallback Layout Rendering** | Streams GDS via `strmout` and renders multi-layer layout PNGs with optional DRC violation boxes (`--render-side auto` prefers remote KLayout and seamlessly falls back to local rendering if remote KLayout is absent). |

---

<a id="architecture"></a>
## 🏗️ Architecture

```mermaid
flowchart LR
  subgraph Desktop["Local Desktop (macOS / Linux / Windows)"]
    UI["DeepSeek Harness UI<br/>Live Stage · Wave Viewer · Env Switcher"]
    Host["DSH Host Plugin<br/>RPC /virtuoso · RFB Input Gate · Sim Follow-up"]
    CLI["Bundled vh CLI<br/>(Pure-Python Stdlib)"]
    UI <-->|RPC + WebSockets| Host
    Host --> CLI
  end

  subgraph Target["EDA Workstation / Local Linux / VM"]
    Daemon["vh Daemon<br/>OA Scratch Guard · Job Queue · Event Bus"]
    Bridge["RAMIC Bridge<br/>(virtuoso-bridge-lite)"]
    Virtuoso["Cadence Virtuoso<br/>OpenAccess + SKILL"]
    Display["TigerVNC + Fluxbox<br/>Live Fullscreen GUI"]
    Sim["Spectre / OCEAN<br/>PSF + DRC / LVS / PEX"]
    KLayout["strmout + KLayout<br/>Multi-Layer GDS Snap"]

    Daemon <--> Bridge <--> Virtuoso
    Virtuoso --- Display
    Daemon --> Sim
    Daemon --> KLayout
  end

  CLI <-->|Unix Socket or SSH Tunnel| Daemon
  Host <-.->|SSH Display Tunnel| Display
```

---

## 🔧 Configuration & Recording

- **Tool Path Overrides**: The daemon discovers Cadence binaries on `PATH` by default. Override explicitly before `vh daemon start` if needed:
  `VH_VIRTUOSO`, `VH_SPECTRE`, `VH_OCEAN`, `VH_PSF`, `VH_STRMOUT`, `VH_LAYER_MAP`, `VH_LYP`.
- **Standalone Spectre**: Running Spectre simulations does **not** require launching Virtuoso.
- **Deterministic SKILL Recording**: Start with `vh daemon start --record DIR` to capture real sanitized SKILL bridge inputs/outputs in `DIR/skill.jsonl` for reproducible regression testing.

---

<a id="repository-layout"></a>
## 📂 Repository Layout

```text
virtuoso-harness/
├── src/virtuoso_harness/      # Core Python package (`vh` CLI, daemon, OA driver, PSF, display, snaps)
├── dsh-plugin/                # Self-contained DeepSeek Harness plugin (@local/virtuoso-harness)
│   ├── bin/                   # Zero-install launchers (vh, vh.cmd)
│   ├── client-src/            # React Live Stage, interactive Bode viewer, drawers, i18n, CSS
│   ├── client.js              # Pre-built self-contained client bundle (includes @novnc/novnc)
│   ├── runtime/               # Synced pure-Python runtime copy for zero-install execution
│   ├── skills/                # virtuoso-harness, virtuoso-workflow, virtuoso-setup
│   └── cordis.patch.yml       # Virtuoso Engineer preset & tool scoping
├── site-packages/             # Vendored virtuoso-bridge-lite 1.1.3 (MIT)
├── references/                # Modular Agent Skill reference manuals
├── scripts/
│   ├── sync_dsh_skills.sh     # Sync SKILL.md, references/, and src/ into dsh-plugin/
│   └── build_dsh_client.mjs   # Rebuild dsh-plugin/client.js via esbuild
├── docs/
│   ├── assets/teaser.jpg      # README hero teaser
│   └── *.md                   # Architecture plans & E2E verification reports
├── SKILL.md                   # Master Agent Skill definition
└── pyproject.toml             # Python packaging & ruff lint configuration
```

### Developer Commands

```bash
# Sync root SKILL.md, references/, and Python runtime into dsh-plugin/
./scripts/sync_dsh_skills.sh

# Rebuild the self-contained DSH client bundle (requires esbuild & @novnc/novnc)
VH_BUILD_TOOLS=/path/to/build-tools node scripts/build_dsh_client.mjs
```

---

## 🙏 Credits & License

- Licensed under the [MIT License](LICENSE).
- Bundles [`virtuoso-bridge-lite 1.1.3`](https://github.com/Arcadia-1/virtuoso-bridge-lite) under [`site-packages/`](site-packages/) ([MIT License](site-packages/LICENSE)).
- Interactive live display powered by [`@novnc/novnc`](https://github.com/novnc/noVNC) bundled inside `dsh-plugin/client.js`.
