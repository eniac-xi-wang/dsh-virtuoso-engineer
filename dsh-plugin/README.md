# Virtuoso Harness for DeepSeek Harness (`@local/virtuoso-harness`)

A zero-CLI **DeepSeek Harness (DSH)** plugin that turns **Cadence Virtuoso** and **Spectre** into an interactive, real-time AI workspace for analog & mixed-signal IC designers.

For full project documentation and standalone CLI usage, see the root [README.md](../README.md).

## What This Plugin Adds

- **Virtuoso Engineer Preset** (`cordis.patch.yml`): Pairs DSH's native shell, filesystem, skill, goal, todo, and interactive `ask_user` tools with three scoped helpers (`virtuoso_bind_session`, `virtuoso_track_sim`, `virtuoso_stage_show`).
- **Three Runtime Skills** (`skills/`):
  - `virtuoso-harness`: Technical reference for all `vh` CLI command groups.
  - `virtuoso-workflow`: Designer-first collaboration contract (Scratch isolation, evidence-backed claims, background simulation tracking, and human-only GUI handoff).
  - `virtuoso-setup`: Interactive onboarding wizard for **Local Linux**, **Remote SSH Server**, or **Local VM** (probes SSH, display, Python, and PDKs without ever asking for passwords in chat).
- **Zero-Install Bundled `vh` Client** (`bin/vh`, `bin/vh.cmd`, `runtime/virtuoso_harness/`): Pure-Python stdlib CLI automatically appended to `PATH` (respecting any user-installed `vh` or `VH_BIN`).
- **Host Services** (`index.js`, `vh-client.js`, `ws-proxy.js`):
  - Authenticated RPC channel (`/virtuoso`) for environment switching, clean session detach, local bookmark removal, graceful remote daemon shutdown (license release), Library Manager browsing, Scratch diff/commit/discard, environment health checks, and interactive PSF waveform queries.
  - Authenticated WebSockets (`/ws/virtuoso-events`, `/ws/virtuoso-vnc`) proxying `vh`'s SSH display tunnel with a **Host-side RFB input gate** (pointer/keyboard/clipboard frames are hard-dropped whenever `control_mode !== 'human'`).
  - Automatic background simulation wakeup via `agent.followup()` (deduplicated per `run_id`, paused while a human holds control).
- **Cadence-Designer-First Client UI** (`client.js`, built from `client-src/`):
  - **Live Stage** as the 3rd full-width conversation view (`Chat | Trajectory | Live Stage`) plus an optional right-sidebar **Split Canvas** tab.
  - **Top-Left Environment Switcher**: Switch saved profiles, launch **Guided Setup with AI**, cleanly **Disconnect** (without silent reconnect), run **Health Check**, or **Stop Remote Virtuoso (Release License)** with 2-step confirmation.
  - **Real Cadence Live Canvas (`@novnc/novnc`)**: Seamless **Watch** ↔ **Take Over** without restarting Virtuoso, Cadence quick-action toolbar (`Check & Save`, `Fit (f)`, `Undo (u)`, `Library Manager`), and automatic **Save & Hand Back** on unsaved edits.
  - **Publication-Grade Interactive Wave Viewer**: Dual-panel Bode (Magnitude dB + Phase) and oscilloscope viewer with A/B delta cursors, drag-zoom, Log/Linear axes, Light/Dark themes, and 2x HiDPI PNG & CSV export.
  - **Visual Drawers**: Library Manager browser, Draft Copy (Scratch) diff/commit/discard modal, and Environment Health Check (`doctor`).

## Quick Start

1. **Install into DeepSeek Harness (`^0.4.0-rc.1`)** — open DeepSeek Harness Desktop, start any chat, and send:

   ```text
   Install the local plugin bundle at /path/to/virtuoso-harness/dsh-plugin into my desktop profile.
   ```

   *(CLI alternative after fully quitting Desktop: `dsh plugin --profile desktop add "link:$(pwd)/dsh-plugin"`; remove with `dsh plugin --profile desktop remove @local/virtuoso-harness`.)*
2. Start a new conversation and pick the **Virtuoso Engineer** preset.
3. Open **Live Stage** (`实时画布`) and click **Guided Setup with AI** (`让 AI 一步步带我连好`).

## Development & Rebuild

```bash
# 1. Sync root SKILL.md, references/, and src/virtuoso_harness/ into dsh-plugin/
./scripts/sync_dsh_skills.sh

# 2. Rebuild the self-contained client bundle (esbuild + @novnc/novnc)
VH_BUILD_TOOLS=/path/to/build-tools node scripts/build_dsh_client.mjs
```

> `VH_BUILD_TOOLS` defaults to `/tmp/vh-build-tools` and only needs `esbuild` and `@novnc/novnc` installed (`npm install esbuild @novnc/novnc`). React stays external and is provided by DSH at runtime.
