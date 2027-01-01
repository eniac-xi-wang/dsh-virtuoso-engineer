/**
 * DeepSeek Harness Host plugin for Virtuoso Harness:
 * - Registers the virtuoso-harness, virtuoso-setup, and virtuoso-workflow runtime skills.
 * - Exposes authenticated Connection RPC (/virtuoso) for Session panel & Live Stage UI.
 * - Exposes authenticated WebSocket routes:
 *     /ws/virtuoso-events  (real-time Live Stage & job/mode event stream)
 *     /ws/virtuoso-vnc     (RFB proxy over vh's display tunnel with Host-side watch input gate)
 * - Drives M5 background simulation completion follow-up via ctx.agents.
 */

import { randomUUID } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { createConnection } from 'node:net';
import { delimiter, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  BUNDLED_BIN_DIR,
  VirtuosoHostService,
  detectRuntimePython,
  setActiveHostService,
} from './vh-client.js';
import { RfbInputGate, acceptWebSocket } from './ws-proxy.js';

const skillsRoot = join(dirname(fileURLToPath(import.meta.url)), 'skills');

function parseFrontmatter(text, source) {
  const match = text.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?/);
  if (!match) throw new Error(`Missing YAML frontmatter in ${source}`);

  const meta = {};
  for (const line of match[1].split(/\r?\n/)) {
    const field = /^([A-Za-z][A-Za-z0-9_-]*):\s*(.*)$/.exec(line);
    if (!field) continue;
    let value = field[2].trim();
    if (
      value.length >= 2 &&
      ((value.startsWith('"') && value.endsWith('"')) ||
        (value.startsWith("'") && value.endsWith("'")))
    ) {
      value = value.slice(1, -1);
    }
    meta[field[1]] = value;
  }

  if (!meta.name || !meta.description) {
    throw new Error(`Skill ${source} requires a name and description`);
  }
  return { meta, body: text.slice(match[0].length).trimStart() };
}

function loadSkills() {
  const directories = readdirSync(skillsRoot, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort();

  return directories.map((directory) => {
    const skillDirectory = join(skillsRoot, directory);
    const skillPath = join(skillDirectory, 'SKILL.md');
    const { meta, body } = parseFrontmatter(
      readFileSync(skillPath, 'utf8'),
      skillPath,
    );
    return {
      name: meta.name,
      description: meta.description,
      ...(meta.whenToUse ? { whenToUse: meta.whenToUse } : {}),
      content: body,
      path: skillPath,
      resourceBase: { kind: 'directory', path: skillDirectory },
      source: 'runtime',
      invocation: { modelInvocable: true, userInvocable: true },
    };
  });
}

function makeRpcError(code, message) {
  return { ok: false, error: { code, message: String(message || code), details: {} } };
}

function sessionIdFromRequest(req) {
  try {
    const parsed = new URL(req.url || '/', 'http://localhost');
    return parsed.searchParams.get('sessionId') || 'default';
  } catch {
    return 'default';
  }
}

function connectTunnelEndpoint(endpoint) {
  const text = String(endpoint || '').trim();
  const tcp = /^tcp:\/\/(127\.0\.0\.1|localhost):(\d+)$/.exec(text);
  if (tcp) {
    return createConnection({ host: tcp[1], port: Number(tcp[2]) });
  }
  return createConnection(text);
}

export const name = 'virtuoso-harness';
export const inject = ['skills'];

export function apply(ctx, config = {}) {
  for (const skill of loadSkills()) {
    ctx.skills.register(skill);
  }

  // Expose the bundled zero-install pure-Python `vh` CLI to both Host and Agent shells
  // at the end of PATH (so any user-installed `vh` still wins) and clean up on unload.
  const prevPath = process.env.PATH || '';
  const pathParts = prevPath ? prevPath.split(delimiter) : [];
  const addedBin = !pathParts.includes(BUNDLED_BIN_DIR);
  if (addedBin) {
    process.env.PATH = [...pathParts, BUNDLED_BIN_DIR].join(delimiter);
  }
  const hadVhPython = Object.hasOwn(process.env, 'VH_PYTHON');
  const detectedPy = hadVhPython ? '' : detectRuntimePython();
  if (detectedPy) {
    process.env.VH_PYTHON = detectedPy;
  }

  const sendNotice = async (sessionId, text) => {
    const agents = ctx.get?.('agents');
    const owner = agents?.get?.(sessionId);
    if (!owner) return false;
    const summary = text.split('\n')[0]?.slice(0, 120) || 'Virtuoso update';
    const message = {
      id: randomUUID(),
      role: 'user',
      content: [{ type: 'text', text }],
      source: {
        kind: 'virtuoso-harness',
        form: 'notice',
        summary,
      },
    };
    if (owner.status === 'idle' && typeof owner.followup === 'function') {
      owner.followup(message);
      return true;
    }
    if (typeof owner.inject === 'function') {
      owner.inject(message);
      return true;
    }
    return false;
  };

  const service = new VirtuosoHostService({
    vhCommand: typeof config?.vhCommand === 'string' ? config.vhCommand : '',
    logger: ctx.logger || console,
    onFollowup: sendNotice,
    resolveCwd: (sessionId) => {
      const agent = ctx.get?.('agents')?.get?.(sessionId);
      if (!agent) return null;
      const wd = ctx.get?.('workingDirectory');
      if (wd && typeof wd.get === 'function') {
        try {
          return wd.get(agent.session);
        } catch {
          // fall through
        }
      }
      return agent.session?.header?.cwd || null;
    },
    resolveSessionInfo: (sessionId) => {
      const agent = ctx.get?.('agents')?.get?.(sessionId);
      if (!agent) {
        return { hasActiveAgent: false, presetId: null, isVirtuosoPreset: null };
      }
      const presetId =
        agent.presetId ||
        agent.preset?.id ||
        agent.session?.header?.preset ||
        agent.session?.header?.presetId ||
        agent.config?.preset ||
        null;
      const isVirtuosoPreset = presetId
        ? String(presetId).toLowerCase().includes('virtuoso')
        : null;
      return { hasActiveAgent: true, presetId, isVirtuosoPreset };
    },
  });

  setActiveHostService(service);
  const activeSockets = new Set();

  ctx.effect(() => () => {
    for (const ws of [...activeSockets]) {
      try {
        ws.close(1001, 'plugin unloading');
      } catch {
        // ignore
      }
    }
    activeSockets.clear();
    service.dispose();
    setActiveHostService(null);
    if (addedBin) {
      const cur = (process.env.PATH || '').split(delimiter).filter((p) => p !== BUNDLED_BIN_DIR);
      process.env.PATH = cur.join(delimiter);
    }
    if (!hadVhPython && detectedPy && process.env.VH_PYTHON === detectedPy) {
      delete process.env.VH_PYTHON;
    }
  });

  // Register authenticated RPC & WebSocket routes whenever Host web/connection services are active.
  ctx.inject(['connection', 'webServer'], (scope) => {
    const rpcDispose = scope.connection.rpc.handle(
      '/virtuoso',
      async (endpoint, payload) => {
        const body = payload && typeof payload === 'object' ? payload : {};
        const sessionId = String(body.sessionId || 'default');
        try {
          if (endpoint === 'state') {
            const snap = await service.refreshSession(sessionId, {
              includeProfiles: Boolean(body.includeProfiles),
            });
            return { ok: true, value: snap };
          }
          if (endpoint === 'selectProfile') {
            const snap = await service.selectProfile(sessionId, body.profile);
            return { ok: true, value: snap };
          }
          if (endpoint === 'detach') {
            const snap = await service.detachSession(sessionId);
            return { ok: true, value: snap };
          }
          if (endpoint === 'removeProfile') {
            const snap = await service.removeProfile(sessionId, body.profile);
            return { ok: true, value: snap };
          }
          if (endpoint === 'stopDaemon') {
            const snap = await service.stopDaemon(sessionId);
            return { ok: true, value: snap };
          }
          if (endpoint === 'connect') {
            const snap = await service.connectTarget(sessionId, {
              host: body.host,
              workDir: body.workDir,
              profile: body.profile,
            });
            return { ok: true, value: snap };
          }
          if (endpoint === 'askAgentSetup') {
            const host = String(body.host || '').trim();
            const workDir = String(body.workDir || '').trim();
            const lang = String(body.lang || 'zh').toLowerCase();
            const suggestedPrompt = lang.startsWith('zh')
              ? `请用引导问答一步步帮我连接并配好 Cadence Virtuoso 环境` +
                (host ? `（目标：${host}）` : '（本机、远端服务器或本机虚拟机都可以）') +
                (workDir ? `（工程目录：${workDir}）` : '') +
                `，帮我排查 SSH、图形画布和可用工艺库。`
              : `Please guide me step by step to connect and set up Cadence Virtuoso` +
                (host ? ` on "${host}"` : ' (local Linux, remote SSH server, or local VM)') +
                (workDir ? ` for project "${workDir}"` : '') +
                `, checking SSH, live GUI canvas, and available PDKs.`;
            const prompt =
              `Use the virtuoso-setup skill to run the beginner-friendly guided onboarding` +
              (host ? ` for target "${host}"` : '') +
              (workDir ? ` and project directory "${workDir}"` : '') +
              `. First probe silently; if anything is missing or unknown (local Linux vs remote SSH vs local VM, ` +
              `passwordless SSH key setup, Python 3.11+, VNC/WM, remote vh sync, cds.lib/PDK choice, or optional KLayout), ` +
              `guide the user step by step with plain-language multiple-choice questions via ask_user (never ask for passwords in chat). ` +
              `Prefer \`--display gui\` when starting Virtuoso, call \`virtuoso_bind_session\` when ready, ` +
              `and summarize in plain Cadence designer language without raw terminal dumps.`;
            const delivered = await sendNotice(sessionId, prompt);
            if (!delivered) {
              return {
                ok: true,
                value: { delivered: false, needFirstMessage: true, suggestedPrompt },
              };
            }
            return { ok: true, value: { delivered: true, needFirstMessage: false, suggestedPrompt } };
          }
          if (endpoint === 'askAgentPrompt') {
            const userPrompt = String(body.prompt || '').trim();
            if (!userPrompt) {
              return makeRpcError('virtuoso/invalid-prompt', 'Prompt is empty');
            }
            const delivered = await sendNotice(sessionId, userPrompt);
            return {
              ok: true,
              value: { delivered, needFirstMessage: !delivered, suggestedPrompt: userPrompt },
            };
          }
          if (endpoint === 'setStageMode') {
            const snap = service.setStageMode(sessionId, body.mode);
            return { ok: true, value: snap };
          }
          if (endpoint === 'setMode') {
            const snap = await service.setMode(sessionId, {
              mode: body.mode,
              autoFollow: body.autoFollow,
              saveUnsaved: Boolean(body.saveUnsaved),
              discardUnsaved: Boolean(body.discardUnsaved),
              notifyAgent: Boolean(body.notifyAgent),
            });
            return { ok: true, value: snap };
          }
          if (endpoint === 'switchToGui') {
            const snap = await service.switchToGui(sessionId);
            return { ok: true, value: snap };
          }
          if (endpoint === 'guiAction') {
            const data = await service.runGuiAction(sessionId, String(body.action || ''));
            return { ok: true, value: data };
          }
          if (endpoint === 'listLibs') {
            const data = await service.listLibraries(sessionId);
            return { ok: true, value: data };
          }
          if (endpoint === 'listCells') {
            const data = await service.listCells(sessionId, body.lib);
            return { ok: true, value: data };
          }
          if (endpoint === 'wsProjects') {
            const data = await service.wsProjects(sessionId);
            return { ok: true, value: data };
          }
          if (endpoint === 'wsNewProject') {
            const data = await service.wsNewProject(sessionId, {
              name: body.name,
              lib: body.lib,
              tech: body.tech,
              cell: body.cell,
              seedCell: body.seedCell,
              noFork: Boolean(body.noFork),
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'wsUseProject') {
            const data = await service.wsUseProject(sessionId, body.name);
            return { ok: true, value: data };
          }
          if (endpoint === 'wsDeleteProject') {
            const data = await service.wsDeleteProject(sessionId, body.name, {
              discardScratch: Boolean(body.discardScratch),
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'wsDiff') {
            const data = await service.wsDiff(sessionId, {
              cell: body.cell,
              cells: body.cells,
              view: body.view,
              all: Boolean(body.all),
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'wsBranches') {
            const data = await service.wsBranches(sessionId);
            return { ok: true, value: data };
          }
          if (endpoint === 'wsBranch') {
            const data = await service.wsBranch(sessionId, {
              name: body.name,
              from: body.from,
              note: body.note,
              stay: Boolean(body.stay),
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'wsSwitch') {
            const data = await service.wsSwitch(sessionId, body.name);
            return { ok: true, value: data };
          }
          if (endpoint === 'wsCompare') {
            const data = await service.wsCompare(sessionId, {
              branchA: body.branchA,
              branchB: body.branchB,
              cell: body.cell,
              view: body.view,
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'wsSnapshots') {
            const data = await service.wsSnapshots(sessionId);
            return { ok: true, value: data };
          }
          if (endpoint === 'wsSnapshot') {
            const data = await service.wsSnapshot(sessionId, {
              label: body.label,
              note: body.note,
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'wsRestore') {
            const data = await service.wsRestore(sessionId, body.target);
            return { ok: true, value: data };
          }
          if (endpoint === 'wsCommit') {
            const data = await service.wsCommit(sessionId, {
              force: Boolean(body.force),
              cells: Array.isArray(body.cells) ? body.cells : null,
              view: body.view || '',
              keep: Boolean(body.keep),
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'wsRollback') {
            const data = await service.wsRollback(sessionId);
            return { ok: true, value: data };
          }
          if (endpoint === 'sshHosts') {
            return { ok: true, value: { hosts: service.listSshHosts() } };
          }
          if (endpoint === 'focusView') {
            const snap = await service.focusView(sessionId, {
              lib: body.lib,
              cell: body.cell,
              view: body.view,
              inst: body.inst,
              bbox: body.bbox,
            });
            return { ok: true, value: snap };
          }
          if (endpoint === 'getSelection') {
            const data = await service.getSelection(sessionId);
            return { ok: true, value: data };
          }
          if (endpoint === 'highlight') {
            const data = await service.highlight(sessionId, {
              lib: body.lib,
              cell: body.cell,
              view: body.view,
              items: body.items,
              inst: body.inst,
              net: body.net,
              bbox: body.bbox,
              color: body.color,
              label: body.label,
              append: Boolean(body.append),
              zoom: Boolean(body.zoom),
              crossProbe: Boolean(body.crossProbe),
              clear: Boolean(body.clear),
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'clearHighlight') {
            const data = await service.clearHighlight(sessionId, {
              lib: body.lib,
              cell: body.cell,
              view: body.view,
              crossProbe: body.crossProbe !== false,
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'queryRegion') {
            const data = await service.queryRegion(sessionId, {
              lib: body.lib,
              cell: body.cell,
              view: body.view,
              bbox: body.bbox,
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'crossProbe') {
            const data = await service.crossProbe(sessionId, {
              lib: body.lib,
              cell: body.cell,
              inst: body.inst,
              net: body.net,
              view: body.view,
              highlight: body.highlight !== false,
              zoom: body.zoom !== false,
              color: body.color || 'cyan',
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'askReview') {
            const mode = String(body.mode || 'review').trim();
            const question = String(body.question || '').trim();
            if (!question) {
              return makeRpcError('virtuoso/invalid-prompt', 'Question is empty');
            }
            let handedBackState = null;
            if (Boolean(body.handBack) && service.isHumanControlFor(sessionId)) {
              handedBackState = await service.setMode(sessionId, {
                mode: 'agent',
                saveUnsaved: Boolean(body.saveUnsaved),
                discardUnsaved: Boolean(body.discardUnsaved),
                notifyAgent: false,
              });
            }
            let cropInfo = null;
            if (typeof body.cropDataUrl === 'string' && body.cropDataUrl.startsWith('data:image/png;base64,')) {
              try {
                cropInfo = service.saveReviewCrop(sessionId, {
                  dataUrl: body.cropDataUrl,
                  prefix: mode,
                });
              } catch {
                cropInfo = null;
              }
            }
            const ctxObj = body.context && typeof body.context === 'object' ? body.context : {};
            const lines = [
              `[Interactive Design Review — ${mode}]`,
              `User question: ${question}`,
            ];
            if (cropInfo?.path) {
              lines.push(
                `Visual crop PNG: ${cropInfo.path}`,
                `(Multimodal visual evidence saved locally; inspect this PNG directly with your file-reading tool AND verify against the structured OA/PSF data below.)`,
              );
            }
            if (Object.keys(ctxObj).length > 0) {
              let serialized = '';
              try {
                serialized = JSON.stringify(ctxObj, null, 2);
                if (serialized.length > 10000) {
                  serialized = serialized.slice(0, 10000) + '\n... (truncated)';
                }
              } catch {
                serialized = String(ctxObj);
              }
              lines.push(`Structured context:\n\`\`\`json\n${serialized}\n\`\`\``);
            }
            lines.push(
              `Guidance: Answer concisely in Cadence IC designer language. When referencing specific devices, nets, or layout regions, call \`virtuoso_stage_highlight\` (with \`cross_probe: true\` when helpful) so the user immediately sees them highlighted on Live Stage and Virtuoso.`,
            );
            const fullText = lines.join('\n\n');
            const delivered = await sendNotice(sessionId, fullText);
            return {
              ok: true,
              value: {
                delivered,
                needFirstMessage: !delivered,
                suggestedPrompt: fullText,
                cropPath: cropInfo?.path || null,
                ...(handedBackState ? { state: handedBackState } : {}),
              },
            };
          }
          if (endpoint === 'artifact') {
            const art = service.readArtifact(sessionId, body.artifactId);
            if (!art) return makeRpcError('virtuoso/not-found', 'Artifact not found');
            return {
              ok: true,
              value: {
                name: art.name,
                contentType: art.contentType,
                dataUrl: `data:${art.contentType};base64,${art.bytes.toString('base64')}`,
              },
            };
          }
          if (endpoint === 'waveData') {
            const data = await service.getWaveData(sessionId, {
              runId: body.runId,
              signals: body.signals,
              analysis: body.analysis,
              window: body.window,
              compare: body.compare,
              mode: body.mode,
              xScale: body.xScale,
              overlay: Boolean(body.overlay),
            });
            return { ok: true, value: data };
          }
          if (endpoint === 'doctor') {
            const data = await service.runDoctor(sessionId);
            return { ok: true, value: data };
          }
          return makeRpcError('virtuoso/unknown-endpoint', `Unknown endpoint: ${endpoint}`);
        } catch (err) {
          return makeRpcError('virtuoso/error', err?.message || String(err));
        }
      },
    );

    const eventsDispose = scope.webServer.registerUpgrade({
      path: '/ws/virtuoso-events',
      auth: 'required',
      handler: (req, socket, head) => {
        const sessionId = sessionIdFromRequest(req);
        const ws = acceptWebSocket(req, socket, head);
        if (!ws) return;
        activeSockets.add(ws);

        let cleaned = false;
        const unsub = service.subscribe(sessionId, (snap) => {
          if (!ws.closed) {
            ws.sendText(JSON.stringify({ type: 'state', state: snap }));
          }
        });
        const pingTimer = setInterval(() => {
          if (!ws.closed) ws.ping();
        }, 25000);
        pingTimer.unref?.();

        const cleanup = () => {
          if (cleaned) return;
          cleaned = true;
          clearInterval(pingTimer);
          unsub();
          activeSockets.delete(ws);
        };

        ws.on('error', cleanup);
        ws.on('close', cleanup);

        service
          .refreshSession(sessionId, { includeProfiles: true })
          .then((snap) => {
            if (!ws.closed) {
              ws.sendText(JSON.stringify({ type: 'state', state: snap }));
            }
          })
          .catch(() => {});
      },
    });

    const vncDispose = scope.webServer.registerUpgrade({
      path: '/ws/virtuoso-vnc',
      auth: 'required',
      handler: async (req, socket, head) => {
        const sessionId = sessionIdFromRequest(req);
        const ws = acceptWebSocket(req, socket, head, { protocols: ['binary'] });
        if (!ws) return;
        activeSockets.add(ws);

        let tunnel = null;
        let unixSock = null;
        let cleaned = false;

        const cleanup = () => {
          if (cleaned) return;
          cleaned = true;
          activeSockets.delete(ws);
          try {
            unixSock?.destroy();
          } catch {
            // ignore
          }
          try {
            tunnel?.release();
          } catch {
            // ignore
          }
          if (!ws.closed) ws.close(1000, 'vnc closed');
        };

        ws.on('error', cleanup);
        ws.on('close', cleanup);

        try {
          // Ensure fresh control_mode state before opening stream.
          await service.refreshSession(sessionId);
          if (ws.closed) return cleanup();

          tunnel = await service.openDisplayTunnel(sessionId);
          if (ws.closed) return cleanup();

          unixSock = connectTunnelEndpoint(tunnel.localSocket);
          const gate = new RfbInputGate({
            allowInput: () => service.isHumanControlFor(sessionId),
            allowPointerReadOnly: () => service.isInspectBrowseAllowed(sessionId),
            onForward: (buf) => {
              if (unixSock && !unixSock.destroyed && unixSock.writable) {
                unixSock.write(buf, (err) => {
                  if (err) cleanup();
                });
              }
            },
            onProtocolError: (err) => {
              scope.logger?.warn?.('virtuoso-vnc: protocol gate error', err);
              cleanup();
            },
          });

          unixSock.on('data', (chunk) => {
            if (!ws.closed) ws.sendBinary(chunk);
          });
          unixSock.on('error', () => cleanup());
          unixSock.on('end', () => cleanup());
          unixSock.on('close', () => cleanup());

          ws.on('message', (payload) => {
            gate.push(payload);
          });
        } catch (err) {
          scope.logger?.warn?.('virtuoso-vnc: failed to open display stream', err);
          if (!ws.closed) ws.close(1011, String(err?.message || 'display unavailable').slice(0, 120));
          cleanup();
        }
      },
    });

    scope.effect(() => () => {
      try {
        rpcDispose?.();
      } catch {
        // ignore
      }
      try {
        eventsDispose?.();
      } catch {
        // ignore
      }
      try {
        vncDispose?.();
      } catch {
        // ignore
      }
    });
  });
}
