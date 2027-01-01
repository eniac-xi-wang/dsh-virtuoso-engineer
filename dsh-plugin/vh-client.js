/**
 * Generic Virtuoso Harness (vh) Host bridge for DeepSeek Harness.
 *
 * All EDA operations, SSH profiles, Scratch safety, and display tunnels stay
 * behind the configured `vh` command. This module keeps zero host-specific or
 * dependency-specific assumptions.
 */

import { execFile, spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  statSync,
  unlinkSync,
  writeFileSync,
} from 'node:fs';
import { homedir } from 'node:os';
import { basename, delimiter, dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

function vhStateRoot() {
  if (process.env.VH_STATE_DIR) {
    return resolve(process.env.VH_STATE_DIR.replace(/^~(?=$|[\\/])/, homedir()));
  }
  const xdg = process.env.XDG_STATE_HOME || join(homedir(), '.local', 'state');
  return join(xdg, 'vh');
}

const execFileAsync = promisify(execFile);
const MAX_FRAMES = 120;
const MAX_PNG_BYTES = 16 * 1024 * 1024;
const MAX_CARD_BYTES = 512 * 1024;
const POLL_INTERVAL_MS = 2500;
const HOST_SERVICE_SYMBOL = Symbol.for('virtuoso-harness.activeHostService');
const PLUGIN_DIR = dirname(fileURLToPath(import.meta.url));
export const BUNDLED_BIN_DIR = join(PLUGIN_DIR, 'bin');
export const BUNDLED_RUNTIME_DIR = join(PLUGIN_DIR, 'runtime');
export const BUNDLED_VH_BIN = join(
  BUNDLED_BIN_DIR,
  process.platform === 'win32' ? 'vh.cmd' : 'vh',
);

const CADENCE_BUILTIN_LIBS = new Set([
  'analogLib',
  'basic',
  'cdsDefTechLib',
  'functional',
  'US_8ths',
  'rfLib',
  'rfExamples',
  'ahdlLib',
  'rfTlineLib',
  'sbaLib',
  'sample',
  'sheets',
  'cdsSymbolicDevice',
]);

export function discoverSshHosts() {
  const cfgPath = join(homedir(), '.ssh', 'config');
  if (!existsSync(cfgPath)) return [];
  try {
    const st = statSync(cfgPath);
    if (!st.isFile() || st.size > 256 * 1024) return [];
    const lines = readFileSync(cfgPath, 'utf8').split(/\r?\n/);
    const seen = new Set();
    const out = [];
    let current = [];
    for (const raw of lines) {
      const line = raw.replace(/#.*$/, '').trim();
      if (!line) continue;
      const m = /^(\S+)\s+(.+)$/.exec(line);
      if (!m) continue;
      const key = m[1].toLowerCase();
      const val = m[2].trim();
      if (key === 'host') {
        current = [];
        for (const token of val.split(/\s+/)) {
          if (!token || /[*?!]/.test(token) || seen.has(token)) continue;
          seen.add(token);
          const item = { alias: token, hostname: '', user: '' };
          out.push(item);
          current.push(item);
        }
      } else if (key === 'match') {
        current = [];
      } else if (key === 'hostname' && current.length) {
        for (const item of current) {
          if (!item.hostname) item.hostname = val;
        }
      } else if (key === 'user' && current.length) {
        for (const item of current) {
          if (!item.user) item.user = val;
        }
      }
    }
    return out;
  } catch {
    return [];
  }
}

export function detectRuntimePython() {
  if (process.env.VH_PYTHON && existsSync(process.env.VH_PYTHON)) {
    return process.env.VH_PYTHON;
  }
  const roots = new Set();
  for (const arg of process.argv || []) {
    if (typeof arg === 'string' && arg.includes('runtime')) roots.add(arg);
  }
  if (typeof process.execPath === 'string') {
    let cur = dirname(process.execPath);
    for (let i = 0; i < 5; i += 1) {
      roots.add(cur);
      const next = dirname(cur);
      if (next === cur) break;
      cur = next;
    }
  }
  const rels =
    process.platform === 'win32'
      ? [
          ['dependencies', 'python', 'python.exe'],
          ['dependencies', 'python', 'Scripts', 'python.exe'],
          ['primary-runtime', 'dependencies', 'python', 'python.exe'],
          ['python', 'python.exe'],
        ]
      : [
          ['dependencies', 'python', 'bin', 'python3'],
          ['primary-runtime', 'dependencies', 'python', 'bin', 'python3'],
          ['python', 'bin', 'python3'],
        ];
  for (const base of roots) {
    for (const rel of rels) {
      const cand = join(base, ...rel);
      if (existsSync(cand)) return cand;
    }
  }
  const repoVenvPy =
    process.platform === 'win32'
      ? join(PLUGIN_DIR, '..', '.venv', 'Scripts', 'python.exe')
      : join(PLUGIN_DIR, '..', '.venv', 'bin', 'python');
  if (existsSync(repoVenvPy)) return repoVenvPy;
  return '';
}

function resolveDefaultVhCommand(explicit) {
  if (explicit) return explicit;
  if (process.env.VH_BIN) return process.env.VH_BIN;
  if (existsSync(BUNDLED_VH_BIN)) return BUNDLED_VH_BIN;
  return 'vh';
}

function parseLastJson(stdout) {
  const lines = String(stdout || '')
    .trim()
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    try {
      return JSON.parse(lines[i]);
    } catch {
      // keep scanning upward
    }
  }
  return null;
}

function artifactIdFor(filePath) {
  return createHash('sha1').update(filePath).digest('hex').slice(0, 16);
}

export class VirtuosoHostService {
  constructor({
    vhCommand = '',
    onFollowup = null,
    resolveCwd = null,
    resolveSessionInfo = null,
    logger = console,
  } = {}) {
    this.configuredCommand = resolveDefaultVhCommand(vhCommand);
    this.runtimePython = detectRuntimePython();
    this.onFollowup = onFollowup;
    this.resolveCwd = resolveCwd;
    this.resolveSessionInfo = resolveSessionInfo;
    this.logger = logger;
    this.disposed = false;

    /** @type {Map<string, object>} */
    this.sessions = new Map();
    /** @type {Map<string, Set<Function>>} */
    this.subscribers = new Map();
    /** @type {Map<string, { refs: number, ready: Promise<object>, close: Function }>} */
    this.tunnels = new Map();
    /** @type {Map<string, { path: string, sessionId: string, mtimeMs: number }>} */
    this.artifacts = new Map();
    /** @type {Map<string, { sessionId: string, profile: string, inputName: string, state: string, woke: boolean }>} */
    this.trackedRuns = new Map();

    this.pollTimer = null;
  }

  _session(sessionId) {
    const key = String(sessionId || 'default');
    let state = this.sessions.get(key);
    if (!state) {
      state = {
        sessionId: key,
        profile: 'default',
        detached: false,
        cwd: null,
        stageMode: 'auto', // 'auto' | 'virtuoso' | 'artifact'
        activeStageKind: 'virtuoso', // resolved view when stageMode === 'auto'
        vhAvailable: null,
        vhVersion: null,
        daemonOutdated: false,
        lastError: null,
        profiles: [],
        status: null,
        jobs: [],
        lastEventSeq: 0,
        frames: [],
        highlights: {},
        seenCacheFiles: new Map(),
      };
      this.sessions.set(key, state);
    }
    return state;
  }

  setSessionCwd(sessionId, cwd) {
    if (!cwd) return;
    const state = this._session(sessionId);
    state.cwd = cwd;
  }

  _childEnv() {
    const env = { ...process.env };
    if (this.runtimePython && !env.VH_PYTHON) {
      env.VH_PYTHON = this.runtimePython;
    }
    return env;
  }

  _spawnPlan(args) {
    const env = this._childEnv();
    const cmd = this.configuredCommand;
    const usingBundled =
      resolve(cmd) === resolve(BUNDLED_VH_BIN) &&
      existsSync(join(BUNDLED_RUNTIME_DIR, 'virtuoso_harness'));
    const pyBin = env.VH_PYTHON || this.runtimePython;
    if (usingBundled && pyBin && existsSync(pyBin)) {
      env.PYTHONPATH = env.PYTHONPATH
        ? `${BUNDLED_RUNTIME_DIR}${delimiter}${env.PYTHONPATH}`
        : BUNDLED_RUNTIME_DIR;
      return {
        command: pyBin,
        argv: ['-m', 'virtuoso_harness', ...args],
        env,
        shell: false,
      };
    }
    const isWinBatch = process.platform === 'win32' && /\.(cmd|bat)$/i.test(cmd);
    return {
      command: cmd,
      argv: args,
      env,
      shell: isWinBatch,
    };
  }

  async _runVh(args, { timeoutMs = 15000, cwd } = {}) {
    const plan = this._spawnPlan(args);
    const cmd = plan.command;
    try {
      const { stdout, stderr } = await execFileAsync(plan.command, plan.argv, {
        timeout: timeoutMs,
        maxBuffer: 4 * 1024 * 1024,
        cwd: cwd || process.cwd(),
        env: plan.env,
        shell: plan.shell,
        windowsHide: true,
      });
      const parsed = parseLastJson(stdout);
      if (parsed && typeof parsed === 'object') {
        return { available: true, reply: parsed, stderr: stderr?.trim() || '' };
      }
      return {
        available: true,
        reply: {
          ok: false,
          data: null,
          error: { code: 'E_CONN', message: stderr?.trim() || 'Invalid JSON from vh' },
        },
      };
    } catch (err) {
      if (err && (err.code === 'ENOENT' || err.errno === -2)) {
        return {
          available: false,
          reply: {
            ok: false,
            data: null,
            error: {
              code: 'E_CONN',
              message: `vh command not found (${cmd}). Ask the agent to run the virtuoso-setup skill.`,
            },
          },
        };
      }
      const parsed = parseLastJson(err?.stdout);
      if (parsed && typeof parsed === 'object') {
        return { available: true, reply: parsed };
      }
      return {
        available: true,
        reply: {
          ok: false,
          data: null,
          error: {
            code: 'E_CONN',
            message: err?.stderr?.trim() || err?.message || String(err),
          },
        },
      };
    }
  }

  _pushFrame(state, frame) {
    const existingIdx = state.frames.findIndex((item) => item.id === frame.id);
    if (existingIdx >= 0) {
      state.frames[existingIdx] = { ...state.frames[existingIdx], ...frame };
    } else {
      state.frames.push(frame);
      if (state.frames.length > MAX_FRAMES) {
        // Prefer evicting oldest unpinned frames so explicitly pushed snapshots & Review Cards stay visible.
        let overflow = state.frames.length - MAX_FRAMES;
        for (let i = 0; i < state.frames.length && overflow > 0; ) {
          if (!state.frames[i]?.pinned) {
            state.frames.splice(i, 1);
            overflow -= 1;
          } else {
            i += 1;
          }
        }
        if (overflow > 0) {
          state.frames.splice(0, overflow);
        }
      }
    }
    if (frame.kind === 'artifact' || frame.kind === 'review.card') {
      state.activeStageKind = 'artifact';
    } else if (frame.kind === 'focus' || frame.kind === 'edit' || frame.kind === 'fork' || frame.kind === 'mode') {
      state.activeStageKind = 'virtuoso';
    }
  }

  _readSidecarMeta(pngPath) {
    try {
      const metaPath = String(pngPath || '').replace(/\.png$/i, '.meta.json');
      if (metaPath !== pngPath && existsSync(metaPath)) {
        const parsed = JSON.parse(readFileSync(metaPath, 'utf8'));
        if (parsed && typeof parsed === 'object') return parsed;
      }
    } catch {
      // ignore missing or malformed sidecar
    }
    return {};
  }

  registerLocalArtifact(sessionId, filePath, { title, caption, kind = 'snap', pin = true, metadata = {} } = {}) {
    const state = this._session(sessionId);
    const abs = resolve(filePath);
    if (extname(abs).toLowerCase() !== '.png' || !existsSync(abs)) {
      throw new Error(`Snapshot PNG not found: ${filePath}`);
    }
    const stat = statSync(abs);
    if (!stat.isFile() || stat.size > MAX_PNG_BYTES) {
      throw new Error(`Invalid or oversized PNG artifact: ${filePath}`);
    }
    const sidecar = this._readSidecarMeta(abs);
    const mergedMeta = { ...sidecar, ...(metadata || {}) };
    const inferredKind =
      kind && kind !== 'snap'
        ? kind
        : mergedMeta.view === 'layout' || mergedMeta.top
          ? 'layout'
          : mergedMeta.view === 'schematic'
            ? 'schematic'
            : kind || 'snap';
    const id = artifactIdFor(`${abs}:${stat.mtimeMs}`);
    this.artifacts.set(id, { path: abs, sessionId: state.sessionId, mtimeMs: stat.mtimeMs });
    this._pushFrame(state, {
      id: `art-${id}`,
      ts: stat.mtimeMs / 1000,
      kind: 'artifact',
      subkind: inferredKind,
      pinned: Boolean(pin),
      title: title || basename(abs),
      caption: caption || '',
      artifactId: id,
      metadata: mergedMeta,
      ...(inferredKind === 'wave' && state.lastWaveSpec ? { waveSpec: state.lastWaveSpec } : {}),
    });
    this._notify(state.sessionId);
    return { artifactId: id, path: abs, bytes: stat.size };
  }

  registerReviewCard(sessionId, card, { pin = true } = {}) {
    const state = this._session(sessionId);
    if (!card || typeof card !== 'object') {
      throw new Error('Review card payload must be an object');
    }
    const title = String(card.title || 'Design Review').trim();
    const id = artifactIdFor(`card:${title}:${Date.now()}:${Math.random()}`);
    const frameId = `card-${id}`;
    this._pushFrame(state, {
      id: frameId,
      ts: Date.now() / 1000,
      kind: 'review.card',
      subkind: 'card',
      pinned: Boolean(pin),
      title,
      caption: String(card.subtitle || card.summary || ''),
      card: {
        title,
        subtitle: String(card.subtitle || ''),
        status: String(card.status || 'info'),
        summary: String(card.summary || ''),
        specs: Array.isArray(card.specs) ? card.specs : [],
        tables: Array.isArray(card.tables) ? card.tables : [],
        notes: Array.isArray(card.notes) ? card.notes : [],
        ...(card.focus_lib ? { focus_lib: String(card.focus_lib) } : {}),
        ...(card.focus_cell ? { focus_cell: String(card.focus_cell) } : {}),
        ...(card.focus_view ? { focus_view: String(card.focus_view) } : {}),
      },
    });
    this._notify(state.sessionId);
    return { cardId: frameId, title };
  }

  readArtifact(sessionId, artifactId) {
    const entry = this.artifacts.get(String(artifactId || ''));
    if (!entry || entry.sessionId !== String(sessionId || 'default')) {
      return null;
    }
    if (!existsSync(entry.path)) return null;
    const bytes = readFileSync(entry.path);
    return { bytes, contentType: 'image/png', name: basename(entry.path) };
  }

  _scanCacheDir(state) {
    if (!state.cwd && typeof this.resolveCwd === 'function') {
      try {
        const resolved = this.resolveCwd(state.sessionId);
        if (resolved) state.cwd = resolved;
      } catch {
        // ignore
      }
    }
    if (!state.cwd) return false;
    const cacheDir = join(state.cwd, '.vh_cache');
    if (!existsSync(cacheDir)) return false;
    let changed = false;
    try {
      const entries = readdirSync(cacheDir);
      const files = entries
        .filter((name) => {
          const low = name.toLowerCase();
          return low.endsWith('.png') || low.endsWith('.card.json');
        })
        .map((name) => {
          const full = join(cacheDir, name);
          try {
            const st = statSync(full);
            return st.isFile() ? { name, full, mtimeMs: st.mtimeMs, size: st.size } : null;
          } catch {
            return null;
          }
        })
        .filter(Boolean)
        .sort((a, b) => a.mtimeMs - b.mtimeMs)
        .slice(-32);

      for (const item of files) {
        const prev = state.seenCacheFiles.get(item.full);
        if (prev === item.mtimeMs) continue;
        state.seenCacheFiles.set(item.full, item.mtimeMs);
        if (item.name.toLowerCase().endsWith('.card.json')) {
          if (item.size > MAX_CARD_BYTES) continue;
          try {
            const card = JSON.parse(readFileSync(item.full, 'utf8'));
            const id = artifactIdFor(`${item.full}:${item.mtimeMs}`);
            this._pushFrame(state, {
              id: `card-${id}`,
              ts: item.mtimeMs / 1000,
              kind: 'review.card',
              subkind: 'card',
              pinned: true,
              title: String(card?.title || item.name),
              caption: String(card?.subtitle || card?.summary || ''),
              card,
            });
            changed = true;
          } catch {
            // ignore malformed card json
          }
          continue;
        }
        if (item.size > MAX_PNG_BYTES) continue;
        const low = item.name.toLowerCase();
        // Interactive review crops live in .vh_cache/ for the Agent without cluttering the design timeline
        if (low.startsWith('review_crop_')) continue;
        const id = artifactIdFor(`${item.full}:${item.mtimeMs}`);
        this.artifacts.set(id, { path: item.full, sessionId: state.sessionId, mtimeMs: item.mtimeMs });
        const sidecar = this._readSidecarMeta(item.full);
        const subkind = low.includes('wave')
          ? 'wave'
          : low.includes('layout') || sidecar.view === 'layout' || sidecar.top
            ? 'layout'
            : low.includes('schem') || sidecar.view === 'schematic'
              ? 'schematic'
              : 'snap';
        this._pushFrame(state, {
          id: `art-${id}`,
          ts: item.mtimeMs / 1000,
          kind: 'artifact',
          subkind,
          title: item.name,
          caption: 'Local .vh_cache snapshot',
          artifactId: id,
          metadata: { size: item.size, ...sidecar },
        });
        changed = true;
      }
    } catch {
      // ignore transient cache dir read errors
    }
    return changed;
  }

  async refreshSession(sessionId, { includeProfiles = false } = {}) {
    const state = this._session(sessionId);

    if (includeProfiles || state.profiles.length === 0) {
      const profRes = await this._runVh(['daemon', 'profiles'], { timeoutMs: 8000 });
      state.vhAvailable = profRes.available;
      if (!profRes.available) {
        state.lastError = profRes.reply.error?.message || 'vh unavailable';
        state.status = null;
        return this.snapshot(sessionId);
      }
      if (profRes.reply.ok && profRes.reply.data) {
        state.vhVersion = profRes.reply.data.version || null;
        state.profiles = profRes.reply.data.profiles || [];
        if (
          !state.detached &&
          state.profiles.length > 0 &&
          !state.profiles.some((p) => p.profile === state.profile)
        ) {
          state.profile = state.profiles[0].profile;
        }
      }
    }

    if (state.detached) {
      state.status = null;
      state.lastError = null;
      return this.snapshot(sessionId);
    }

    if (state.profiles.length === 0) {
      state.status = null;
      state.daemonOutdated = false;
      state.lastError = null;
      return this.snapshot(sessionId);
    }

    const pArgs = ['--profile', state.profile];
    const [statusRes, jobsRes, eventsRes] = await Promise.all([
      this._runVh([...pArgs, 'daemon', 'status'], { timeoutMs: 10000 }),
      this._runVh([...pArgs, 'daemon', 'jobs', '--limit', '25'], { timeoutMs: 10000 }),
      this._runVh([...pArgs, 'daemon', 'events', '--since', String(state.lastEventSeq), '--limit', '50'], {
        timeoutMs: 10000,
      }),
    ]);

    state.vhAvailable = statusRes.available;
    if (!statusRes.available) {
      state.lastError = statusRes.reply.error?.message || 'vh unavailable';
      state.status = null;
      return this.snapshot(sessionId);
    }

    if (statusRes.reply.ok) {
      state.status = statusRes.reply.data;
      state.lastError = null;
      const missingNewApi =
        Boolean(statusRes.reply.data?.running) &&
        (!statusRes.reply.data?.version ||
          String(jobsRes.reply.error?.message || '').includes('Unknown method') ||
          String(eventsRes.reply.error?.message || '').includes('Unknown method'));
      state.daemonOutdated = missingNewApi;
    } else {
      state.status = null;
      state.daemonOutdated = false;
      state.lastError = statusRes.reply.error?.message || 'Unable to query daemon status';
    }

    if (jobsRes.reply.ok && jobsRes.reply.data) {
      state.jobs = jobsRes.reply.data.jobs || [];
      this._processTrackedRuns(state);
    } else if (state.daemonOutdated) {
      // Fallback for older 0.1.0 daemons: poll explicitly tracked run_ids via `sim status`.
      await this._pollTrackedLegacyRuns(state, pArgs);
    }

    if (eventsRes.reply.ok && eventsRes.reply.data) {
      const evs = eventsRes.reply.data.events || [];
      for (const ev of evs) {
        state.lastEventSeq = Math.max(state.lastEventSeq, Number(ev.seq || 0));
        const evData = ev.data || {};
        const waveSpec =
          ev.kind === 'snap.wave' && evData.run_id && evData.signals
            ? {
                runId: evData.run_id,
                signals: evData.signals,
                analysis: evData.analysis || undefined,
                window: evData.window || undefined,
                compare: evData.compare || undefined,
                mode: evData.mode || 'auto',
                xScale: evData.x_scale || 'auto',
                overlay: Boolean(evData.overlay),
              }
            : null;
        if (waveSpec) {
          state.lastWaveSpec = waveSpec;
        }
        if (ev.kind === 'stage.highlight') {
          this._applyHighlightState(state, {
            lib: evData.lib || '',
            cell: evData.cell || '',
            view: evData.view || '',
            clear: Boolean(evData.clear),
            items: Array.isArray(evData.items) ? evData.items : [],
            ts: ev.ts || Date.now() / 1000,
          });
          continue;
        }
        if (ev.kind === 'review.card' && evData.card) {
          this._pushFrame(state, {
            id: `ev-${ev.seq}`,
            ts: ev.ts || Date.now() / 1000,
            kind: 'review.card',
            subkind: 'card',
            pinned: true,
            title: evData.card.title || ev.summary || 'Design Review',
            caption: evData.card.subtitle || evData.card.summary || '',
            card: evData.card,
          });
          continue;
        }
        this._pushFrame(state, {
          id: `ev-${ev.seq}`,
          ts: ev.ts || Date.now() / 1000,
          kind: ev.kind,
          title: ev.summary || ev.kind,
          caption: ev.kind,
          data: evData,
          ...(waveSpec ? { waveSpec } : {}),
        });
      }
    }

    this._scanCacheDir(state);
    return this.snapshot(sessionId);
  }

  async _pollTrackedLegacyRuns(state, pArgs) {
    const legacyJobs = [];
    for (const [runId, tracked] of this.trackedRuns.entries()) {
      if (tracked.sessionId !== state.sessionId) continue;
      const res = await this._runVh([...pArgs, 'sim', 'status', runId], { timeoutMs: 8000 });
      if (res.reply.ok && res.reply.data) {
        legacyJobs.push({
          ...res.reply.data,
          input_name: res.reply.data.input_name || tracked.inputName || runId,
        });
      }
    }
    if (legacyJobs.length > 0) {
      state.jobs = legacyJobs;
      this._processTrackedRuns(state);
    }
  }

  _processTrackedRuns(state) {
    const byId = new Map(state.jobs.map((job) => [job.run_id, job]));
    for (const [runId, tracked] of this.trackedRuns.entries()) {
      if (tracked.sessionId !== state.sessionId) continue;
      const job = byId.get(runId);
      if (!job) continue;
      const prev = tracked.state;
      tracked.state = job.state;
      const terminal = job.state === 'succeeded' || job.state === 'failed' || job.state === 'unknown';
      if (!terminal || tracked.woke) continue;

      const isHumanMode = state.status?.control_mode === 'human';
      if (isHumanMode) {
        // M5 rule: never wake Agent while Human holds control; retain pending until handback.
        continue;
      }

      tracked.woke = true;
      if (prev !== job.state) {
        this._pushFrame(state, {
          id: `sim-done-${runId}`,
          ts: job.finished_at || Date.now() / 1000,
          kind: 'sim.done',
          title: `Simulation ${job.input_name || runId}: ${job.state}`,
          caption: job.diagnostic || job.error || `run_id=${runId}`,
          data: job,
        });
      }
      if (typeof this.onFollowup === 'function') {
        const detail = job.diagnostic || job.error || '';
        const summaryLine = job.summary ? `summary: ${JSON.stringify(job.summary)}\n` : '';
        const text =
          `[Virtuoso Harness background job finished]\n` +
          `run_id: ${runId}\n` +
          `engine: ${job.engine || 'spectre'}\n` +
          `input: ${job.input_name || '(unknown)'}\n` +
          `state: ${job.state}\n` +
          (detail ? `diagnostic: ${detail}\n` : '') +
          summaryLine +
          `Inspect results with vh sim status/list/eval/snap on profile "${state.profile}" and report verified conclusions.`;
        Promise.resolve(this.onFollowup(state.sessionId, text)).catch((err) => {
          this.logger.warn?.('virtuoso-harness: followup failed', err);
        });
      }
    }
  }

  trackSimRun(sessionId, runId, { profile, inputName = '' } = {}) {
    const state = this._session(sessionId);
    if (profile) state.profile = profile;
    this.trackedRuns.set(String(runId), {
      sessionId: state.sessionId,
      profile: state.profile,
      inputName,
      state: 'queued',
      woke: false,
    });
    this._ensurePoller();
    this._notify(state.sessionId);
    return { run_id: String(runId), sessionId: state.sessionId, profile: state.profile };
  }

  async selectProfile(sessionId, profile) {
    const state = this._session(sessionId);
    state.profile = String(profile || 'default');
    state.detached = false;
    state.lastEventSeq = 0;
    state.frames = [];
    state.highlights = {};
    state.seenCacheFiles.clear();
    const snap = await this.refreshSession(sessionId, { includeProfiles: true });
    this._notify(state.sessionId);
    return snap;
  }

  async detachSession(sessionId) {
    const state = this._session(sessionId);
    const prevProfile = state.profile;
    state.detached = true;
    state.status = null;
    state.lastError = null;
    state.daemonOutdated = false;
    state.jobs = [];
    state.frames = [];
    state.highlights = {};
    state.lastEventSeq = 0;
    state.stageMode = 'auto';
    state.activeStageKind = 'virtuoso';
    // Close cached display tunnel if no other attached session uses it
    const stillUsed = [...this.sessions.values()].some(
      (s) => s.sessionId !== state.sessionId && !s.detached && s.profile === prevProfile,
    );
    if (!stillUsed && this.tunnels.has(prevProfile)) {
      try {
        this.tunnels.get(prevProfile)?.close?.();
      } catch {
        // ignore
      }
      this.tunnels.delete(prevProfile);
    }
    const snap = await this.refreshSession(sessionId, { includeProfiles: true });
    this._notify(state.sessionId);
    return snap;
  }

  async removeProfile(sessionId, profile) {
    const target = String(profile || '').trim();
    if (!target || target.startsWith('.') || target.includes('..') || !/^[\w.-]+$/.test(target)) {
      throw new Error('Invalid profile name');
    }
    const root = vhStateRoot();
    const filePath = join(root, `${target}.json`);
    if (existsSync(filePath)) {
      unlinkSync(filePath);
    }
    const state = this._session(sessionId);
    if (state.profile === target) {
      return this.detachSession(sessionId);
    }
    const snap = await this.refreshSession(sessionId, { includeProfiles: true });
    this._notify(state.sessionId);
    return snap;
  }

  async stopDaemon(sessionId) {
    const state = this._session(sessionId);
    if (state.detached || !state.profile) {
      throw new Error('No active connected environment');
    }
    const res = await this._runVh(['--profile', state.profile, 'daemon', 'stop'], {
      timeoutMs: 30000,
    });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Failed to stop remote Virtuoso daemon');
    }
    return this.detachSession(sessionId);
  }

  async connectTarget(sessionId, { host, workDir, profile } = {}) {
    const state = this._session(sessionId);
    const targetHost = String(host || '').trim();
    const targetDir = String(workDir || '').trim();
    const targetProfile = String(profile || (targetHost === 'local' ? 'local' : targetHost) || 'default')
      .replace(/[^A-Za-z0-9_.-]/g, '-');
    if (!targetHost) throw new Error('SSH host (or "local") is required');

    if (targetHost === 'local') {
      let resolvedDir = targetDir || state.cwd || '';
      if (!resolvedDir && typeof this.resolveCwd === 'function') {
        try {
          resolvedDir = this.resolveCwd(state.sessionId) || '';
        } catch {
          resolvedDir = '';
        }
      }
      resolvedDir = resolvedDir || process.cwd();
      // Auto-bootstrap a local GUI daemon when connecting to "local" (safe if already running).
      let res = await this._runVh(
        ['--profile', targetProfile, 'daemon', 'start', '--work-dir', resolvedDir, '--display', 'gui'],
        { timeoutMs: 30000, cwd: resolvedDir },
      );
      if (!res.reply.ok) {
        // Fall back to attaching to an already-running local daemon (e.g. headless mode) without disrupting it.
        const fallback = await this._runVh(
          ['--profile', targetProfile, 'connect', 'local', '--work-dir', resolvedDir],
          { timeoutMs: 25000, cwd: resolvedDir },
        );
        if (fallback.reply.ok) {
          res = fallback;
        }
      }
      if (!res.reply.ok) {
        throw new Error(res.reply.error?.message || 'Failed to start or connect local Virtuoso daemon');
      }
    } else {
      const args = ['--profile', targetProfile, 'connect', targetHost];
      if (targetDir) args.push('--work-dir', targetDir);
      const res = await this._runVh(args, { timeoutMs: 25000 });
      if (!res.reply.ok) {
        throw new Error(res.reply.error?.message || 'Connection failed');
      }
    }

    state.profile = targetProfile;
    state.detached = false;
    state.lastEventSeq = 0;
    state.frames = [];
    state.highlights = {};
    state.seenCacheFiles.clear();
    const snap = await this.refreshSession(sessionId, { includeProfiles: true });
    this._notify(state.sessionId);
    return snap;
  }

  async bindSession(sessionId, { profile, cwd, project } = {}) {
    const state = this._session(sessionId);
    if (cwd) state.cwd = cwd;
    if (profile) {
      state.profile = String(profile);
      state.lastEventSeq = 0;
    }
    state.detached = false;
    if (project && String(project).trim()) {
      await this._runVh(['--profile', state.profile, 'ws', 'use', String(project).trim()], {
        timeoutMs: 30000,
      });
    }
    const snap = await this.refreshSession(sessionId, { includeProfiles: true });
    this._notify(state.sessionId);
    return snap;
  }

  setStageMode(sessionId, mode) {
    const state = this._session(sessionId);
    if (mode === 'auto' || mode === 'virtuoso' || mode === 'artifact') {
      state.stageMode = mode;
      this._notify(state.sessionId);
    }
    return this.snapshot(sessionId);
  }

  async setMode(
    sessionId,
    { mode, autoFollow, saveUnsaved = false, discardUnsaved = false, notifyAgent = false } = {},
  ) {
    const state = this._session(sessionId);
    const args = ['--profile', state.profile, 'daemon', 'mode'];
    if (mode === 'agent' || mode === 'human') {
      args.push(mode, '--controller', state.sessionId);
    }
    if (typeof autoFollow === 'boolean') {
      args.push('--auto-follow', autoFollow ? 'on' : 'off');
    }
    if (saveUnsaved) {
      args.push('--save-unsaved');
    }
    if (discardUnsaved) {
      args.push('--discard-unsaved');
    }
    const res = await this._runVh(args, { timeoutMs: 45000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Mode switch failed');
    }
    const snap = await this.refreshSession(sessionId);
    this._notify(state.sessionId);

    if (mode === 'agent' && notifyAgent && typeof this.onFollowup === 'function') {
      const activeProj = snap?.status?.project || '';
      const activeWs = snap?.status?.workspace || '';
      const msg =
        `[Virtuoso Harness human handback]\n` +
        `Human control ended on profile "${state.profile}"` +
        (activeProj ? ` (active project: "${activeProj}", scratch: "${activeWs}")` : '') +
        `. Run \`vh daemon status\` and \`vh ws diff\` on the active project before relying on or editing Scratch.`;
      Promise.resolve(this.onFollowup(state.sessionId, msg)).catch(() => {});
    }
    return snap;
  }

  async switchToGui(sessionId) {
    const state = this._session(sessionId);
    const res = await this._runVh(
      ['--profile', state.profile, 'daemon', 'start', '--display', 'gui', '--restart-display'],
      { timeoutMs: 60000 },
    );
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Failed to switch Virtuoso to GUI mode');
    }
    await this._runVh(['--profile', state.profile, 'daemon', 'display', 'status', '--ensure'], {
      timeoutMs: 90000,
    });
    const snap = await this.refreshSession(sessionId, { includeProfiles: true });
    this._notify(state.sessionId);
    return snap;
  }

  async runGuiAction(sessionId, action) {
    const state = this._session(sessionId);
    if (!['fit', 'check_save', 'undo', 'lib_manager'].includes(action)) {
      throw new Error(`Unsupported GUI action: ${action}`);
    }
    const res = await this._runVh(
      ['--profile', state.profile, 'daemon', 'display', 'status', '--gui-action', action],
      { timeoutMs: 30000 },
    );
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || `GUI action ${action} failed`);
    }
    const snap = await this.refreshSession(sessionId);
    this._notify(state.sessionId);
    return { action, result: res.reply.data?.gui_action || null, state: snap };
  }

  async listLibraries(sessionId) {
    const state = this._session(sessionId);
    const res = await this._runVh(['--profile', state.profile, 'inspect', 'libs'], {
      timeoutMs: 45000,
    });
    if (!res.reply.ok || !res.reply.data) {
      throw new Error(res.reply.error?.message || 'Failed to list OA libraries');
    }
    const scratchName = state.status?.workspace || '';
    const libs = (res.reply.data.libs || []).map((item) => {
      const name = String(item.name || '');
      const tech = item.tech || null;
      let category = 'user';
      if (scratchName && name === scratchName) {
        category = 'scratch';
      } else if (CADENCE_BUILTIN_LIBS.has(name)) {
        category = 'builtin';
      } else if (
        (tech && tech === name) ||
        /(pdk|tsmc|smic|sky130|gf180|umc|csmc|ihp|asap|freepdk|tech)/i.test(name)
      ) {
        category = 'pdk';
      }
      return { name, tech, category };
    });
    return { libs, scratch: scratchName || null };
  }

  async listCells(sessionId, lib) {
    const state = this._session(sessionId);
    if (!lib) throw new Error('Library name is required');
    const res = await this._runVh(['--profile', state.profile, 'inspect', 'cells', String(lib)], {
      timeoutMs: 30000,
    });
    if (!res.reply.ok || !res.reply.data) {
      throw new Error(res.reply.error?.message || `Failed to list cells in ${lib}`);
    }
    return { lib: String(lib), cells: res.reply.data.cells || [] };
  }

  async wsProjects(sessionId) {
    const state = this._session(sessionId);
    const res = await this._runVh(['--profile', state.profile, 'ws', 'projects'], { timeoutMs: 20000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Failed to list project workspaces');
    }
    return res.reply.data;
  }

  async wsNewProject(sessionId, { name, lib = '', tech = '', cell = '', seedCell = '', noFork = false } = {}) {
    const state = this._session(sessionId);
    const clean = String(name || '').trim();
    if (!clean) throw new Error('Project name is required');
    const args = ['--profile', state.profile, 'ws', 'new', clean];
    if (String(lib || '').trim()) args.push('--lib', String(lib).trim());
    if (String(tech || '').trim()) args.push('--tech', String(tech).trim());
    if (String(cell || '').trim()) args.push('--cell', String(cell).trim());
    if (String(seedCell || '').trim()) args.push('--seed-cell', String(seedCell).trim());
    if (noFork) args.push('--no-fork');
    const res = await this._runVh(args, { timeoutMs: 60000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || `Failed to create project workspace ${clean}`);
    }
    const snap = await this.refreshSession(sessionId);
    this._notify(state.sessionId);
    return { project: res.reply.data, state: snap };
  }

  async wsUseProject(sessionId, name) {
    const state = this._session(sessionId);
    const clean = String(name || '').trim();
    if (!clean) throw new Error('Project name is required');
    const res = await this._runVh(['--profile', state.profile, 'ws', 'use', clean], {
      timeoutMs: 45000,
    });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || `Failed to switch to project ${clean}`);
    }
    const snap = await this.refreshSession(sessionId);
    this._notify(state.sessionId);
    return { project: res.reply.data, state: snap };
  }

  async wsDeleteProject(sessionId, name, { discardScratch = false } = {}) {
    const state = this._session(sessionId);
    const clean = String(name || '').trim();
    if (!clean) throw new Error('Project name is required');
    const args = ['--profile', state.profile, 'ws', 'delete-project', clean];
    if (discardScratch) args.push('--discard-scratch');
    const res = await this._runVh(args, { timeoutMs: 30000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || `Failed to remove project ${clean}`);
    }
    const snap = await this.refreshSession(sessionId);
    this._notify(state.sessionId);
    return { result: res.reply.data, state: snap };
  }

  async wsDiff(sessionId, { cell = '', cells = null, view = '', all = false } = {}) {
    const state = this._session(sessionId);
    const args = ['--profile', state.profile, 'ws', 'diff'];
    const cellList = Array.isArray(cells) ? cells : cell ? [cell] : [];
    for (const c of cellList) {
      if (String(c || '').trim()) args.push('--cell', String(c).trim());
    }
    if (String(view || '').trim()) args.push('--view', String(view).trim());
    if (all) args.push('--all');
    const res = await this._runVh(args, { timeoutMs: 30000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Failed to inspect draft changes');
    }
    return res.reply.data;
  }

  async wsBranches(sessionId) {
    const state = this._session(sessionId);
    const res = await this._runVh(['--profile', state.profile, 'ws', 'branches'], { timeoutMs: 20000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Failed to list Scratch branches');
    }
    return res.reply.data;
  }

  async wsBranch(sessionId, { name, from = '', note = '', stay = false } = {}) {
    const state = this._session(sessionId);
    const clean = String(name || '').trim();
    if (!clean) throw new Error('Branch name is required');
    const args = ['--profile', state.profile, 'ws', 'branch', clean];
    if (String(from || '').trim()) args.push('--from', String(from).trim());
    if (String(note || '').trim()) args.push('--note', String(note).trim());
    if (stay) args.push('--stay');
    const res = await this._runVh(args, { timeoutMs: 45000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || `Failed to create branch ${clean}`);
    }
    const snap = await this.refreshSession(sessionId);
    this._notify(state.sessionId);
    return { branch: res.reply.data, state: snap };
  }

  async wsSwitch(sessionId, name) {
    const state = this._session(sessionId);
    const clean = String(name || '').trim();
    if (!clean) throw new Error('Branch name is required');
    const res = await this._runVh(['--profile', state.profile, 'ws', 'switch', clean], {
      timeoutMs: 45000,
    });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || `Failed to switch to branch ${clean}`);
    }
    const snap = await this.refreshSession(sessionId);
    this._notify(state.sessionId);
    return { switched: res.reply.data, state: snap };
  }

  async wsCompare(sessionId, { branchA, branchB, cell = '', view = '' } = {}) {
    const state = this._session(sessionId);
    const a = String(branchA || '').trim();
    const b = String(branchB || '').trim();
    if (!a || !b) throw new Error('branchA and branchB are required');
    const args = ['--profile', state.profile, 'ws', 'compare', a, b];
    if (String(cell || '').trim()) args.push('--cell', String(cell).trim());
    if (String(view || '').trim()) args.push('--view', String(view).trim());
    const res = await this._runVh(args, { timeoutMs: 30000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || `Failed to compare ${a} vs ${b}`);
    }
    return res.reply.data;
  }

  async wsSnapshots(sessionId) {
    const state = this._session(sessionId);
    const res = await this._runVh(['--profile', state.profile, 'ws', 'snapshots'], { timeoutMs: 20000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Failed to list Scratch checkpoints');
    }
    return res.reply.data;
  }

  async wsSnapshot(sessionId, { label = '', note = '' } = {}) {
    const state = this._session(sessionId);
    const args = ['--profile', state.profile, 'ws', 'snapshot'];
    if (String(label || '').trim()) args.push(String(label).trim());
    if (String(note || '').trim()) args.push('--note', String(note).trim());
    const res = await this._runVh(args, { timeoutMs: 45000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Failed to save Scratch checkpoint');
    }
    const snap = await this.refreshSession(sessionId);
    this._notify(state.sessionId);
    return { snapshot: res.reply.data, state: snap };
  }

  async wsRestore(sessionId, target) {
    const state = this._session(sessionId);
    const clean = String(target || '').trim();
    if (!clean) throw new Error('Checkpoint id or label is required');
    const res = await this._runVh(['--profile', state.profile, 'ws', 'restore', clean], {
      timeoutMs: 45000,
    });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || `Failed to restore checkpoint ${clean}`);
    }
    const snap = await this.refreshSession(sessionId);
    this._notify(state.sessionId);
    return { restored: res.reply.data, state: snap };
  }

  async wsCommit(sessionId, { force = false, cells = null, view = '', keep = false } = {}) {
    const state = this._session(sessionId);
    const args = ['--profile', state.profile, 'ws', 'commit'];
    if (Array.isArray(cells)) {
      for (const c of cells) {
        if (String(c || '').trim()) args.push('--cell', String(c).trim());
      }
    }
    if (String(view || '').trim()) args.push('--view', String(view).trim());
    if (keep) args.push('--keep');
    if (force) args.push('--force');
    const res = await this._runVh(args, { timeoutMs: 60000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Failed to save draft to source library');
    }
    const snap = await this.refreshSession(sessionId, { includeProfiles: true });
    this._notify(state.sessionId);
    return { result: res.reply.data, state: snap };
  }

  async wsRollback(sessionId) {
    const state = this._session(sessionId);
    const res = await this._runVh(['--profile', state.profile, 'ws', 'rollback'], {
      timeoutMs: 30000,
    });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Failed to discard draft');
    }
    const snap = await this.refreshSession(sessionId, { includeProfiles: true });
    this._notify(state.sessionId);
    return { result: res.reply.data, state: snap };
  }

  listSshHosts() {
    return discoverSshHosts();
  }

  _applyHighlightState(state, { lib = '', cell = '', view = '', clear = false, items = [], ts = Date.now() / 1000 } = {}) {
    if (!lib || !cell || !view) return;
    const hKey = `${lib}/${cell}/${view}`;
    if (clear && (!Array.isArray(items) || items.length === 0)) {
      delete state.highlights[hKey];
      return;
    }
    const prev = clear ? [] : state.highlights[hKey]?.items || [];
    state.highlights[hKey] = {
      lib,
      cell,
      view,
      ts,
      items: [...prev, ...(Array.isArray(items) ? items : [])],
    };
  }

  _resolveSessionCwd(state) {
    if (!state.cwd && typeof this.resolveCwd === 'function') {
      try {
        const resolved = this.resolveCwd(state.sessionId);
        if (resolved) state.cwd = resolved;
      } catch {
        // ignore
      }
    }
    return state.cwd || process.cwd();
  }

  async getSelection(sessionId) {
    const state = this._session(sessionId);
    const res = await this._runVh(['--profile', state.profile, 'daemon', 'selection'], {
      timeoutMs: 15000,
    });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Failed to read Virtuoso selection');
    }
    return res.reply.data;
  }

  async highlight(
    sessionId,
    {
      lib,
      cell,
      view = 'layout',
      items = null,
      inst = null,
      net = null,
      bbox = null,
      color = 'cyan',
      label = '',
      append = false,
      zoom = false,
      crossProbe = false,
      clear = false,
    } = {},
  ) {
    const state = this._session(sessionId);
    if (!lib || !cell) throw new Error('lib and cell are required for highlight');
    const args = ['--profile', state.profile, 'daemon', 'highlight', String(lib), String(cell), String(view || 'layout')];
    if (clear && (!items || items.length === 0) && !inst && !net && !bbox) {
      args.push('--clear');
    } else {
      if (Array.isArray(items) && items.length > 0) {
        args.push('--items-json', JSON.stringify(items));
      }
      const instList = Array.isArray(inst) ? inst : inst ? [inst] : [];
      for (const item of instList) {
        if (String(item || '').trim()) args.push('--inst', String(item).trim());
      }
      const netList = Array.isArray(net) ? net : net ? [net] : [];
      for (const item of netList) {
        if (String(item || '').trim()) args.push('--net', String(item).trim());
      }
      if (Array.isArray(bbox) && bbox.length === 4 && bbox.every((v) => typeof v === 'number')) {
        args.push('--bbox', bbox.join(','));
      } else if (typeof bbox === 'string' && bbox.trim()) {
        args.push('--bbox', bbox.trim());
      }
      if (color) args.push('--color', String(color));
      if (label) args.push('--label', String(label));
      if (append) args.push('--append');
      if (zoom) args.push('--zoom');
    }
    if (crossProbe) args.push('--cross-probe');
    const res = await this._runVh(args, { timeoutMs: 30000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Highlight failed');
    }
    const data = res.reply.data || {};
    if (data.cleared) {
      this._applyHighlightState(state, { lib, cell, view, clear: true, items: [] });
      if (crossProbe && (view === 'schematic' || view === 'layout')) {
        this._applyHighlightState(state, {
          lib,
          cell,
          view: view === 'schematic' ? 'layout' : 'schematic',
          clear: true,
          items: [],
        });
      }
    } else {
      this._applyHighlightState(state, {
        lib: data.lib || lib,
        cell: data.cell || cell,
        view: data.view || view,
        clear: !append,
        items: data.items || [],
      });
      if (data.counterpart && data.counterpart.view) {
        this._applyHighlightState(state, {
          lib: data.counterpart.lib || lib,
          cell: data.counterpart.cell || cell,
          view: data.counterpart.view,
          clear: !append,
          items: data.counterpart.items || [],
        });
      }
    }
    const snap = this.snapshot(sessionId);
    this._notify(state.sessionId);
    return { result: data, state: snap };
  }

  async clearHighlight(sessionId, { lib, cell, view = 'layout', crossProbe = true } = {}) {
    const state = this._session(sessionId);
    if (!lib || !cell) {
      // Clear all tracked highlights across active cellviews
      const entries = Object.values(state.highlights || {});
      for (const h of entries) {
        if (h.lib && h.cell && h.view) {
          try {
            await this.highlight(sessionId, { lib: h.lib, cell: h.cell, view: h.view, clear: true, crossProbe: false });
          } catch {
            // ignore individual clear failures
          }
        }
      }
      state.highlights = {};
      const snap = this.snapshot(sessionId);
      this._notify(state.sessionId);
      return { cleared: true, state: snap };
    }
    return this.highlight(sessionId, { lib, cell, view, clear: true, crossProbe });
  }

  async queryRegion(sessionId, { lib, cell, view = 'layout', bbox } = {}) {
    const state = this._session(sessionId);
    if (!lib || !cell || !bbox) throw new Error('lib, cell, and bbox are required for queryRegion');
    const bboxStr = Array.isArray(bbox) ? bbox.map((v) => String(v)).join(',') : String(bbox);
    const res = await this._runVh(
      ['--profile', state.profile, 'inspect', 'region', String(lib), String(cell), String(view || 'layout'), '--bbox', bboxStr],
      { timeoutMs: 25000 },
    );
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Spatial region query failed');
    }
    return res.reply.data;
  }

  async crossProbe(
    sessionId,
    { lib, cell, inst = '', net = '', view = '', highlight = true, zoom = true, color = 'cyan' } = {},
  ) {
    const state = this._session(sessionId);
    if (!lib || !cell) throw new Error('lib and cell are required for crossProbe');
    const args = ['--profile', state.profile, 'inspect', 'crossprobe', String(lib), String(cell)];
    if (String(inst || '').trim()) args.push('--inst', String(inst).trim());
    if (String(net || '').trim()) args.push('--net', String(net).trim());
    const res = await this._runVh(args, { timeoutMs: 25000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Cross-probe lookup failed');
    }
    const data = res.reply.data || {};
    let highlightRes = null;
    if (highlight && data.query?.matched) {
      const targetView =
        view ||
        (data.has_layout ? 'layout' : data.has_schematic ? 'schematic' : '');
      if (targetView) {
        try {
          if (data.query.kind === 'inst') {
            const label = data.query.schematic_inst?.name || data.query.normalized || String(inst);
            const targetNames =
              targetView === 'layout'
                ? (data.query.layout_insts || []).map((e) => e.name).filter(Boolean)
                : [data.query.schematic_inst?.name || data.query.normalized].filter(Boolean);
            if (targetNames.length > 0) {
              highlightRes = await this.highlight(sessionId, {
                lib,
                cell,
                view: targetView,
                inst: targetNames,
                color,
                label,
                zoom,
                crossProbe: true,
              });
            }
          } else if (data.query.kind === 'net' && data.query.net) {
            highlightRes = await this.highlight(sessionId, {
              lib,
              cell,
              view: targetView,
              net: data.query.net,
              color,
              label: data.query.net,
              zoom,
              crossProbe: true,
            });
          }
        } catch {
          // Cross-probe mapping still returned even if GUI highlight is unavailable
        }
      }
    }
    return {
      crossprobe: data,
      highlight: highlightRes?.result || null,
      state: highlightRes?.state || this.snapshot(sessionId),
    };
  }

  saveReviewCrop(sessionId, { dataUrl, prefix = 'region' } = {}) {
    const state = this._session(sessionId);
    const raw = String(dataUrl || '');
    const m = /^data:image\/png;base64,([A-Za-z0-9+/=]+)$/.exec(raw);
    if (!m) {
      throw new Error('Expected a valid base64 PNG dataUrl');
    }
    const buf = Buffer.from(m[1], 'base64');
    if (buf.length === 0 || buf.length > MAX_PNG_BYTES) {
      throw new Error('Invalid or oversized review crop PNG');
    }
    const cwd = this._resolveSessionCwd(state);
    const cacheDir = join(cwd, '.vh_cache');
    mkdirSync(cacheDir, { recursive: true, mode: 0o700 });
    const safePrefix = String(prefix || 'region').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 24) || 'region';
    const stamp = Date.now();
    const tag = createHash('sha1').update(buf).digest('hex').slice(0, 8);
    const name = `review_crop_${safePrefix}_${stamp}_${tag}.png`;
    const full = join(cacheDir, name);
    writeFileSync(full, buf);
    return { path: full, name, bytes: buf.length };
  }

  async focusView(sessionId, { lib, cell, view, inst, bbox } = {}) {
    const state = this._session(sessionId);
    const args = ['--profile', state.profile, 'daemon', 'focus', lib, cell, view];
    if (inst) args.push('--inst', inst);
    if (Array.isArray(bbox) && bbox.length === 4) {
      args.push('--bbox', bbox.map((v) => String(v)).join(','));
    } else if (typeof bbox === 'string' && bbox.trim()) {
      args.push('--bbox', bbox.trim());
    }
    const res = await this._runVh(args, { timeoutMs: 30000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Focus view failed');
    }
    const snap = await this.refreshSession(sessionId);
    this._notify(state.sessionId);
    return snap;
  }

  async getWaveData(sessionId, { runId, signals, analysis, window, compare, mode, xScale, overlay } = {}) {
    const state = this._session(sessionId);
    if (!runId || !signals) throw new Error('runId and signals are required');
    const args = [
      '--profile',
      state.profile,
      'snap',
      'wave',
      String(runId),
      String(signals),
      '--format',
      'json',
    ];
    if (analysis) args.push('--analysis', String(analysis));
    if (window) args.push('--window', String(window));
    if (compare) args.push('--compare', String(compare));
    if (mode) args.push('--mode', String(mode));
    if (xScale) args.push('--x-scale', String(xScale));
    if (overlay) args.push('--overlay');
    const res = await this._runVh(args, { timeoutMs: 25000 });
    if (!res.reply.ok || !res.reply.data) {
      throw new Error(res.reply.error?.message || 'Failed to load interactive wave data');
    }
    return res.reply.data;
  }

  async runDoctor(sessionId) {
    const state = this._session(sessionId);
    const res = await this._runVh(['--profile', state.profile, 'daemon', 'doctor'], { timeoutMs: 15000 });
    if (!res.reply.ok) {
      throw new Error(res.reply.error?.message || 'Doctor check failed');
    }
    return res.reply.data;
  }

  isHumanControlFor(sessionId) {
    const state = this.sessions.get(String(sessionId || 'default'));
    return state?.status?.control_mode === 'human' && state?.status?.controller === state.sessionId;
  }

  isInspectBrowseAllowed(sessionId) {
    const state = this.sessions.get(String(sessionId || 'default'));
    if (!state || state.detached || !state.status?.running) return false;
    // Allow safe read-only pointer/navigation in Agent mode (Virtuoso window is ?mode "r")
    return state.status.control_mode !== 'human' && state.status.display_mode === 'gui';
  }

  async openDisplayTunnel(sessionId) {
    const state = this._session(sessionId);
    const profile = state.profile;
    let entry = this.tunnels.get(profile);

    if (!entry) {
      const plan = this._spawnPlan(['--profile', profile, 'daemon', 'display', 'tunnel', '--ensure']);
      const child = spawn(plan.command, plan.argv, {
        stdio: ['pipe', 'pipe', 'pipe'],
        env: plan.env,
        shell: plan.shell,
        windowsHide: true,
      });
      child.stdin?.on('error', () => {});
      child.stdout?.on('error', () => {});
      child.stderr?.on('error', () => {});

      let closed = false;
      const cleanup = () => {
        if (closed) return;
        closed = true;
        if (this.tunnels.get(profile) === entry) {
          this.tunnels.delete(profile);
        }
        try {
          if (child.stdin && !child.stdin.destroyed && !child.stdin.writableEnded) {
            child.stdin.end();
          }
        } catch {
          // ignore
        }
        setTimeout(() => {
          try {
            if (!child.killed) child.kill('SIGTERM');
          } catch {
            // ignore
          }
        }, 1500).unref();
      };

      const ready = new Promise((resolveReady, rejectReady) => {
        let outBuf = '';
        let errBuf = '';
        let settled = false;
        const timer = setTimeout(() => {
          if (!settled) {
            settled = true;
            cleanup();
            rejectReady(new Error(`Display tunnel timed out: ${errBuf.trim() || 'no response'}`));
          }
        }, 90000);

        child.stderr.on('data', (chunk) => {
          errBuf += chunk.toString('utf8');
        });
        child.stdout.on('data', (chunk) => {
          if (settled) return;
          outBuf += chunk.toString('utf8');
          const nl = outBuf.indexOf('\n');
          if (nl < 0) return;
          const line = outBuf.slice(0, nl).trim();
          settled = true;
          clearTimeout(timer);
          try {
            const msg = JSON.parse(line);
            if (!msg.ok || !msg.data?.local_socket) {
              cleanup();
              rejectReady(new Error(msg.error?.message || 'Display tunnel failed'));
              return;
            }
            resolveReady(msg.data);
          } catch (exc) {
            cleanup();
            rejectReady(exc);
          }
        });
        child.on('error', (exc) => {
          if (!settled) {
            settled = true;
            clearTimeout(timer);
            cleanup();
            rejectReady(exc);
          }
        });
        child.on('exit', (code) => {
          cleanup();
          if (!settled) {
            settled = true;
            clearTimeout(timer);
            rejectReady(new Error(`Display tunnel exited (${code}): ${errBuf.trim()}`));
          }
        });
      });

      entry = { refs: 0, ready, close: cleanup };
      this.tunnels.set(profile, entry);
    }

    entry.refs += 1;
    try {
      const info = await entry.ready;
      let released = false;
      return {
        localSocket: info.local_socket,
        info,
        release: () => {
          if (released) return;
          released = true;
          entry.refs -= 1;
          if (entry.refs <= 0) {
            entry.close();
          }
        },
      };
    } catch (err) {
      entry.refs -= 1;
      if (entry.refs <= 0) entry.close();
      throw err;
    }
  }

  snapshot(sessionId) {
    const state = this._session(sessionId);
    const daemonVersion = state.status?.version || null;
    const versionMismatch = Boolean(
      state.daemonOutdated ||
        (state.vhVersion && daemonVersion && state.vhVersion !== daemonVersion),
    );
    let sessionInfo = null;
    if (typeof this.resolveSessionInfo === 'function') {
      try {
        sessionInfo = this.resolveSessionInfo(state.sessionId) || null;
      } catch {
        sessionInfo = null;
      }
    }
    return {
      sessionId: state.sessionId,
      vhAvailable: state.vhAvailable,
      vhVersion: state.vhVersion,
      daemonVersion,
      daemonOutdated: Boolean(state.daemonOutdated),
      versionMismatch,
      lastError: state.lastError,
      profile: state.profile,
      detached: Boolean(state.detached),
      profiles: state.profiles,
      sshHosts: discoverSshHosts(),
      hasActiveAgent: Boolean(sessionInfo?.hasActiveAgent),
      presetId: sessionInfo?.presetId || null,
      isVirtuosoPreset:
        sessionInfo?.isVirtuosoPreset !== undefined ? sessionInfo.isVirtuosoPreset : null,
      status: state.status,
      jobs: state.jobs,
      stageMode: state.stageMode,
      activeStageKind: state.stageMode === 'auto' ? state.activeStageKind : state.stageMode,
      frames: state.frames,
      highlights: state.highlights || {},
    };
  }

  subscribe(sessionId, listener) {
    const key = String(sessionId || 'default');
    let set = this.subscribers.get(key);
    if (!set) {
      set = new Set();
      this.subscribers.set(key, set);
    }
    set.add(listener);
    this._ensurePoller();
    return () => {
      set.delete(listener);
      if (set.size === 0) this.subscribers.delete(key);
      this._maybeStopPoller();
    };
  }

  _notify(sessionId) {
    const key = String(sessionId || 'default');
    const set = this.subscribers.get(key);
    if (!set || set.size === 0) return;
    const snap = this.snapshot(key);
    for (const listener of [...set]) {
      try {
        listener(snap);
      } catch {
        // ignore subscriber errors
      }
    }
  }

  _ensurePoller() {
    if (this.disposed || this.pollTimer) return;
    this.pollTimer = setInterval(() => {
      this._pollTick().catch(() => {});
    }, POLL_INTERVAL_MS);
    this.pollTimer.unref?.();
  }

  _maybeStopPoller() {
    const hasTracked = [...this.trackedRuns.values()].some((r) => !r.woke);
    if (this.subscribers.size === 0 && !hasTracked && this.pollTimer) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
  }

  async _pollTick() {
    if (this.disposed) return;
    const activeIds = new Set(this.subscribers.keys());
    for (const tracked of this.trackedRuns.values()) {
      if (!tracked.woke) activeIds.add(tracked.sessionId);
    }
    for (const sessionId of activeIds) {
      const state = this.sessions.get(sessionId);
      if (state?.detached) continue;
      const before = JSON.stringify(this.snapshot(sessionId));
      await this.refreshSession(sessionId);
      const after = JSON.stringify(this.snapshot(sessionId));
      if (before !== after) {
        this._notify(sessionId);
      }
    }
    this._maybeStopPoller();
  }

  dispose() {
    this.disposed = true;
    if (this.pollTimer) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
    for (const entry of this.tunnels.values()) {
      entry.close();
    }
    this.tunnels.clear();
    this.subscribers.clear();
    this.trackedRuns.clear();
    this.artifacts.clear();
  }
}

let activeHostService = null;

export function setActiveHostService(service) {
  activeHostService = service;
  try {
    globalThis[HOST_SERVICE_SYMBOL] = service;
  } catch {
    // ignore
  }
}

export function getActiveHostService() {
  if (activeHostService) return activeHostService;
  try {
    return globalThis[HOST_SERVICE_SYMBOL] || null;
  } catch {
    return null;
  }
}
