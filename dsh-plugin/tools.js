/**
 * Shared registration for the three thin Virtuoso Harness tools (M2 + M5):
 * - virtuoso_bind_session: attaches an active vh profile to the current DSH session.
 * - virtuoso_track_sim: binds an async vh sim run_id to this DSH session for background completion wakeup.
 * - virtuoso_stage_show: pushes a verified local .vh_cache/*.png snapshot onto the right-sidebar Live Stage.
 *
 * Mounted inside the Virtuoso Engineer preset so Standard sessions stay clean.
 * Strictly minimal: no per-command CLI wrappers and no GUI input tools.
 */

import { isAbsolute, resolve } from 'node:path';
import { getActiveHostService } from './vh-client.js';

async function resolveExecCwd(ctx, exec) {
  const wd = ctx.get?.('workingDirectory');
  if (wd && exec.agent) {
    try {
      return await wd.ensure(exec.agent, exec.signal);
    } catch {
      try {
        return wd.get(exec.agent.session);
      } catch {
        // ignore
      }
    }
  }
  return exec.agent?.session?.header?.cwd || process.cwd();
}

export function registerVirtuosoTools(ctx) {
  const disposers = [];

  disposers.push(
    ctx.tools.register({
      name: 'virtuoso_bind_session',
      description:
        'Connect (optional) and bind a vh connection profile to this DSH session so the Session panel and ' +
        'Virtuoso Live Stage immediately attach without restarting DSH. Pass `host` and `work_dir` to run ' +
        '`vh connect` from the unsandboxed DSH Host and persist the profile cleanly even when the shell sandbox blocks ~/.local/state/vh.',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          profile: {
            type: 'string',
            description: 'The vh profile name to connect/attach to this session (e.g. "default" or "lab").',
          },
          host: {
            type: 'string',
            description: 'Optional SSH host alias (or "local"). When provided, Host runs `vh connect` first.',
          },
          work_dir: {
            type: 'string',
            description: 'Optional target project work directory on `host` (used together with `host`).',
          },
          project: {
            type: 'string',
            description: 'Optional named project workspace inside this environment to hot-switch to (`vh ws use`).',
          },
        },
        required: ['profile'],
      },
      output: {
        schema: {
          type: 'object',
          additionalProperties: false,
          properties: {
            bound: { type: 'boolean' },
            profile: { type: 'string' },
            running: { type: 'boolean' },
            display_mode: { type: 'string' },
            daemon_outdated: { type: 'boolean' },
          },
          required: ['bound', 'profile', 'running', 'display_mode', 'daemon_outdated'],
        },
        render: (_args, value) => [
          {
            type: 'text',
            text:
              `Bound Virtuoso Live Stage to profile "${value.profile}" ` +
              `(running=${value.running}, display=${value.display_mode}` +
              (value.daemon_outdated ? ', remote daemon outdated: upgrade remote vh for jobs/events/GUI' : '') +
              ').',
          },
        ],
      },
      async execute(args, exec) {
        const service = getActiveHostService();
        const sessionId = exec.agent?.session?.id;
        if (!service || !sessionId) {
          return {
            bound: false,
            profile: String(args.profile || 'default'),
            running: false,
            display_mode: 'unknown',
            daemon_outdated: false,
          };
        }
        const cwd = await resolveExecCwd(ctx, exec);
        service.setSessionCwd(sessionId, cwd);
        const snap = args.host
          ? await service.connectTarget(sessionId, {
              host: args.host,
              workDir: args.work_dir || '',
              profile: args.profile,
            })
          : await service.bindSession(sessionId, {
              profile: args.profile,
              cwd,
              project: args.project,
            });
        return {
          bound: true,
          profile: snap.profile,
          running: Boolean(snap.status?.running),
          display_mode: snap.status?.display_mode || 'headless',
          daemon_outdated: Boolean(snap.daemonOutdated),
        };
      },
    }),
  );

  disposers.push(
    ctx.tools.register({
      name: 'virtuoso_track_sim',
      description:
        'Register an asynchronous vh simulation run_id with this DSH session so the Host plugin ' +
        'reports its progress in the Session panel and wakes this session automatically when it finishes ' +
        '(suppressed while a human controls the Virtuoso GUI). Call right after `vh sim run`.',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          run_id: {
            type: 'string',
            description: '12-character hex run_id returned by `vh sim run`.',
          },
          profile: {
            type: 'string',
            description: 'Optional vh profile name (defaults to the session selected profile).',
          },
          input_name: {
            type: 'string',
            description: 'Optional netlist or OCEAN filename for display in the Session panel.',
          },
        },
        required: ['run_id'],
      },
      output: {
        schema: {
          type: 'object',
          additionalProperties: false,
          properties: {
            tracked: { type: 'boolean' },
            run_id: { type: 'string' },
            profile: { type: 'string' },
            note: { type: 'string' },
          },
          required: ['tracked', 'run_id', 'profile'],
        },
        render: (_args, value) => [
          {
            type: 'text',
            text: value.tracked
              ? `Tracking Virtuoso simulation ${value.run_id} on profile "${value.profile}". You will be notified when it completes.`
              : `Could not track ${value.run_id}: ${value.note || 'host service inactive'}`,
          },
        ],
      },
      async execute(args, exec) {
        const service = getActiveHostService();
        const sessionId = exec.agent?.session?.id;
        if (!service || !sessionId) {
          return {
            tracked: false,
            run_id: String(args.run_id || ''),
            profile: String(args.profile || 'default'),
            note: 'Virtuoso host service or session context unavailable',
          };
        }
        const cwd = await resolveExecCwd(ctx, exec);
        service.setSessionCwd(sessionId, cwd);
        const info = service.trackSimRun(sessionId, args.run_id, {
          profile: args.profile,
          inputName: args.input_name || '',
        });
        return {
          tracked: true,
          run_id: info.run_id,
          profile: info.profile,
        };
      },
    }),
  );

  disposers.push(
    ctx.tools.register({
      name: 'virtuoso_stage_show',
      description:
        'Push a local PNG snapshot generated by `vh snap wave`, `vh snap schematic`, or `vh snap layout` onto the ' +
        'Virtuoso Live Stage so the user sees it immediately and pinned on the timeline.',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          path: {
            type: 'string',
            description: 'Path to the local PNG file (usually data.local_path under .vh_cache/).',
          },
          title: {
            type: 'string',
            description: 'Short label shown on the Live Stage header and timeline.',
          },
          caption: {
            type: 'string',
            description: 'Concise measurement summary, run_id, window, ROI, or key takeaway.',
          },
          kind: {
            type: 'string',
            enum: ['wave', 'layout', 'schematic', 'snap'],
            description: 'Snapshot category for display badge.',
          },
          pin: {
            type: 'boolean',
            description: 'Pin this artifact so it is never evicted by cache scans (default: true).',
          },
        },
        required: ['path'],
      },
      output: {
        schema: {
          type: 'object',
          additionalProperties: false,
          properties: {
            shown: { type: 'boolean' },
            artifact_id: { type: 'string' },
            path: { type: 'string' },
            bytes: { type: 'integer' },
          },
          required: ['shown', 'artifact_id', 'path', 'bytes'],
        },
        render: (_args, value) => [
          {
            type: 'text',
            text: `Pushed snapshot ${value.path} (${value.bytes} bytes) to Virtuoso Live Stage.`,
          },
        ],
      },
      async execute(args, exec) {
        const service = getActiveHostService();
        const sessionId = exec.agent?.session?.id;
        if (!service || !sessionId) {
          throw new Error('Virtuoso host service or session context unavailable');
        }
        const cwd = await resolveExecCwd(ctx, exec);
        service.setSessionCwd(sessionId, cwd);
        const abs = isAbsolute(args.path) ? args.path : resolve(cwd, args.path);
        const res = service.registerLocalArtifact(sessionId, abs, {
          title: args.title,
          caption: args.caption,
          kind: args.kind || 'snap',
          pin: args.pin !== false,
        });
        return {
          shown: true,
          artifact_id: res.artifactId,
          path: res.path,
          bytes: res.bytes,
        };
      },
    }),
  );

  disposers.push(
    ctx.tools.register({
      name: 'virtuoso_stage_card',
      description:
        'Publish a structured Design Review Card (Spec Scorecard, MOSFET DC OP saturation/headroom table, ' +
        'multi-corner audit, or topology comparison) directly to the Virtuoso Live Stage with clickable device focus links.',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          title: {
            type: 'string',
            description: 'Review card title (e.g. "Folded-Cascode OTA Verification Scorecard").',
          },
          subtitle: {
            type: 'string',
            description: 'Short subtitle (e.g. "TSMC 65nm · 28 MOS · 3 VCM points").',
          },
          status: {
            type: 'string',
            enum: ['pass', 'warn', 'fail', 'info'],
            description: 'Overall status pill.',
          },
          summary: {
            type: 'string',
            description: 'One-line engineering summary.',
          },
          specs: {
            type: 'array',
            description: 'Spec scorecard rows.',
            items: {
              type: 'object',
              additionalProperties: false,
              properties: {
                name: { type: 'string' },
                target: { type: 'string' },
                measured: { type: 'string' },
                margin: { type: 'string' },
                status: { type: 'string', enum: ['pass', 'warn', 'fail', 'info'] },
              },
              required: ['name', 'measured'],
            },
          },
          tables: {
            type: 'array',
            description: 'Structured tables (e.g. DC OP table, endpoint comparison).',
            items: {
              type: 'object',
              additionalProperties: false,
              properties: {
                title: { type: 'string' },
                columns: { type: 'array', items: { type: 'string' } },
                focus_column: {
                  type: 'integer',
                  description: 'Optional 0-based column index containing clickable Virtuoso instance names.',
                },
                rows: {
                  type: 'array',
                  items: {
                    type: 'object',
                    additionalProperties: false,
                    properties: {
                      cells: { type: 'array', items: { type: 'string' } },
                      status: { type: 'string', enum: ['pass', 'warn', 'fail', 'info'] },
                      focus_bbox: {
                        type: 'array',
                        items: { type: 'number' },
                        description: 'Optional [x1, y1, x2, y2] micron box to zoom Virtuoso to when clicking this row.',
                      },
                      focus_inst: {
                        type: 'string',
                        description: 'Optional Virtuoso instance name to select alongside focus_bbox.',
                      },
                    },
                    required: ['cells'],
                  },
                },
              },
              required: ['title', 'columns', 'rows'],
            },
          },
          notes: {
            type: 'array',
            items: { type: 'string' },
            description: 'Optional engineering notes, disclosures, or risk bullets.',
          },
          focus_lib: { type: 'string', description: 'Optional OA library for clickable device focus.' },
          focus_cell: { type: 'string', description: 'Optional OA cell for clickable device focus.' },
          focus_view: { type: 'string', description: 'Optional OA view (schematic or layout) for device focus.' },
          pin: { type: 'boolean', description: 'Pin card on timeline (default: true).' },
        },
        required: ['title'],
      },
      output: {
        schema: {
          type: 'object',
          additionalProperties: false,
          properties: {
            shown: { type: 'boolean' },
            card_id: { type: 'string' },
            title: { type: 'string' },
          },
          required: ['shown', 'card_id', 'title'],
        },
        render: (_args, value) => [
          {
            type: 'text',
            text: `Published Review Card "${value.title}" (${value.card_id}) to Virtuoso Live Stage.`,
          },
        ],
      },
      async execute(args, exec) {
        const service = getActiveHostService();
        const sessionId = exec.agent?.session?.id;
        if (!service || !sessionId) {
          throw new Error('Virtuoso host service or session context unavailable');
        }
        const cwd = await resolveExecCwd(ctx, exec);
        service.setSessionCwd(sessionId, cwd);
        const res = service.registerReviewCard(sessionId, args, { pin: args.pin !== false });
        return {
          shown: true,
          card_id: res.cardId,
          title: res.title,
        };
      },
    }),
  );

  disposers.push(
    ctx.tools.register({
      name: 'virtuoso_stage_highlight',
      description:
        'Visually ground an explanation by drawing non-destructive multi-color highlights on BOTH the live ' +
        'Cadence Virtuoso GUI (geCreateHilightSet — never modifies OA or dirties Scratch) AND synchronized SVG ' +
        'overlays on Live Stage layout/schematic snapshots. Supports multiple instances (including analog 1:N split ' +
        'units like MNINP -> MNINP_A/MNINP_B), nets, or micron bounding boxes, plus optional schematic<->layout cross-probing.',
      parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
          lib: { type: 'string', description: 'OA library name (typically the active Scratch or formal lib).' },
          cell: { type: 'string', description: 'OA cell name.' },
          view: { type: 'string', description: 'Primary OA view name ("layout" or "schematic").' },
          items: {
            type: 'array',
            description: 'Highlight items to draw. Omit with clear=true to clear existing highlights.',
            items: {
              type: 'object',
              additionalProperties: false,
              properties: {
                kind: { type: 'string', enum: ['inst', 'net', 'bbox'] },
                target: { type: 'string', description: 'Instance or net name (for kind="inst" or "net").' },
                bbox: {
                  type: 'array',
                  items: { type: 'number' },
                  description: 'Micron [x1, y1, x2, y2] box (for kind="bbox").',
                },
                color: {
                  type: 'string',
                  enum: ['cyan', 'amber', 'yellow', 'green', 'red', 'magenta', 'pink', 'orange', 'purple', 'blue'],
                },
                label: { type: 'string', description: 'Short engineering callout label shown on the highlight.' },
              },
              required: ['kind'],
            },
          },
          clear: { type: 'boolean', description: 'Clear highlights for this cellview (when items is empty).' },
          append: { type: 'boolean', description: 'Append to existing highlights instead of replacing (default: false).' },
          zoom: { type: 'boolean', description: 'Zoom Virtuoso GUI window to fit highlighted targets (default: true).' },
          cross_probe: {
            type: 'boolean',
            description: 'Also resolve analog 1:N mapping and highlight mapped counterpart(s) in schematic/layout.',
          },
        },
        required: ['lib', 'cell', 'view'],
      },
      output: {
        schema: {
          type: 'object',
          additionalProperties: false,
          properties: {
            highlighted: { type: 'boolean' },
            cleared: { type: 'boolean' },
            lib: { type: 'string' },
            cell: { type: 'string' },
            view: { type: 'string' },
            matched: { type: 'integer' },
            counterpart_matched: { type: 'integer' },
          },
          required: ['highlighted', 'cleared', 'lib', 'cell', 'view', 'matched', 'counterpart_matched'],
        },
        render: (_args, value) => [
          {
            type: 'text',
            text: value.cleared
              ? `Cleared highlights on ${value.lib}/${value.cell}/${value.view}.`
              : `Highlighted ${value.matched} object(s) in ${value.lib}/${value.cell}/${value.view}` +
                (value.counterpart_matched > 0
                  ? ` (+ ${value.counterpart_matched} cross-probed in counterpart view)`
                  : '') +
                '.',
          },
        ],
      },
      async execute(args, exec) {
        const service = getActiveHostService();
        const sessionId = exec.agent?.session?.id;
        if (!service || !sessionId) {
          throw new Error('Virtuoso host service or session context unavailable');
        }
        const cwd = await resolveExecCwd(ctx, exec);
        service.setSessionCwd(sessionId, cwd);
        const res = await service.highlight(sessionId, {
          lib: args.lib,
          cell: args.cell,
          view: args.view,
          items: Array.isArray(args.items) ? args.items : null,
          clear: Boolean(args.clear),
          append: Boolean(args.append),
          zoom: args.zoom !== false,
          crossProbe: Boolean(args.cross_probe),
        });
        const data = res?.result || {};
        return {
          highlighted: !data.cleared && Number(data.matched || 0) > 0,
          cleared: Boolean(data.cleared),
          lib: String(data.lib || args.lib),
          cell: String(data.cell || args.cell),
          view: String(data.view || args.view),
          matched: Number(data.matched || 0),
          counterpart_matched: Number(data.counterpart?.matched || 0),
        };
      },
    }),
  );

  return () => {
    for (const dispose of disposers) {
      try {
        dispose?.();
      } catch {
        // ignore
      }
    }
  };
}

export const name = 'tool-virtuoso-stage';
export const inject = ['tools'];

export function apply(ctx) {
  const dispose = registerVirtuosoTools(ctx);
  ctx.effect(() => dispose);
}
