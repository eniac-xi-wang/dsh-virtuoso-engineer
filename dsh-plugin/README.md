# Virtuoso Harness for DeepSeek Harness

This bundle adds the Virtuoso Harness skill family and a **Virtuoso Engineer** agent preset to DeepSeek Harness (DSH). It helps an agent use an existing `vh` installation for headless Cadence Virtuoso, Spectre, and OCEAN work: inspect OA designs, edit a Scratch copy, run simulations, measure PSF results, and return local snapshots.

The bundle does not contain the `vh` runtime, Cadence, a browser EDA editor, or a live GUI/VNC view. The preset composes DSH's shipped shell, filesystem, skill, goal, and todo tools; the agent still acts under DSH's normal permissions and approvals.

## What it adds

- `virtuoso-harness`: the technical skill for the seven `vh` command groups and its references.
- `virtuoso-workflow`: the collaboration contract for planning, evidence, Scratch safety, decision gates, and the human-only GUI boundary.
- `virtuoso-setup`: guidance for an agent to inspect and set up the vh client, connection profile, and project daemon with existing credentials and approvals.
- The **Virtuoso Engineer** agent preset.

No MCP server, editor control, or VNC endpoint is registered by this version.

## Install

Install this directory as a DSH bundle using **Plugins** > **Add plugin**, or install the absolute directory with the plugin manager. The package targets DSH `0.4.0-rc.1`.

The plugin does not bundle a `vh` client. Ask a session to use the `virtuoso-setup` skill when `vh` is missing, not connected, or cannot reach the project. That skill uses the agent's normal shell, existing SSH configuration, and DSH approvals.

## Use

Open a new session, choose **Virtuoso Engineer** in the preset picker, and state the design goal and target project. Invoking `/virtuoso-harness` in the composer loads the technical skill directly.

The agent still needs to know which host and project to use. Tell it, for example, the SSH alias or existing vh profile and the design work directory. The setup skill covers the onboarding steps and asks before privileges or shared configuration are changed.

## Skill sources

The `virtuoso-harness` skill and its references are copied from the repository root by `scripts/sync_dsh_skills.sh`. Edit the root `SKILL.md` and `references/` first, then run that script. The setup and workflow skills live in this package and are the DSH-specific collaboration contract.

## Limits

- This version adds skills and an agent preset only; it has no custom tool, client UI, display stream, or mode switch.
- Environment installation is driven by the agent through the setup skill and DSH's tools. It cannot bypass missing SSH credentials, site policy, or system permissions.
- The agent is explicitly instructed not to view or operate the Cadence GUI. Human takeover arrives in a later milestone.
