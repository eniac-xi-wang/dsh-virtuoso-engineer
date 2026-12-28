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
          : await service.bindSession(sessionId, { profile: args.profile, cwd });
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
        'Push a local PNG snapshot generated by `vh snap wave` or `vh snap layout` onto the right-sidebar ' +
        'Virtuoso Live Stage so the user sees it immediately alongside timeline history.',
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
            enum: ['wave', 'layout', 'snap'],
            description: 'Snapshot category for display badge.',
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
