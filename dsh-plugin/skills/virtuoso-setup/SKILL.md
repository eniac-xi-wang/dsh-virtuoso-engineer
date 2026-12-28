---
name: virtuoso-setup
description: Interactive, beginner-friendly onboarding and repair for Cadence Virtuoso Harness (vh). Automatically detects local Linux, remote SSH servers, or local Linux VMs, guides passwordless SSH setup when needed, probes and installs missing user-level runtime pieces (Python 3.11+, VNC/WM, vh runtime, optional Pillow/KLayout), discovers PDKs/cds.lib, and attaches Live Stage.
whenToUse: At session startup when vh is not yet connected, when a user asks to connect or set up Cadence (local, remote SSH, or local VM), or when connection/environment errors occur.
---

# Virtuoso Harness Guided Setup (Beginner-Friendly)

Use this skill to take a Cadence designer (who may know zero command-line or SSH administration) from a fresh machine to a verified, GUI-enabled Live Stage connection through **silent probing + short plain-language questions** (prefer `ask_user` multiple-choice over open-ended technical prompts).

## Core Rules

- **Silent check first, zero nagging if already ready**: Never interview the user if an active, healthy connection is already working.
- **Plain Cadence language**: Talk in terms of "your Cadence computer / remote server / local VM / project folder / PDK", never dump raw shell scripts, JSON, or `E_*` codes unless asked.
- **Strict security & consent**:
  - **NEVER** ask the user to paste an SSH password, sudo password, or private key into chat.
  - Always ask explicit user confirmation before installing packages, creating/editing `~/.ssh/config` or keys, syncing files to a remote host, or starting a Virtuoso daemon that checks out a license.
  - Never modify shared Cadence installations; prefer user-level directories (`~/.local/...`) and `vh` profiles.
  - Never use `curl | sh` or unapproved `sudo`.

---

## Phase 0: Silent Fast-Path Probe (Run First, Read-Only)

Before asking the user anything, silently inspect the local machine:

1. Check `which vh`, `vh daemon profiles`, and `vh daemon status` (bundled pure-Python `vh` is already on `PATH`).
2. Read-only scan `~/.ssh/config` (host aliases only — never print secrets or private keys) to see what servers are already configured.
3. **Fast-path**: If `vh daemon status` shows `ok: true` and `data.running: true`:
   - Call `virtuoso_bind_session(profile=...)` immediately so Live Stage attaches.
   - Run `vh daemon doctor` and `vh inspect libs` (read-only).
   - If `display_mode == "headless"`, ask once via `ask_user` whether they want to turn on the real-time Virtuoso GUI canvas (`--display gui --restart-display`) or stay in background mode.
   - Otherwise summarize the connected project & available PDKs in 3 short plain bullets and proceed straight to their circuit task!

---

## Phase 1: Topology Interview (Only When Not Connected)

If no active daemon is connected, use `ask_user` (multiple-choice, in the user's language) to ask **one simple question**:

- **Where is your Cadence Virtuoso installed?**
  1. Existing saved profile or discovered `~/.ssh/config` host(s) (list top matches directly as options when found!)
  2. Remote Linux server (company/lab EDA server via SSH)
  3. Local Linux Virtual Machine (VMware / VirtualBox / Parallels running Cadence on this computer)
  4. Right on this computer (local Linux workstation with Cadence installed)

Then gather only what cannot be auto-discovered:
- **For Local Linux**: ask which project directory contains `cds.lib` (or inspect current working directory / `~` read-only first and offer detected directories as choices).
- **For Remote SSH / Local VM**: if they did not pick an existing SSH alias, ask for the server/VM address (`user@host`, plus port if non-22 — for local VM users who don't know the IP, give a 1-sentence tip on checking their VM network IP or port-forward).

---

## Phase 2: Connectivity & Guided Passwordless SSH (Remote / Local VM)

Test non-interactive SSH silently:
`ssh -o BatchMode=yes -o ConnectTimeout=8 <target> 'printf ok'`

If it **succeeds**: move directly to Phase 3!

If it **fails with authentication / publickey / host-key verification**:
1. Check locally whether `~/.ssh/id_ed25519.pub` or `~/.ssh/id_rsa.pub` exists.
   - If no SSH key exists yet, explain in 1 plain sentence why a one-time key avoids typing passwords, ask approval, and create `~/.ssh/id_ed25519` (`ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519`) after confirmation.
2. **Never ask for their password in chat.** Instead, give them **one ready-to-copy command** tailored to their exact `user@host` (and `-p PORT` if needed) to run ONCE in their local terminal so they can type their own password directly in their terminal safely:
   - **macOS / Linux**: `ssh-copy-id -i ~/.ssh/id_ed25519.pub user@host`
   - **Windows PowerShell** (built-in OpenSSH has no `ssh-copy-id`):
     `type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh user@host "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"`
3. Ask approval to save a clean alias into `~/.ssh/config` (`%USERPROFILE%\.ssh\config` on Windows) so future sessions connect in 1 click:
   - On **macOS / Linux**: include `ControlMaster auto` and `ControlPersist 10m` for fast connection reuse.
   - On **Windows**: **do NOT add `ControlMaster` / `ControlPersist`** (unsupported by Windows OpenSSH); use `Host`, `HostName`, `User`, `IdentityFile`, and `ServerAliveInterval 60`.
   - For **VMware / VirtualBox VMs**: recommend **NAT** networking (keeps a stable VM IP even when switching Wi-Fi) and ensure `sshd` is running inside the Linux VM (`sudo systemctl enable --now sshd`).
4. Wait for the user to confirm ("好了 / done"), then re-verify `ssh -o BatchMode=yes <alias> 'printf ok'`.

If it **fails with unreachable / timeout / DNS**:
- Report plainly (e.g., VPN disconnected, VM powered off or SSH service not started inside VM, wrong IP/port) and ask them to verify before retrying.

---

## Phase 3: Target Environment Discovery & Consent-Gated Auto-Bootstrap

Once the target shell (local or SSH) is reachable, run **one concise read-only probe** on the target to check:
1. **Python 3.11+**: check `python3.12`, `python3.11`, `python3 --version` (note: older CentOS 7 / RHEL 7 Cadence VMs often ship with Python 2.7/3.6!).
2. **Cadence tools**: check `virtuoso`, `spectre`, `strmout`, `ocean` (also check common user wrapper paths / `CDSHOME` / `~/.bashrc` / `~/.cshrc` read-only without assuming site paths).
3. **Projects & PDKs**: locate `cds.lib` directories and available OA libraries / PDKs in the user's home or specified project path.
4. **Live GUI display stack**: check `Xtigervnc` (preferred) or `Xvfb` + `x11vnc`, plus `fluxbox` / `openbox`, `xauth`, and live `stdbuf -oL true`.
5. **Target `vh` runtime & version**: check whether `vh` / `virtuoso_harness` is installed on the target and matches the local bundled client version (`vh daemon profiles` -> `data.version`).
6. **Optional rendering & verification extras**: check `Pillow` (`PIL`), `klayout` (`klayout.db` / `klayout` CLI), and `calibre` / `pvs` / `pegasus`.

Present a **single clear summary** of what was found vs what is missing, and use `ask_user` to get confirmation before taking any install/sync action:
- **Missing Python 3.11+ (common on CentOS 7 VMs)**: offer to install a standalone user-level Python 3.12 under `~/.local` (no `sudo`) or ask if a module/conda Python 3.11+ already exists on the machine.
- **Missing or outdated target `vh` runtime**: offer to sync the exact matching pure-Python runtime from the plugin's bundled `../runtime/virtuoso_harness` (and `virtuoso_bridge` if needed) into a user-level directory on the target.
- **Missing VNC / window manager**: explain clearly that real-time Virtuoso watching & takeover needs `Xtigervnc` (or `Xvfb` + `x11vnc`) + `fluxbox`; offer user-level install if possible, or let the user choose background (headless) mode for simulation/waveforms right now.
- **Missing `Pillow` / `klayout` (never block setup!)**:
  - Offer user-level `Pillow` if missing on target (needed for static waveform PNGs).
  - For `klayout`: explain plainly that **Live Stage Virtuoso layout viewing and interactive Bode/waveforms work WITHOUT `klayout`**, and only offline GDS-to-PNG snapshots or KLayout `.drc/.lvs` need it; let the user pick via `ask_user` ("现在帮我装上 KLayout" vs "先跳过，直接开始画电路").
- **Multiple `cds.lib` / project directories found**: present them as `ask_user` choices so the user clicks their project without typing a path!

---

## Phase 4: Start Daemon, Bind Live Stage, & Friendly Handoff

1. Confirm with the user before starting Virtuoso (since it checks out a license), preferring `--display gui` whenever a display backend is available.
2. Connect & persist the profile via `virtuoso_bind_session(profile=..., host=..., work_dir=...)` (runs from the unsandboxed Host and immediately attaches the Session panel & Live Stage without restarting DSH).
3. Run read-only verification: `vh daemon status`, `vh daemon doctor`, and `vh inspect libs`.
4. Hand off in **3–4 short plain bullets** (in the user's language, zero CLI dumps):
   - Connected target & whether the real-time Virtuoso GUI canvas is live;
   - Available PDK / technology libraries and user design libraries;
   - Simulation / GDS / optional layout-DRC readiness;
   - Invite the user to state their circuit task (or pick a starter circuit).

Do not start design edits, create a draft copy, or run simulations as part of setup.
