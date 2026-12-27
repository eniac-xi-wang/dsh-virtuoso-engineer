---
name: virtuoso-setup
description: Set up, connect, or repair the Virtuoso Harness (vh) client and project daemon before design work. Use when vh is missing, a connection profile is not ready, or environment errors block a request.
whenToUse: Before design work when vh is missing, a profile or daemon is not ready, or an environment or connection error blocks a request.
---

# Virtuoso Harness setup

Use this skill to get the local vh client and a target Virtuoso Harness project to a verified, connected state. It works on the machine where the agent executes and, when the target is remote, on the host reachable through the user's existing SSH access. Inspect the current system rather than assuming an operating system, package manager, host name, or Cadence installation.

## Rules

- Use the shell and file tools the agent already has. Start with read-only checks. Ask before installing packages, changing shared configuration, or starting services that consume licenses.
- Never ask the user to paste an SSH password or private key into the conversation. Reuse the existing SSH config, agent, or project credentials. If authentication needs a human action, stop and name the action.
- Do not change a shared Cadence installation. Prefer user-level environments and vh profiles.
- Read the vh project's own README and run `vh --help` before choosing installation commands or flags. Do not invent flags or versions. Keep the local client and the target daemon on the same version.
- Do not run destructive commands or write into design libraries during setup. Setup ends at a verified read-only connection.

## 1. Find the current state

Inspect:

- the working directory, the operating environment, and whether the agent's shell is local or on another execution host;
- whether `vh` exists and what `vh --help` and its version report;
- which vh profiles or targets the user already uses, without printing secrets;
- when a target is named, whether the existing SSH configuration can reach it non-interactively;
- whether the target has vh installed, and whether the requested project directory exists and contains the site's `cds.lib`.

Ask the user only for what inspection cannot answer: the SSH alias or existing vh profile, the target project/work directory, a site-specific Cadence environment entry point, and approval for any installation that needs it.

## 2. Install or repair only what is missing

Use the runtime's documented installation path. If a vh source checkout is available locally, read its README and follow it; otherwise use the installation method the user provides. Install into a user-level environment. Do not use `curl | sh` or unapproved `sudo`. If network access, permissions, or package sources are unavailable, report the exact blocking prerequisite and the smallest manual action.

When vh is remote, install the same version on the target. Confirm the command works from the same shell and environment the agent will use, not only from an interactive login shell.

## 3. Connect and verify

Use the current CLI help to choose commands. A typical flow is:

1. Select or create a profile for the target, for example with `vh connect`, pointing at the directory on that host rather than the local working directory.
2. Start or select the project daemon on the target only after confirming the project directory and the site's Cadence environment. Follow the runtime's daemon documentation.
3. Verify with a status command and one read-only inspection. For the current vh CLI these are `vh daemon status` and `vh inspect libs`; confirm flags with `--help`.
4. Check that the reported work directory and workspace match the target. A read-only smoke test is enough at this stage.

If a command fails, stop at the first actionable error and report its code and message. Do not retry with invented flags. Distinguish between a missing client, an authentication failure, no license, the wrong project, and a daemon that is not running before suggesting the next step.

## 4. Hand off

Tell the user briefly what was verified and what remains unknown:

- vh location and version, if known;
- target SSH alias and/or vh profile;
- target work directory;
- Cadence environment checks and the read-only smoke result;
- anything that still needs a human action.

Do not start design edits, create a Scratch copy, or run simulations as part of setup.
