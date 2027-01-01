/**
 * DeepSeek Harness Client plugin for Cadence Virtuoso (Cadence-Designer-First UX):
 * - Full-width 3rd conversation view ("实时画布" / "Live Stage") + optional right-sidebar split tab
 * - Zero-CLI guided server connection (auto-discovers ~/.ssh/config + saved projects)
 * - Real Cadence Virtuoso live canvas via @novnc/novnc RFB with one-click Take Over & Save-on-Handback
 * - Built-in visual Library Manager browser, Draft Copy (Scratch) diff/commit/discard, and Health Check
 * - Publication-grade interactive Bode / oscilloscope viewer with PNG & CSV export
 */

import React, { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import RFB from '@novnc/novnc';
import { InteractiveWaveViewport } from './wave-viewer.jsx';
import {
  FloatingSelectionPill,
  HighlightSvgOverlay,
  ReviewComposerBar,
  matchHighlightsForMeta,
} from './review-composer.jsx';
import {
  DoctorOverlay,
  DraftManagerOverlay,
  LibraryBrowserOverlay,
  NewProjectOverlay,
} from './drawers.jsx';
import {
  detectLang,
  formatJobTitle,
  getTranslator,
  translateError,
} from './i18n.js';

const LIVE_TAB_ID = '@local/virtuoso-harness';
const LIVE_TAB_KIND = 'virtuoso-live';
const LIVE_VIEW_ID = 'virtuoso-live';
const CHANNEL = '/virtuoso';

const EMPTY_STATE = Object.freeze({
  sessionId: 'default',
  vhAvailable: null,
  vhVersion: null,
  daemonVersion: null,
  versionMismatch: false,
  daemonOutdated: false,
  lastError: null,
  profile: 'default',
  detached: false,
  profiles: [],
  sshHosts: [],
  hasActiveAgent: false,
  presetId: null,
  isVirtuosoPreset: null,
  status: null,
  jobs: [],
  stageMode: 'auto',
  activeStageKind: 'virtuoso',
  frames: [],
  highlights: {},
});

/**
 * Wraps DSH's ConnectionWebSocket into the raw-channel shape noVNC's Websock.attach() requires.
 */
class NoVncSocketAdapter {
  constructor(raw) {
    this._raw = raw;
    this._binaryType = 'arraybuffer';
    this._onopen = null;
    this._onmessage = null;
    this._onclose = null;
    this._onerror = null;

    if ('binaryType' in raw) {
      try {
        raw.binaryType = 'arraybuffer';
      } catch {
        // ignore
      }
    }

    raw.addEventListener('open', (e) => {
      if (typeof this._onopen === 'function') this._onopen(e);
    });
    raw.addEventListener('close', (e) => {
      if (typeof this._onclose === 'function') this._onclose(e);
    });
    raw.addEventListener('error', (e) => {
      if (typeof this._onerror === 'function') this._onerror(e);
    });
    raw.addEventListener('message', (e) => {
      const handler = this._onmessage;
      if (typeof handler !== 'function') return;
      const data = e?.data;
      if (typeof Blob !== 'undefined' && data instanceof Blob) {
        data.arrayBuffer().then((buf) => handler({ data: buf })).catch(() => {});
      } else {
        handler(e);
      }
    });
  }

  get readyState() { return this._raw.readyState; }
  get protocol() { return this._raw.protocol || 'binary'; }
  get bufferedAmount() { return typeof this._raw.bufferedAmount === 'number' ? this._raw.bufferedAmount : 0; }
  get binaryType() { return this._binaryType; }
  set binaryType(val) {
    this._binaryType = val;
    if ('binaryType' in this._raw) {
      try {
        this._raw.binaryType = val;
      } catch {
        // ignore
      }
    }
  }
  get onopen() { return this._onopen; }
  set onopen(fn) { this._onopen = fn; }
  get onmessage() { return this._onmessage; }
  set onmessage(fn) { this._onmessage = fn; }
  get onclose() { return this._onclose; }
  set onclose(fn) { this._onclose = fn; }
  get onerror() { return this._onerror; }
  set onerror(fn) { this._onerror = fn; }
  send(data) { this._raw.send(data); }
  close(code, reason) { this._raw.close(code, reason); }
}

function createVirtuosoClientStore(ctx) {
  const entries = new Map();
  const artifactCache = new Map();

  function getEntry(sessionId) {
    const key = String(sessionId || 'default');
    let entry = entries.get(key);
    if (!entry) {
      entry = {
        sessionId: key,
        snapshot: { ...EMPTY_STATE, sessionId: key },
        listeners: new Set(),
        ws: null,
        reconnectTimer: null,
        disposed: false,
      };
      entries.set(key, entry);
    }
    return entry;
  }

  function publish(entry, nextState) {
    if (!nextState || typeof nextState !== 'object') return;
    entry.snapshot = nextState;
    for (const listener of [...entry.listeners]) {
      try {
        listener();
      } catch {
        // ignore
      }
    }
  }

  async function rpc(endpoint, payload) {
    const res = await ctx.connection.rpc.call(CHANNEL, endpoint, payload);
    if (!res.ok) {
      throw new Error(res.error?.message || `RPC ${endpoint} failed`);
    }
    return res.value;
  }

  async function refresh(sessionId, includeProfiles = false) {
    const entry = getEntry(sessionId);
    try {
      const next = await rpc('state', { sessionId: entry.sessionId, includeProfiles });
      publish(entry, next);
      return next;
    } catch (err) {
      publish(entry, {
        ...entry.snapshot,
        lastError: err?.message || String(err),
      });
      return entry.snapshot;
    }
  }

  function connectEvents(entry) {
    if (entry.disposed || entry.listeners.size === 0 || entry.ws) return;
    try {
      const ws = ctx.connection.openWebSocket(
        `/ws/virtuoso-events?sessionId=${encodeURIComponent(entry.sessionId)}`,
      );
      entry.ws = ws;
      ws.addEventListener('message', (evt) => {
        try {
          const msg = JSON.parse(String(evt.data || ''));
          if (msg?.type === 'state' && msg.state) {
            publish(entry, msg.state);
          }
        } catch {
          // ignore
        }
      });
      ws.addEventListener('close', () => {
        if (entry.ws === ws) entry.ws = null;
        if (!entry.disposed && entry.listeners.size > 0 && !entry.reconnectTimer) {
          entry.reconnectTimer = setTimeout(() => {
            entry.reconnectTimer = null;
            connectEvents(entry);
          }, 2500);
        }
      });
      ws.addEventListener('error', () => {
        try {
          ws.close();
        } catch {
          // ignore
        }
      });
    } catch {
      // Fallback to RPC pull on reset
    }
  }

  function disconnectEvents(entry) {
    if (entry.reconnectTimer) {
      clearTimeout(entry.reconnectTimer);
      entry.reconnectTimer = null;
    }
    if (entry.ws) {
      try {
        entry.ws.close(1000, 'unsubscribed');
      } catch {
        // ignore
      }
      entry.ws = null;
    }
  }

  const offReset = ctx.on('connection/reset', () => {
    for (const entry of entries.values()) {
      if (entry.listeners.size > 0) {
        disconnectEvents(entry);
        connectEvents(entry);
        void refresh(entry.sessionId, true);
      }
    }
  });

  return {
    observe(sessionId) {
      const entry = getEntry(sessionId);
      return {
        getSnapshot: () => entry.snapshot,
        subscribe: (listener) => {
          entry.listeners.add(listener);
          if (entry.listeners.size === 1) {
            connectEvents(entry);
            void refresh(entry.sessionId, true);
          }
          return () => {
            entry.listeners.delete(listener);
            if (entry.listeners.size === 0) {
              disconnectEvents(entry);
            }
          };
        },
      };
    },

    refresh,

    async selectProfile(sessionId, profile) {
      const entry = getEntry(sessionId);
      const next = await rpc('selectProfile', { sessionId: entry.sessionId, profile });
      publish(entry, next);
      return next;
    },

    async detach(sessionId) {
      const entry = getEntry(sessionId);
      const next = await rpc('detach', { sessionId: entry.sessionId });
      publish(entry, next);
      return next;
    },

    async removeProfile(sessionId, profile) {
      const entry = getEntry(sessionId);
      const next = await rpc('removeProfile', { sessionId: entry.sessionId, profile });
      publish(entry, next);
      return next;
    },

    async stopDaemon(sessionId) {
      const entry = getEntry(sessionId);
      const next = await rpc('stopDaemon', { sessionId: entry.sessionId });
      publish(entry, next);
      return next;
    },

    async connectTarget(sessionId, opts) {
      const entry = getEntry(sessionId);
      const next = await rpc('connect', { sessionId: entry.sessionId, ...opts });
      publish(entry, next);
      return next;
    },

    async askAgentSetup(sessionId, opts) {
      const entry = getEntry(sessionId);
      return rpc('askAgentSetup', { sessionId: entry.sessionId, lang: detectLang(), ...opts });
    },

    async askAgentPrompt(sessionId, prompt) {
      const entry = getEntry(sessionId);
      return rpc('askAgentPrompt', { sessionId: entry.sessionId, prompt });
    },

    async setStageMode(sessionId, mode) {
      const entry = getEntry(sessionId);
      const next = await rpc('setStageMode', { sessionId: entry.sessionId, mode });
      publish(entry, next);
      return next;
    },

    async setMode(sessionId, opts) {
      const entry = getEntry(sessionId);
      const next = await rpc('setMode', { sessionId: entry.sessionId, ...opts });
      publish(entry, next);
      return next;
    },

    async switchToGui(sessionId) {
      const entry = getEntry(sessionId);
      const next = await rpc('switchToGui', { sessionId: entry.sessionId });
      publish(entry, next);
      return next;
    },

    async guiAction(sessionId, action) {
      const entry = getEntry(sessionId);
      const res = await rpc('guiAction', { sessionId: entry.sessionId, action });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async focusView(sessionId, opts) {
      const entry = getEntry(sessionId);
      const next = await rpc('focusView', { sessionId: entry.sessionId, ...opts });
      publish(entry, next);
      return next;
    },

    async listLibs(sessionId) {
      return rpc('listLibs', { sessionId: String(sessionId || 'default') });
    },

    async listCells(sessionId, lib) {
      return rpc('listCells', { sessionId: String(sessionId || 'default'), lib });
    },

    async wsProjects(sessionId) {
      return rpc('wsProjects', { sessionId: String(sessionId || 'default') });
    },

    async wsNewProject(sessionId, opts) {
      const entry = getEntry(sessionId);
      const res = await rpc('wsNewProject', { sessionId: entry.sessionId, ...(opts || {}) });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async wsUseProject(sessionId, name) {
      const entry = getEntry(sessionId);
      const res = await rpc('wsUseProject', { sessionId: entry.sessionId, name });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async wsDeleteProject(sessionId, name, opts) {
      const entry = getEntry(sessionId);
      const res = await rpc('wsDeleteProject', {
        sessionId: entry.sessionId,
        name,
        ...(opts || {}),
      });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async wsDiff(sessionId, opts) {
      return rpc('wsDiff', { sessionId: String(sessionId || 'default'), ...(opts || {}) });
    },

    async wsBranches(sessionId) {
      return rpc('wsBranches', { sessionId: String(sessionId || 'default') });
    },

    async wsBranch(sessionId, opts) {
      const entry = getEntry(sessionId);
      const res = await rpc('wsBranch', { sessionId: entry.sessionId, ...(opts || {}) });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async wsSwitch(sessionId, name) {
      const entry = getEntry(sessionId);
      const res = await rpc('wsSwitch', { sessionId: entry.sessionId, name });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async wsCompare(sessionId, opts) {
      return rpc('wsCompare', { sessionId: String(sessionId || 'default'), ...(opts || {}) });
    },

    async wsSnapshots(sessionId) {
      return rpc('wsSnapshots', { sessionId: String(sessionId || 'default') });
    },

    async wsSnapshot(sessionId, opts) {
      const entry = getEntry(sessionId);
      const res = await rpc('wsSnapshot', { sessionId: entry.sessionId, ...(opts || {}) });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async wsRestore(sessionId, target) {
      const entry = getEntry(sessionId);
      const res = await rpc('wsRestore', { sessionId: entry.sessionId, target });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async wsCommit(sessionId, opts) {
      const entry = getEntry(sessionId);
      const res = await rpc('wsCommit', { sessionId: entry.sessionId, ...(opts || {}) });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async wsRollback(sessionId) {
      const entry = getEntry(sessionId);
      const res = await rpc('wsRollback', { sessionId: entry.sessionId });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async runDoctor(sessionId) {
      return rpc('doctor', { sessionId: String(sessionId || 'default') });
    },

    async getSelection(sessionId) {
      return rpc('getSelection', { sessionId: String(sessionId || 'default') });
    },

    async highlight(sessionId, opts) {
      const entry = getEntry(sessionId);
      const res = await rpc('highlight', { sessionId: entry.sessionId, ...(opts || {}) });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async clearHighlight(sessionId, opts) {
      const entry = getEntry(sessionId);
      const res = await rpc('clearHighlight', { sessionId: entry.sessionId, ...(opts || {}) });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async queryRegion(sessionId, opts) {
      return rpc('queryRegion', { sessionId: String(sessionId || 'default'), ...(opts || {}) });
    },

    async crossProbe(sessionId, opts) {
      const entry = getEntry(sessionId);
      const res = await rpc('crossProbe', { sessionId: entry.sessionId, ...(opts || {}) });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async askReview(sessionId, opts) {
      const entry = getEntry(sessionId);
      const res = await rpc('askReview', { sessionId: entry.sessionId, ...(opts || {}) });
      if (res?.state) publish(entry, res.state);
      return res;
    },

    async getArtifact(sessionId, artifactId) {
      const cacheKey = `${sessionId}:${artifactId}`;
      if (artifactCache.has(cacheKey)) return artifactCache.get(cacheKey);
      const val = await rpc('artifact', { sessionId: String(sessionId || 'default'), artifactId });
      artifactCache.set(cacheKey, val);
      return val;
    },

    async getWaveData(sessionId, spec) {
      const cacheKey = `wave:${sessionId}:${JSON.stringify(spec || {})}`;
      if (artifactCache.has(cacheKey)) return artifactCache.get(cacheKey);
      const val = await rpc('waveData', { sessionId: String(sessionId || 'default'), ...(spec || {}) });
      artifactCache.set(cacheKey, val);
      return val;
    },

    openVncSocket(sessionId) {
      return ctx.connection.openWebSocket(
        `/ws/virtuoso-vnc?sessionId=${encodeURIComponent(String(sessionId || 'default'))}`,
      );
    },

    dispose() {
      offReset?.();
      for (const entry of entries.values()) {
        entry.disposed = true;
        disconnectEvents(entry);
      }
      entries.clear();
      artifactCache.clear();
    },
  };
}

function useVirtuosoState(store, sessionId) {
  const source = useMemo(() => store.observe(sessionId), [store, sessionId]);
  return useSyncExternalStore(source.subscribe, source.getSnapshot, source.getSnapshot);
}

function formatTimeShort(tsSec) {
  if (!tsSec) return '';
  try {
    const d = new Date(tsSec * 1000);
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch {
    return '';
  }
}

async function copyText(text) {
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // ignore
  }
  return false;
}

/** Format chart/snapshot tab title cleanly for Cadence designers */
function friendlyFrameTitle(frame, lang) {
  const zh = lang === 'zh';
  if (!frame) return '';
  if (frame.kind === 'review.card') {
    const raw = String(frame.card?.title || frame.title || '').trim();
    return `${zh ? '评审' : 'Review'} · ${raw || (zh ? '指标卡' : 'Scorecard')}`;
  }
  if (frame.kind === 'artifact') {
    const raw = String(frame.title || '').replace(/\.png$/i, '').trim();
    const isAutoName = /^(wave|layout|schematic|snap)[_-]?[0-9a-f]{4,}$/i.test(raw) || raw === '';
    if (frame.subkind === 'wave' || frame.waveSpec) {
      const sig = frame.waveSpec?.signals ? String(frame.waveSpec.signals) : '';
      const label = !isAutoName ? raw : sig || (zh ? '仿真曲线' : 'Plot');
      return `${zh ? '波形' : 'Wave'} · ${label}`;
    }
    if (frame.subkind === 'layout') {
      const label = !isAutoName ? raw : (zh ? '版图视图' : 'Layout');
      return `${zh ? '版图' : 'Layout'} · ${label}`;
    }
    if (frame.subkind === 'schematic') {
      const label = !isAutoName ? raw : (zh ? '原理图' : 'Schematic');
      return `${zh ? '原理图' : 'Schematic'} · ${label}`;
    }
    return `${zh ? '切图' : 'Snap'} · ${isAutoName ? (zh ? '设计图' : 'Image') : raw}`;
  }
  if (frame.kind === 'snap.wave') {
    const sig = frame.data?.signals ? String(frame.data.signals) : (zh ? '仿真曲线' : 'Plot');
    return `${zh ? '波形' : 'Wave'} · ${sig}`;
  }
  if (frame.kind === 'snap.schematic') {
    const cell = frame.data?.cell ? String(frame.data.cell) : (zh ? '原理图' : 'Schematic');
    return `${zh ? '原理图' : 'Schematic'} · ${cell}`;
  }
  if (frame.kind === 'snap.layout') {
    const cell = frame.data?.cell ? String(frame.data.cell) : (zh ? '版图' : 'Layout');
    return `${zh ? '版图' : 'Layout'} · ${cell}`;
  }
  if (frame.kind === 'sim.done') {
    return formatJobTitle(frame.data, lang);
  }
  return frame.title;
}

function VirtuosoGlyph({ size = 16 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="4" y="4" width="16" height="16" rx="3" stroke="currentColor" strokeWidth="1.75" />
      <path d="M8 9.5h4.5v5H16" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="8" cy="9.5" r="1.4" fill="currentColor" />
      <circle cx="16" cy="14.5" r="1.4" fill="currentColor" />
    </svg>
  );
}

/** AI-First Zero-CLI Connect Hub (Hero Guided Setup -> Saved Environments -> Collapsed Manual Form) */
function QuickConnectBox({
  sessionId,
  store,
  sshHosts = [],
  profiles = [],
  detached = false,
  offlineProfile = null,
  offlineError = null,
  initialCopyPrompt = null,
  defaultManualOpen = false,
  compact = false,
  inModal = false,
  onRetry,
  onDone,
}) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const [selectedHost, setSelectedHost] = useState(() => (sshHosts[0]?.alias ? sshHosts[0].alias : '__manual__'));
  const [manualHost, setManualHost] = useState('');
  const [workDir, setWorkDir] = useState('');
  const [showManual, setShowManual] = useState(Boolean(defaultManualOpen));
  const [busy, setBusy] = useState(false);
  const [errMsg, setErrMsg] = useState(null);
  const [infoMsg, setInfoMsg] = useState(null);
  const [copyPrompt, setCopyPrompt] = useState(initialCopyPrompt || null);
  const [copied, setCopied] = useState(false);
  const [showHelp, setShowHelp] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(null);

  useEffect(() => {
    if (initialCopyPrompt) {
      setCopyPrompt(initialCopyPrompt);
      setCopied(false);
    }
  }, [initialCopyPrompt]);

  useEffect(() => {
    if (selectedHost === '__manual__' && !manualHost && sshHosts.length > 0) {
      setSelectedHost(sshHosts[0].alias);
    }
  }, [sshHosts, selectedHost, manualHost]);

  const effectiveHost = selectedHost === '__manual__' ? manualHost.trim() : selectedHost;

  const onDirectConnect = async () => {
    setBusy(true);
    setErrMsg(null);
    setInfoMsg(null);
    setCopyPrompt(null);
    try {
      await store.connectTarget(sessionId, { host: effectiveHost || 'local', workDir: workDir.trim() });
      onDone?.();
    } catch (err) {
      setErrMsg(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const onAskAi = async () => {
    setBusy(true);
    setErrMsg(null);
    setInfoMsg(null);
    setCopyPrompt(null);
    setCopied(false);
    try {
      // Only pass host/workDir when the user explicitly opened and filled the manual form
      const res = await store.askAgentSetup(sessionId, {
        host: showManual ? effectiveHost : '',
        workDir: showManual ? workDir.trim() : '',
      });
      if (res?.delivered) {
        setInfoMsg(t.connectSentChat);
        onDone?.();
      } else if (res?.suggestedPrompt) {
        setCopyPrompt(res.suggestedPrompt);
      }
    } catch (err) {
      setErrMsg(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const onPickSaved = async (profileName) => {
    setBusy(true);
    setErrMsg(null);
    setInfoMsg(null);
    setConfirmDelete(null);
    try {
      await store.selectProfile(sessionId, profileName);
      onDone?.();
    } catch (err) {
      setErrMsg(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const onDeleteSaved = async (profileName) => {
    setBusy(true);
    setErrMsg(null);
    try {
      await store.removeProfile(sessionId, profileName);
      setConfirmDelete(null);
    } catch (err) {
      setErrMsg(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className={compact || inModal ? '' : 'vh-connect-card'}
      style={compact || inModal ? { display: 'flex', flexDirection: 'column', gap: inModal ? 9 : 6 } : undefined}
    >
      {!compact && !inModal && <div className="vh-empty-title" style={{ fontSize: 15 }}>{t.connectTitle}</div>}

      {!compact && offlineProfile && (
        <div className="vh-warn-box">
          <div>{t.envOfflineNotice(offlineProfile)}</div>
          {offlineError && <div className="vh-hint" style={{ color: 'inherit', opacity: 0.9 }}>{translateError(offlineError, lang)}</div>}
          {onRetry && (
            <div className="vh-actions">
              <button
                type="button"
                className="vh-btn vh-btn-sm vh-btn-amber"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  setErrMsg(null);
                  try {
                    await onRetry();
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                {busy ? '...' : t.envRetryBtn}
              </button>
            </div>
          )}
        </div>
      )}

      {!compact && !offlineProfile && detached && (
        <div className="vh-info-banner">{t.envDetachedBanner}</div>
      )}

      {/* Hero AI-Guided Setup CTA always on top */}
      <button
        type="button"
        className={`vh-btn vh-btn-primary ${compact ? 'vh-btn-sm' : 'vh-hero-btn'}`}
        disabled={busy}
        onClick={onAskAi}
      >
        {busy ? '...' : `✨ ${t.connectAskAi}`}
      </button>

      <div className="vh-hint">{t.connectSubtitle}</div>

      {infoMsg && <div className="vh-ok-banner">{infoMsg}</div>}
      {errMsg && <div className="vh-error">{errMsg}</div>}

      {copyPrompt && (
        <div className="vh-prompt-guide">
          <strong>{t.connectNeedChatTitle}</strong>
          <div className="vh-hint">{t.connectNeedChatHint}</div>
          <div className="vh-prompt-snippet">{copyPrompt}</div>
          <button
            type="button"
            className="vh-btn vh-btn-primary vh-btn-sm"
            onClick={async () => {
              await copyText(copyPrompt);
              setCopied(true);
            }}
          >
            {copied ? t.connectCopied : t.connectCopyPrompt}
          </button>
        </div>
      )}

      {/* Saved Environments Quick-Pick Cards */}
      {!compact && profiles.length > 0 && (
        <div className="vh-saved-section">
          <div className="vh-field-label">{t.envSavedTitle}</div>
          <div className="vh-saved-list">
            {profiles.map((p) => {
              const hostLabel = p.host === 'local' ? t.connectOptLocal : p.host || 'local';
              const confirming = confirmDelete === p.profile;
              return (
                <div key={p.profile} className="vh-saved-card-wrap">
                  <div className="vh-saved-card">
                    <button
                      type="button"
                      className="vh-saved-card-main"
                      disabled={busy}
                      title={p.work_dir || hostLabel}
                      onClick={() => onPickSaved(p.profile)}
                    >
                      <span className="vh-saved-name">{p.profile}</span>
                      <span className="vh-saved-meta">{hostLabel}</span>
                      {p.work_dir && <span className="vh-saved-dir">{p.work_dir}</span>}
                    </button>
                    <button
                      type="button"
                      className="vh-env-del"
                      disabled={busy}
                      title={t.envDeleteBtn}
                      onClick={() => setConfirmDelete(confirming ? null : p.profile)}
                    >
                      {t.envDeleteBtn}
                    </button>
                  </div>
                  {confirming && (
                    <div className="vh-env-confirm">
                      <span>{t.envDeleteConfirm(p.profile)}</span>
                      <div className="vh-actions">
                        <button
                          type="button"
                          className="vh-btn vh-btn-sm vh-btn-amber"
                          disabled={busy}
                          onClick={() => onDeleteSaved(p.profile)}
                        >
                          {t.envDeleteBtn}
                        </button>
                        <button
                          type="button"
                          className="vh-btn vh-btn-sm"
                          disabled={busy}
                          onClick={() => setConfirmDelete(null)}
                        >
                          {t.btnCancel}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Collapsible Manual Server/Path Form */}
      <button
        type="button"
        className="vh-link-btn"
        onClick={() => setShowManual((v) => !v)}
      >
        {showManual ? '▾' : '▸'} {t.envManualToggle}
      </button>

      {showManual && (
        <div className="vh-manual-box">
          <label className="vh-field-label">{t.connectServerLabel}</label>
          <select
            className="vh-select"
            value={selectedHost}
            disabled={busy}
            onChange={(e) => setSelectedHost(e.target.value)}
          >
            {sshHosts.map((h) => (
              <option key={h.alias} value={h.alias}>
                {h.alias}
                {h.hostname ? ` (${h.user ? `${h.user}@` : ''}${h.hostname})` : ''}
              </option>
            ))}
            <option value="local">{t.connectOptLocal}</option>
            <option value="__manual__">{t.connectOptManual}</option>
          </select>

          {selectedHost === '__manual__' && (
            <input
              className="vh-input"
              placeholder={t.connectHostPlaceholder}
              value={manualHost}
              disabled={busy}
              onChange={(e) => setManualHost(e.target.value)}
            />
          )}

          <label className="vh-field-label">{t.connectDirLabel}</label>
          <input
            className="vh-input"
            placeholder={t.connectDirPlaceholder}
            value={workDir}
            disabled={busy}
            onChange={(e) => setWorkDir(e.target.value)}
          />

          <div className="vh-actions">
            <button
              type="button"
              className="vh-btn vh-btn-sm vh-btn-active"
              disabled={busy || !effectiveHost}
              onClick={onDirectConnect}
            >
              {busy ? '...' : t.connectDirect}
            </button>
          </div>
        </div>
      )}

      <button
        type="button"
        className="vh-link-btn"
        onClick={() => setShowHelp((v) => !v)}
      >
        {showHelp ? '▾' : '▸'} {t.connectHelpToggle}
      </button>
      {showHelp && <div className="vh-hint">{t.connectHelpBody}</div>}
    </div>
  );
}

/** Always-Accessible Top-Left Environment Switcher Dropdown */
function EnvironmentMenu({
  sessionId,
  store,
  state,
  running,
  isHuman,
  showVnc,
  busy,
  onStartAiSetup,
  onOpenManualConnect,
  onOpenDoctor,
  onRequestStopDaemon,
  onDetached,
  onSwitched,
}) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const wrapRef = useRef(null);
  const [open, setOpen] = useState(false);
  const [menuBusy, setMenuBusy] = useState(false);
  const [menuErr, setMenuErr] = useState(null);
  const [confirmDelete, setConfirmDelete] = useState(null);

  useEffect(() => {
    if (!open) {
      setConfirmDelete(null);
      setMenuErr(null);
      return undefined;
    }
    const onDocDown = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) {
        setOpen(false);
      }
    };
    const onKeyDown = (e) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onDocDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onDocDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const profiles = state.profiles || [];
  const detached = Boolean(state.detached);
  const isUnattached = detached || (!running && profiles.length === 0);
  const triggerLabel = isUnattached ? t.envDisconnected : state.profile;
  const dotClass =
    !running || detached
      ? 'vh-dot vh-dot-off'
      : isHuman
        ? 'vh-dot vh-dot-human'
        : showVnc
          ? 'vh-dot vh-dot-live'
          : 'vh-dot vh-dot-ok';

  const handleSelect = async (profileName) => {
    setMenuBusy(true);
    setMenuErr(null);
    try {
      await store.selectProfile(sessionId, profileName);
      setOpen(false);
      onSwitched?.();
    } catch (err) {
      setMenuErr(translateError(err?.message || String(err), lang));
    } finally {
      setMenuBusy(false);
    }
  };

  const handleDelete = async (profileName) => {
    setMenuBusy(true);
    setMenuErr(null);
    try {
      await store.removeProfile(sessionId, profileName);
      setConfirmDelete(null);
    } catch (err) {
      setMenuErr(translateError(err?.message || String(err), lang));
    } finally {
      setMenuBusy(false);
    }
  };

  const handleDetach = async () => {
    setMenuBusy(true);
    setMenuErr(null);
    try {
      await store.detach(sessionId);
      setOpen(false);
      onDetached?.();
    } catch (err) {
      setMenuErr(translateError(err?.message || String(err), lang));
    } finally {
      setMenuBusy(false);
    }
  };

  return (
    <div ref={wrapRef} className="vh-env-wrap">
      <button
        type="button"
        className="vh-env-trigger"
        aria-expanded={open}
        aria-haspopup="menu"
        disabled={busy}
        onClick={() => setOpen((v) => !v)}
      >
        <span className={dotClass} />
        <span className="vh-env-trigger-name">{triggerLabel}</span>
        <span className="vh-env-caret" aria-hidden="true">▾</span>
      </button>

      {open && (
        <div className="vh-env-menu" role="menu">
          <div className="vh-env-section-title">{t.envMenuSaved}</div>
          {profiles.length === 0 ? (
            <div className="vh-env-empty">{t.envMenuNoSaved}</div>
          ) : (
            <div className="vh-env-list">
              {profiles.map((p) => {
                const active = !detached && state.profile === p.profile;
                const hostLabel = p.host === 'local' ? t.connectOptLocal : p.host || 'local';
                const confirming = confirmDelete === p.profile;
                return (
                  <div key={p.profile} className="vh-env-row-group">
                    <div className="vh-env-row">
                      <button
                        type="button"
                        role="menuitem"
                        className={`vh-env-item ${active ? 'vh-env-item-active' : ''}`}
                        disabled={menuBusy}
                        title={p.work_dir || hostLabel}
                        onClick={() => handleSelect(p.profile)}
                      >
                        <span className="vh-env-check" aria-hidden="true">{active ? '✓' : ''}</span>
                        <span className="vh-env-item-label">{p.profile}</span>
                        <span className="vh-env-item-host">{hostLabel}</span>
                      </button>
                      <button
                        type="button"
                        className="vh-env-del"
                        disabled={menuBusy}
                        title={t.envDeleteBtn}
                        onClick={() => setConfirmDelete(confirming ? null : p.profile)}
                      >
                        {t.envDeleteBtn}
                      </button>
                    </div>
                    {confirming && (
                      <div className="vh-env-confirm">
                        <span>{t.envDeleteConfirm(p.profile)}</span>
                        <div className="vh-actions">
                          <button
                            type="button"
                            className="vh-btn vh-btn-sm vh-btn-amber"
                            disabled={menuBusy}
                            onClick={() => handleDelete(p.profile)}
                          >
                            {t.envDeleteBtn}
                          </button>
                          <button
                            type="button"
                            className="vh-btn vh-btn-sm"
                            disabled={menuBusy}
                            onClick={() => setConfirmDelete(null)}
                          >
                            {t.btnCancel}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          <div className="vh-env-divider" />

          <button
            type="button"
            role="menuitem"
            className="vh-env-item vh-env-item-primary"
            disabled={menuBusy}
            onClick={() => {
              setOpen(false);
              onStartAiSetup?.();
            }}
          >
            <span>✨ {t.envMenuNewAi}</span>
          </button>

          <button
            type="button"
            role="menuitem"
            className="vh-env-item"
            disabled={menuBusy}
            onClick={() => {
              setOpen(false);
              onOpenManualConnect?.();
            }}
          >
            <span>{t.envMenuManual}</span>
          </button>

          {!detached && (running || profiles.length > 0) && (
            <>
              <div className="vh-env-divider" />
              {running && (
                <button
                  type="button"
                  role="menuitem"
                  className="vh-env-item"
                  disabled={menuBusy}
                  onClick={() => {
                    setOpen(false);
                    onOpenDoctor?.();
                  }}
                >
                  <span>{t.btnDoctor}</span>
                </button>
              )}
              <button
                type="button"
                role="menuitem"
                className="vh-env-item"
                disabled={menuBusy}
                onClick={handleDetach}
              >
                <span>{t.envMenuDetach}</span>
              </button>
              {running && (
                <button
                  type="button"
                  role="menuitem"
                  className="vh-env-item vh-env-item-danger"
                  disabled={menuBusy}
                  onClick={() => {
                    setOpen(false);
                    onRequestStopDaemon?.();
                  }}
                >
                  <span>{t.envMenuStopDaemon}</span>
                </button>
              )}
            </>
          )}

          {menuErr && <div className="vh-error" style={{ margin: '6px 6px 2px' }}>{menuErr}</div>}
        </div>
      )}
    </div>
  );
}

/** Isolated Multi-Project Workspace Switcher inside the active Cadence Environment */
function ProjectMenu({ sessionId, store, status, busy, onOpenNewProject, onSwitched }) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const [open, setOpen] = useState(false);
  const [menuBusy, setMenuBusy] = useState(false);
  const [menuErr, setMenuErr] = useState(null);
  const wrapRef = useRef(null);

  useEffect(() => {
    if (!open || typeof document === 'undefined') return undefined;
    const onDocDown = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) {
        setOpen(false);
        setMenuErr(null);
      }
    };
    document.addEventListener('mousedown', onDocDown);
    return () => document.removeEventListener('mousedown', onDocDown);
  }, [open]);

  const projects = Array.isArray(status?.projects) ? status.projects : [];
  const activeProj = status?.project || null;

  const handleUse = async (projName) => {
    if (!projName || projName === activeProj) {
      setOpen(false);
      return;
    }
    setMenuBusy(true);
    setMenuErr(null);
    try {
      await store.wsUseProject(sessionId, projName);
      setOpen(false);
      onSwitched?.(projName);
    } catch (err) {
      setMenuErr(translateError(err?.message || String(err), lang));
    } finally {
      setMenuBusy(false);
    }
  };

  return (
    <div ref={wrapRef} className="vh-env-wrap">
      <button
        type="button"
        className="vh-env-trigger"
        disabled={busy || menuBusy}
        aria-expanded={open}
        aria-haspopup="menu"
        title={status?.project_dir || t.projLabel}
        onClick={() => {
          setOpen((v) => !v);
          setMenuErr(null);
        }}
      >
        <span className="vh-hint" style={{ fontSize: 10.5, flex: 'none' }}>{t.projLabel}:</span>
        <span className="vh-env-trigger-name">{activeProj || t.projNone}</span>
        <span className="vh-env-caret" aria-hidden="true">▾</span>
      </button>

      {open && (
        <div className="vh-env-menu" role="menu">
          <div className="vh-env-section-title">{t.projMenuHeader}</div>
          {projects.length === 0 ? (
            <div className="vh-hint" style={{ padding: '4px 10px 6px' }}>{t.projNone}</div>
          ) : (
            <div className="vh-env-list">
              {projects.map((proj) => {
                const active = proj.project === activeProj;
                return (
                  <button
                    key={proj.project}
                    type="button"
                    role="menuitem"
                    className={`vh-env-item ${active ? 'vh-env-item-active' : ''}`}
                    disabled={menuBusy}
                    title={`${proj.source || ''}${proj.tech_lib ? ` (${proj.tech_lib})` : ''}`}
                    onClick={() => handleUse(proj.project)}
                  >
                    <span className="vh-env-check" aria-hidden="true">{active ? '✓' : ''}</span>
                    <span className="vh-env-item-label">{proj.project}</span>
                    {proj.tech_lib && <span className="vh-env-item-host">{proj.tech_lib}</span>}
                    <span className="vh-env-item-host">
                      {proj.has_scratch ? t.projDraftTag : t.projIdleTag}
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          <div className="vh-env-divider" />

          <button
            type="button"
            role="menuitem"
            className="vh-env-item vh-env-item-primary"
            disabled={menuBusy}
            onClick={() => {
              setOpen(false);
              onOpenNewProject?.();
            }}
          >
            <span>{t.projNewBtn}</span>
          </button>

          {menuErr && <div className="vh-error" style={{ margin: '6px 6px 2px' }}>{menuErr}</div>}
        </div>
      )}
    </div>
  );
}

/** 2-Step Confirmation Modal for Stopping Remote Virtuoso Daemon (Releasing License) */
function StopDaemonConfirmModal({ sessionId, store, profileName, hostLabel, onClosed, onStopped }) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const [busy, setBusy] = useState(false);
  const [errMsg, setErrMsg] = useState(null);

  const handleConfirm = async () => {
    setBusy(true);
    setErrMsg(null);
    try {
      await store.stopDaemon(sessionId);
      onStopped?.();
      onClosed?.();
    } catch (err) {
      setErrMsg(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="vh-modal-backdrop" onClick={() => !busy && onClosed?.()}>
      <div className="vh-modal" onClick={(e) => e.stopPropagation()}>
        <div className="vh-modal-head">
          <strong>{t.envStopConfirmTitle}</strong>
          <button type="button" className="vh-btn vh-btn-sm" disabled={busy} onClick={onClosed}>
            {t.btnClose}
          </button>
        </div>
        <div className="vh-modal-body">
          <div className="vh-confirm-box vh-confirm-danger">
            <strong>
              {profileName}
              {hostLabel ? ` (${hostLabel})` : ''}
            </strong>
            <div>{t.envStopConfirmBody}</div>
          </div>
          {errMsg && <div className="vh-error">{errMsg}</div>}
        </div>
        <div className="vh-modal-foot">
          <button type="button" className="vh-btn" disabled={busy} onClick={onClosed}>
            {t.btnCancel}
          </button>
          <button type="button" className="vh-btn vh-btn-amber" disabled={busy} onClick={handleConfirm}>
            {busy ? '...' : t.envStopConfirmBtn}
          </button>
        </div>
      </div>
    </div>
  );
}

/** Session Panel "Cadence Virtuoso" section */
function VirtuosoSessionSection({ sessionId, dismissOverlay, store, openLiveStage }) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const state = useVirtuosoState(store, sessionId);
  const [busy, setBusy] = useState(false);
  const [actionErr, setActionErr] = useState(null);
  const [showConnect, setShowConnect] = useState(false);
  const [activeModal, setActiveModal] = useState(null); // 'libs' | 'draft' | 'doctor' | null

  const status = state.status;
  const detached = Boolean(state.detached);
  const running = !detached && Boolean(status?.running);
  const guiMode = status?.display_mode === 'gui';
  const isHuman = status?.control_mode === 'human';
  const focus = status?.focus;
  const activeSims = (state.jobs || []).filter((j) => j.state === 'running' || j.state === 'queued');

  const dotClass = !running
    ? 'vh-dot vh-dot-off'
    : isHuman
      ? 'vh-dot vh-dot-human'
      : guiMode
        ? 'vh-dot vh-dot-live'
        : 'vh-dot vh-dot-ok';

  const onOpenLive = () => {
    openLiveStage(sessionId);
    dismissOverlay?.();
  };

  const onDetach = async () => {
    setBusy(true);
    setActionErr(null);
    try {
      await store.detach(sessionId);
      setShowConnect(false);
    } catch (err) {
      setActionErr(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const onToggleControl = async () => {
    setBusy(true);
    setActionErr(null);
    try {
      const nextMode = isHuman ? 'agent' : 'human';
      await store.setMode(sessionId, { mode: nextMode, notifyAgent: nextMode === 'agent' });
      if (nextMode === 'human') {
        openLiveStage(sessionId);
        dismissOverlay?.();
      }
    } catch (err) {
      setActionErr(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const onEnableGui = async () => {
    setBusy(true);
    setActionErr(null);
    try {
      await store.switchToGui(sessionId);
      openLiveStage(sessionId);
      dismissOverlay?.();
    } catch (err) {
      setActionErr(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="vh-panel">
      <div className="vh-row">
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
          <span className={dotClass} />
          <span className="vh-value" style={{ fontWeight: 600 }}>
            {state.vhAvailable === false
              ? t.statusVhMissing
              : detached
                ? t.envDisconnected
                : running
                  ? guiMode
                    ? t.statusGuiReady
                    : t.statusHeadless
                  : t.statusDisconnected}
          </span>
        </div>
        {running && (
          <span className={`vh-badge ${isHuman ? 'vh-badge-human' : guiMode ? 'vh-badge-watch' : ''}`}>
            {isHuman ? t.badgeHuman : t.badgeAgent}
          </span>
        )}
      </div>

      {state.isVirtuosoPreset === false && (
        <div className="vh-badge vh-badge-warn" style={{ whiteSpace: 'normal', borderRadius: 6, padding: '4px 7px' }}>
          {t.presetNotice}
        </div>
      )}

      {state.profiles.length > 0 && (
        <div className="vh-row">
          <span className="vh-label">{t.labelProject}</span>
          <select
            className="vh-select"
            value={detached ? '' : state.profile}
            disabled={busy}
            onChange={(e) => {
              if (e.target.value) {
                void store.selectProfile(sessionId, e.target.value);
              }
            }}
          >
            {detached && (
              <option value="" disabled>
                {t.envDisconnected}
              </option>
            )}
            {state.profiles.map((p) => (
              <option key={p.profile} value={p.profile}>
                {p.profile} ({p.host === 'local' ? t.connectOptLocal : p.host || 'local'})
              </option>
            ))}
          </select>
        </div>
      )}

      {running && (
        <>
          <div className="vh-row">
            <span className="vh-label">{t.projLabel}</span>
            <div style={{ display: 'flex', alignItems: 'center', gap: 4, minWidth: 0, flex: 1, justifyContent: 'flex-end' }}>
              {(status.projects || []).length > 0 ? (
                <select
                  className="vh-select"
                  value={status.project || ''}
                  disabled={busy}
                  onChange={(e) => {
                    if (e.target.value) {
                      void store.wsUseProject(sessionId, e.target.value).catch((ex) => {
                        setActionErr(translateError(ex?.message || String(ex), lang));
                      });
                    }
                  }}
                >
                  {!status.project && <option value="" disabled>{t.projNone}</option>}
                  {(status.projects || []).map((proj) => (
                    <option key={proj.project} value={proj.project}>
                      {proj.project}{proj.tech_lib ? ` (${proj.tech_lib})` : ''}
                    </option>
                  ))}
                </select>
              ) : (
                <span className="vh-value">{status.project || t.projNone}</span>
              )}
              <button
                type="button"
                className="vh-btn vh-btn-sm"
                disabled={busy}
                title={t.projModalTitle}
                onClick={() => setActiveModal('new-project')}
              >
                +
              </button>
            </div>
          </div>
          <div className="vh-row">
            <span className="vh-label">{t.labelDraft}</span>
            <span className="vh-value" title={status.workspace || ''}>
              {status.workspace ? t.draftProtected : t.draftNone}
            </span>
          </div>
          {focus && (
            <div className="vh-row">
              <span className="vh-label">{t.labelCurrentView}</span>
              <span className="vh-value" title={`${focus.lib}/${focus.cell}/${focus.view}`}>
                {focus.cell}/{focus.view}
                {focus.inst ? ` · ${focus.inst}` : ''}
              </span>
            </div>
          )}
          {activeSims.length > 0 && (
            <div className="vh-row">
              <span className="vh-label">{t.labelActiveSims}</span>
              <span className="vh-value">{t.activeSimsCount(activeSims.length)}</span>
            </div>
          )}
        </>
      )}

      {state.versionMismatch && (
        <div className="vh-warn-box">
          <div>
            {state.daemonOutdated
              ? t.versionOutdatedBanner
              : t.versionMismatchBanner(state.vhVersion, state.daemonVersion)}
          </div>
          <button
            type="button"
            className="vh-btn vh-btn-sm"
            onClick={() =>
              void store.askAgentPrompt(
                sessionId,
                lang === 'zh'
                  ? '检测到远端 Cadence 连接服务版本较旧，请帮我同步升级到最新版本并保持当前工程正常。'
                  : 'Remote Virtuoso service is outdated. Please sync and upgrade it safely.',
              )
            }
          >
            {t.btnUpgradeAi}
          </button>
        </div>
      )}

      {(actionErr || (!detached && state.lastError && !running && state.profiles.length > 0)) && (
        <div className="vh-error">
          {actionErr || translateError(state.lastError, lang)}
        </div>
      )}

      {(!running || showConnect) && (
        <QuickConnectBox
          sessionId={sessionId}
          store={store}
          sshHosts={state.sshHosts || []}
          profiles={state.profiles || []}
          detached={detached}
          compact
          onDone={() => setShowConnect(false)}
        />
      )}

      <div className="vh-actions">
        <button type="button" className="vh-btn vh-btn-primary" onClick={onOpenLive}>
          {t.btnSideStage}
        </button>
        {running && !guiMode && (
          <button type="button" className="vh-btn vh-btn-amber" disabled={busy} onClick={onEnableGui}>
            {busy ? '...' : t.btnOpenGui}
          </button>
        )}
        {running && guiMode && (
          <button
            type="button"
            className={`vh-btn ${isHuman ? 'vh-btn-amber' : ''}`}
            disabled={busy}
            onClick={onToggleControl}
          >
            {busy ? '...' : isHuman ? t.btnHandBack : t.btnTakeOver}
          </button>
        )}
        {running && (
          <>
            <button type="button" className="vh-btn vh-btn-sm" onClick={() => setActiveModal('libs')}>
              {t.btnLibs}
            </button>
            {status?.workspace && (
              <button type="button" className="vh-btn vh-btn-sm" onClick={() => setActiveModal('draft')}>
                {t.btnDraftDiff}
              </button>
            )}
            <button type="button" className="vh-btn vh-btn-sm" onClick={() => setActiveModal('doctor')}>
              {t.btnDoctor}
            </button>
            <button
              type="button"
              className="vh-btn vh-btn-sm"
              onClick={() => setShowConnect((v) => !v)}
            >
              {showConnect ? t.btnClose : t.btnSwitchTarget}
            </button>
          </>
        )}
        {!detached && (running || state.profiles.length > 0) && (
          <button type="button" className="vh-btn vh-btn-sm" disabled={busy} onClick={onDetach}>
            {t.envMenuDetach}
          </button>
        )}
      </div>

      {activeModal === 'libs' && (
        <LibraryBrowserOverlay
          sessionId={sessionId}
          store={store}
          onFocused={onOpenLive}
          onClose={() => setActiveModal(null)}
        />
      )}
      {activeModal === 'draft' && (
        <DraftManagerOverlay
          sessionId={sessionId}
          store={store}
          projectName={status?.project || ''}
          onClose={() => setActiveModal(null)}
        />
      )}
      {activeModal === 'new-project' && (
        <NewProjectOverlay
          sessionId={sessionId}
          store={store}
          onCreated={() => {
            onOpenLive?.();
          }}
          onClose={() => setActiveModal(null)}
        />
      )}
      {activeModal === 'doctor' && (
        <DoctorOverlay
          sessionId={sessionId}
          store={store}
          onClose={() => setActiveModal(null)}
        />
      )}
    </div>
  );
}

/** Real noVNC RFB Canvas with Watch-mode click prompt & Reconnect button */
function VirtuosoVncViewport({
  sessionId,
  store,
  isHuman,
  visible,
  connectEpoch,
  onReconnect,
  regionMode = false,
  onRegionCaptured,
  onCanvasActivity,
  liveSelection = null,
  hideSelectionPill = false,
  onAskSelection,
  onCrossProbe,
  onDismissSelection,
}) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const hostRef = useRef(null);
  const rfbRef = useRef(null);
  const activityTimerRef = useRef(null);
  const [connState, setConnState] = useState('connecting');
  const [connDetail, setConnDetail] = useState('');
  const [dragBox, setDragBox] = useState(null);

  useEffect(() => {
    if (!visible) return undefined;
    const container = hostRef.current;
    if (!container) return undefined;

    setConnState('connecting');
    setConnDetail('');
    let cancelled = false;
    let rfb = null;

    try {
      const rawWs = store.openVncSocket(sessionId);
      const adapter = new NoVncSocketAdapter(rawWs);
      rfb = new RFB(container, adapter, { shared: true });
      rfb.scaleViewport = true;
      rfb.resizeSession = true;
      rfb.background = '#0a0d12';
      // Always allow pointer interaction: in Agent mode Virtuoso is ?mode "r" and Host RFB gate
      // enforces strictly read-only zoom/pan/click-select; in Human mode full editing is active.
      rfb.viewOnly = false;
      rfbRef.current = rfb;

      rfb.addEventListener('connect', () => {
        if (!cancelled) {
          setConnState('connected');
          setConnDetail('');
          if (isHuman) rfb.focus();
          setTimeout(() => onCanvasActivity?.(), 350);
        }
      });
      rfb.addEventListener('disconnect', (evt) => {
        if (!cancelled) {
          setConnState('disconnected');
          setConnDetail(evt?.detail?.clean ? 'Stream closed' : 'Connection lost');
        }
      });
      rfb.addEventListener('securityfailure', (evt) => {
        if (!cancelled) {
          setConnState('error');
          setConnDetail(evt?.detail?.reason || 'RFB security failure');
        }
      });
    } catch (err) {
      setConnState('error');
      setConnDetail(err?.message || String(err));
    }

    return () => {
      cancelled = true;
      rfbRef.current = null;
      if (rfb) {
        try {
          rfb.disconnect();
        } catch {
          // ignore
        }
      }
      container.innerHTML = '';
    };
  }, [sessionId, store, visible, connectEpoch]);

  useEffect(() => {
    const rfb = rfbRef.current;
    if (!rfb) return;
    rfb.viewOnly = false;
    if (isHuman && connState === 'connected') {
      try {
        rfb.focus();
      } catch {
        // ignore
      }
    }
  }, [isHuman, connState]);

  useEffect(() => () => {
    if (activityTimerRef.current) clearTimeout(activityTimerRef.current);
  }, []);

  const scheduleSelectionSync = () => {
    if (regionMode || connState !== 'connected' || typeof onCanvasActivity !== 'function') return;
    if (activityTimerRef.current) clearTimeout(activityTimerRef.current);
    activityTimerRef.current = setTimeout(() => {
      onCanvasActivity();
    }, 260);
  };

  const handleRegionDown = (e) => {
    if (!regionMode || e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const rect = e.currentTarget.getBoundingClientRect();
    const x = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
    const y = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
    setDragBox({ x0: x, y0: y, x1: x, y1: y, rect });
  };

  const handleRegionMove = (e) => {
    if (!dragBox) return;
    e.preventDefault();
    const rect = dragBox.rect;
    const x = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
    const y = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
    setDragBox((prev) => (prev ? { ...prev, x1: x, y1: y } : null));
  };

  const handleRegionUp = () => {
    if (!dragBox) return;
    const box = dragBox;
    setDragBox(null);
    const left = Math.min(box.x0, box.x1);
    const top = Math.min(box.y0, box.y1);
    const w = Math.abs(box.x1 - box.x0);
    const h = Math.abs(box.y1 - box.y0);
    if (w < 12 || h < 12) return;
    const canvas = hostRef.current?.querySelector('canvas');
    let cropDataUrl = null;
    let cropPx = { w: Math.round(w), h: Math.round(h) };
    if (canvas && canvas.width > 0 && canvas.height > 0) {
      try {
        const cRect = canvas.getBoundingClientRect();
        const oRect = box.rect;
        const absX1 = oRect.left + left;
        const absY1 = oRect.top + top;
        const absX2 = absX1 + w;
        const absY2 = absY1 + h;
        const sx1 = Math.max(0, Math.min(canvas.width, ((absX1 - cRect.left) / cRect.width) * canvas.width));
        const sy1 = Math.max(0, Math.min(canvas.height, ((absY1 - cRect.top) / cRect.height) * canvas.height));
        const sx2 = Math.max(0, Math.min(canvas.width, ((absX2 - cRect.left) / cRect.width) * canvas.width));
        const sy2 = Math.max(0, Math.min(canvas.height, ((absY2 - cRect.top) / cRect.height) * canvas.height));
        const sw = Math.round(sx2 - sx1);
        const sh = Math.round(sy2 - sy1);
        if (sw >= 8 && sh >= 8) {
          const off = document.createElement('canvas');
          off.width = sw;
          off.height = sh;
          const ctx2d = off.getContext('2d');
          if (ctx2d) {
            ctx2d.drawImage(canvas, Math.round(sx1), Math.round(sy1), sw, sh, 0, 0, sw, sh);
            cropDataUrl = off.toDataURL('image/png');
            cropPx = { x: Math.round(sx1), y: Math.round(sy1), w: sw, h: sh };
          }
        }
      } catch {
        cropDataUrl = null;
      }
    }
    onRegionCaptured?.({ cropDataUrl, cropPx });
  };

  const showSelPill = Boolean(
    connState === 'connected' && !regionMode && !hideSelectionPill && liveSelection?.selection_count > 0,
  );

  return (
    <div
      className="vh-vnc-wrap"
      data-mode={isHuman ? 'control' : 'watch'}
      onMouseUpCapture={scheduleSelectionSync}
      onKeyUpCapture={scheduleSelectionSync}
    >
      <div ref={hostRef} className="vh-vnc-canvas" />
      {connState === 'connected' && regionMode && (
        <div
          className="vh-region-capture"
          onMouseDown={handleRegionDown}
          onMouseMove={handleRegionMove}
          onMouseUp={handleRegionUp}
          onMouseLeave={handleRegionUp}
        >
          <div className="vh-region-hint">{t.reviewRegionHint}</div>
          {dragBox && (
            <div
              className="vh-region-box"
              style={{
                left: Math.min(dragBox.x0, dragBox.x1),
                top: Math.min(dragBox.y0, dragBox.y1),
                width: Math.abs(dragBox.x1 - dragBox.x0),
                height: Math.abs(dragBox.y1 - dragBox.y0),
              }}
            />
          )}
        </div>
      )}
      {showSelPill && (
        <FloatingSelectionPill
          selection={liveSelection}
          onAsk={onAskSelection}
          onCrossProbe={onCrossProbe}
          onDismiss={onDismissSelection}
        />
      )}
      {connState === 'connected' && !isHuman && !regionMode && !showSelPill && !hideSelectionPill && (
        <div className="vh-vnc-overlay">{t.watchOverlayHint}</div>
      )}
      {connState !== 'connected' && (
        <div
          className="vh-empty vh-empty-dark"
          style={{ position: 'absolute', inset: 0 }}
        >
          <div className="vh-empty-title">
            {connState === 'connecting' ? t.vncConnecting : t.vncDisconnected}
          </div>
          {connDetail && <div className="vh-hint">{translateError(connDetail, lang)}</div>}
          {connState !== 'connecting' && onReconnect && (
            <button type="button" className="vh-btn vh-btn-primary" onClick={onReconnect}>
              {t.vncReconnectBtn}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** Structured Design Review Card (Spec Scorecard + OP Tables + Clickable Cross-Probe Focus) */
function ReviewCardViewport({ sessionId, store, card, defaultFocus, onFocused, onCrossProbed }) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const [focusBusy, setFocusBusy] = useState('');
  const [focusErr, setFocusErr] = useState(null);

  const focusLib = card?.focus_lib || defaultFocus?.lib || '';
  const focusCell = card?.focus_cell || defaultFocus?.cell || '';
  const focusView = card?.focus_view || defaultFocus?.view || 'schematic';
  const canFocus = Boolean(focusLib && focusCell);

  const statusLabel = (st) => {
    const low = String(st || 'info').toLowerCase();
    if (low === 'pass') return t.cardStatusPass;
    if (low === 'warn') return t.cardStatusWarn;
    if (low === 'fail') return t.cardStatusFail;
    return t.cardStatusInfo;
  };

  const statusPillClass = (st) => {
    const low = String(st || 'info').toLowerCase();
    if (low === 'pass') return 'vh-badge vh-pill-pass';
    if (low === 'warn') return 'vh-badge vh-pill-warn';
    if (low === 'fail') return 'vh-badge vh-pill-fail';
    return 'vh-badge vh-pill-info';
  };

  const handleFocus = async (instName = '', bbox = null, busyKey = '') => {
    if (!canFocus) return;
    setFocusBusy(busyKey || instName || '__view__');
    setFocusErr(null);
    try {
      if (instName && !(Array.isArray(bbox) && bbox.length === 4)) {
        // Use analog 1:N Cross-Probing when clicking a device name (handles XDUT.MNINP -> MNINP_A/B!)
        try {
          const cp = await store.crossProbe(sessionId, {
            lib: focusLib,
            cell: focusCell,
            inst: instName,
            view: focusView,
            highlight: true,
            zoom: true,
          });
          if (cp?.crossprobe?.query?.matched) {
            onCrossProbed?.(cp.crossprobe);
            return;
          }
        } catch {
          // Fall back cleanly to plain focusView on older daemons
        }
      }
      await store.focusView(sessionId, {
        lib: focusLib,
        cell: focusCell,
        view: focusView,
        ...(instName ? { inst: instName } : {}),
        ...(Array.isArray(bbox) && bbox.length === 4 ? { bbox } : {}),
      });
      onFocused?.();
    } catch (e) {
      setFocusErr(translateError(e?.message || String(e), lang));
    } finally {
      setFocusBusy('');
    }
  };

  const specs = Array.isArray(card?.specs) ? card.specs : [];
  const tables = Array.isArray(card?.tables) ? card.tables : [];
  const notes = Array.isArray(card?.notes) ? card.notes : [];

  return (
    <div className="vh-card-view">
      <div className="vh-card-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flexWrap: 'wrap' }}>
          <span className="vh-badge vh-badge-artifact">{t.cardBadge}</span>
          <span className={statusPillClass(card?.status)}>{statusLabel(card?.status)}</span>
          <strong style={{ fontSize: 13 }}>{card?.title || t.cardBadge}</strong>
          {card?.subtitle && <span className="vh-hint">· {card.subtitle}</span>}
        </div>
        {canFocus && (
          <button
            type="button"
            className="vh-btn vh-btn-sm vh-btn-primary"
            disabled={Boolean(focusBusy)}
            onClick={() => handleFocus('')}
          >
            {focusBusy === '__view__' ? '...' : t.cardOpenVirtuoso}
          </button>
        )}
      </div>

      <div className="vh-card-body">
        {focusErr && <div className="vh-error">{focusErr}</div>}
        {card?.summary && <div className="vh-card-summary">{card.summary}</div>}

        {specs.length > 0 && (
          <div className="vh-spec-grid">
            {specs.map((sp, idx) => (
              <div key={`${sp.name}-${idx}`} className="vh-spec-tile" data-status={sp.status || 'info'}>
                <div className="vh-spec-name">
                  <span>{sp.name}</span>
                  <span className={statusPillClass(sp.status)}>{statusLabel(sp.status)}</span>
                </div>
                <div className="vh-spec-val">{sp.measured}</div>
                <div className="vh-spec-meta">
                  <span>{sp.target ? `${t.cardSpecTarget}: ${sp.target}` : ''}</span>
                  <span>{sp.margin ? `${t.cardSpecMargin}: ${sp.margin}` : ''}</span>
                </div>
              </div>
            ))}
          </div>
        )}

        {tables.map((tbl, tIdx) => {
          const cols = Array.isArray(tbl.columns) ? tbl.columns : [];
          const rows = Array.isArray(tbl.rows) ? tbl.rows : [];
          const focusCol = typeof tbl.focus_column === 'number' ? tbl.focus_column : -1;
          return (
            <div key={`${tbl.title}-${tIdx}`} className="vh-card-table-wrap">
              <div className="vh-row">
                <strong style={{ fontSize: 12 }}>{tbl.title}</strong>
                {canFocus && focusCol >= 0 && (
                  <span className="vh-hint">{t.cardClickDeviceHint}</span>
                )}
              </div>
              <div className="vh-card-table-scroll">
                <table className="vh-card-table">
                  <thead>
                    <tr>
                      {cols.map((col, cIdx) => (
                        <th key={cIdx}>{col}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row, rIdx) => {
                      const cells = Array.isArray(row) ? row : row?.cells || [];
                      const rStatus = Array.isArray(row) ? '' : row?.status || '';
                      const rowBbox =
                        !Array.isArray(row) && Array.isArray(row?.focus_bbox) && row.focus_bbox.length === 4
                          ? row.focus_bbox
                          : null;
                      const rowInst = !Array.isArray(row) && row?.focus_inst ? String(row.focus_inst) : '';
                      return (
                        <tr key={rIdx} data-status={rStatus}>
                          {cells.map((val, cIdx) => {
                            const text = String(val ?? '—');
                            const clickable = canFocus && focusCol === cIdx && text && text !== '—';
                            const busyKey = `${tIdx}:${rIdx}:${cIdx}`;
                            return (
                              <td key={cIdx}>
                                {clickable ? (
                                  <button
                                    type="button"
                                    className="vh-inst-link"
                                    disabled={Boolean(focusBusy)}
                                    onClick={() =>
                                      handleFocus(rowBbox ? rowInst : text, rowBbox, busyKey)
                                    }
                                    title={
                                      rowBbox
                                        ? `Zoom Virtuoso to [${rowBbox.map((v) => Number(v).toFixed(2)).join(', ')}] um`
                                        : undefined
                                    }
                                  >
                                    {focusBusy === busyKey ? `${text}...` : text}
                                  </button>
                                ) : (
                                  text
                                )}
                              </td>
                            );
                          })}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          );
        })}

        {notes.length > 0 && (
          <div className="vh-card-notes">
            <strong>{t.cardNotesTitle}</strong>
            <ul>
              {notes.map((n, idx) => (
                <li key={idx}>{n}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}

/** Auto-pushed PNG / Review Card / Interactive Wave / Friendly Starter Stage */
function ArtifactViewport({
  sessionId,
  store,
  frame,
  defaultFocus,
  highlights,
  regionMode = false,
  onToggleRegionMode,
  onClearHighlights,
  onRegionCaptured,
  onAskWaveform,
  onFocused,
  onCrossProbed,
}) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const imgRef = useRef(null);
  const [imgData, setImgData] = useState(null);
  const [zoom, setZoom] = useState('fit');
  const [loadErr, setLoadErr] = useState(null);
  const [preferInteractive, setPreferInteractive] = useState(true);
  const [starterTip, setStarterTip] = useState(null);
  const [dragBox, setDragBox] = useState(null);

  const waveSpec =
    frame?.waveSpec ||
    (frame?.kind === 'snap.wave' && frame?.data?.run_id && frame?.data?.signals
      ? {
          runId: frame.data.run_id,
          signals: frame.data.signals,
          analysis: frame.data.analysis,
          window: frame.data.window,
          compare: frame.data.compare,
          mode: frame.data.mode || 'auto',
          xScale: frame.data.x_scale || 'auto',
          overlay: Boolean(frame.data.overlay),
        }
      : null);

  useEffect(() => {
    setPreferInteractive(Boolean(waveSpec));
  }, [frame?.id, Boolean(waveSpec)]);

  useEffect(() => {
    if (!frame || frame.kind !== 'artifact' || !frame.artifactId) {
      setImgData(null);
      setLoadErr(null);
      return;
    }
    let alive = true;
    setLoadErr(null);
    store
      .getArtifact(sessionId, frame.artifactId)
      .then((res) => {
        if (alive) setImgData(res);
      })
      .catch((err) => {
        if (alive) setLoadErr(translateError(err?.message || String(err), lang));
      });
    return () => {
      alive = false;
    };
  }, [sessionId, store, frame?.artifactId, frame?.kind, lang]);

  const handleStarterClick = async (starter) => {
    setStarterTip(null);
    try {
      const res = await store.askAgentPrompt(sessionId, starter.prompt);
      if (res?.delivered) {
        setStarterTip(t.connectSentChat);
      } else {
        await copyText(starter.prompt);
        setStarterTip(t.connectCopied);
      }
    } catch {
      await copyText(starter.prompt);
      setStarterTip(t.connectCopied);
    }
  };

  if (!frame) {
    return (
      <div className="vh-empty">
        <VirtuosoGlyph size={30} />
        <div className="vh-empty-title">{t.emptyWaitingTitle}</div>
        <div className="vh-hint" style={{ maxWidth: 400 }}>{t.emptyWaitingHint}</div>
        <div className="vh-starters">
          <div className="vh-lib-group-title" style={{ textAlign: 'left' }}>{t.starterTitle}</div>
          {t.starters.map((st) => (
            <button
              key={st.title}
              type="button"
              className="vh-starter-card"
              onClick={() => handleStarterClick(st)}
            >
              <strong>{st.title}</strong>
              <span>{st.prompt}</span>
            </button>
          ))}
          {starterTip && <div className="vh-ok-banner">{starterTip}</div>}
        </div>
      </div>
    );
  }

  if (frame.kind === 'review.card' && frame.card) {
    return (
      <ReviewCardViewport
        sessionId={sessionId}
        store={store}
        card={frame.card}
        defaultFocus={defaultFocus}
        onFocused={onFocused}
        onCrossProbed={onCrossProbed}
      />
    );
  }

  if (waveSpec && (frame.kind === 'snap.wave' || preferInteractive)) {
    return (
      <InteractiveWaveViewport
        sessionId={sessionId}
        store={store}
        waveSpec={waveSpec}
        onShowPng={frame.kind === 'artifact' ? () => setPreferInteractive(false) : null}
        onAskWaveform={onAskWaveform}
      />
    );
  }

  if (frame.kind === 'artifact') {
    const meta = frame.metadata || {};
    const matchedHighlights = matchHighlightsForMeta(highlights, {
      lib: meta.lib || defaultFocus?.lib || '',
      cell: meta.cell || meta.top || defaultFocus?.cell || '',
      view:
        meta.view ||
        (frame.subkind === 'layout'
          ? 'layout'
          : frame.subkind === 'schematic'
            ? 'schematic'
            : ''),
    });
    const imgStyle =
      zoom === 'fit'
        ? { maxWidth: '100%', maxHeight: '100%', objectFit: 'contain' }
        : { width: `${zoom}%`, height: 'auto' };

    const handleArtDown = (e) => {
      if (!regionMode || e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      const rect = e.currentTarget.getBoundingClientRect();
      const x = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
      const y = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
      setDragBox({ x0: x, y0: y, x1: x, y1: y, rect });
    };

    const handleArtMove = (e) => {
      if (!dragBox) return;
      e.preventDefault();
      const rect = dragBox.rect;
      const x = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
      const y = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
      setDragBox((prev) => (prev ? { ...prev, x1: x, y1: y } : null));
    };

    const handleArtUp = () => {
      if (!dragBox) return;
      const box = dragBox;
      setDragBox(null);
      const left = Math.min(box.x0, box.x1);
      const top = Math.min(box.y0, box.y1);
      const w = Math.abs(box.x1 - box.x0);
      const h = Math.abs(box.y1 - box.y0);
      if (w < 10 || h < 10) return;
      const img = imgRef.current;
      if (!img || !img.naturalWidth || !img.naturalHeight) return;
      const dispW = box.rect.width || img.clientWidth;
      const dispH = box.rect.height || img.clientHeight;
      const sx1 = Math.max(0, (left / dispW) * img.naturalWidth);
      const sy1 = Math.max(0, (top / dispH) * img.naturalHeight);
      const sx2 = Math.min(img.naturalWidth, ((left + w) / dispW) * img.naturalWidth);
      const sy2 = Math.min(img.naturalHeight, ((top + h) / dispH) * img.naturalHeight);
      const sw = Math.max(1, Math.round(sx2 - sx1));
      const sh = Math.max(1, Math.round(sy2 - sy1));

      let cropDataUrl = null;
      try {
        const off = document.createElement('canvas');
        off.width = sw;
        off.height = sh;
        const ctx2d = off.getContext('2d');
        if (ctx2d) {
          ctx2d.drawImage(img, Math.round(sx1), Math.round(sy1), sw, sh, 0, 0, sw, sh);
          cropDataUrl = off.toDataURL('image/png');
        }
      } catch {
        cropDataUrl = null;
      }

      // Compute exact OA micron bbox if roi + plot_px are present
      let oaBbox = null;
      const roi = meta.roi;
      const plotPx = meta.plot_px;
      if (Array.isArray(roi) && roi.length === 4 && Array.isArray(plotPx) && plotPx.length === 4) {
        const [x0, y0, x1, y1] = roi.map(Number);
        const [px1, py1, px2, py2] = plotPx.map(Number);
        const metaW = Number(meta.width || img.naturalWidth);
        const metaH = Number(meta.height || img.naturalHeight);
        const mx1 = (sx1 / img.naturalWidth) * metaW;
        const my1 = (sy1 / img.naturalHeight) * metaH;
        const mx2 = (sx2 / img.naturalWidth) * metaW;
        const my2 = (sy2 / img.naturalHeight) * metaH;
        const cx1 = Math.max(px1, Math.min(px2, mx1));
        const cx2 = Math.max(px1, Math.min(px2, mx2));
        const cy1 = Math.max(py1, Math.min(py2, my1));
        const cy2 = Math.max(py1, Math.min(py2, my2));
        if (cx2 > cx1 && cy2 > cy1 && px2 > px1 && py2 > py1) {
          const ox1 = x0 + ((cx1 - px1) / (px2 - px1)) * (x1 - x0);
          const ox2 = x0 + ((cx2 - px1) / (px2 - px1)) * (x1 - x0);
          const oy2 = y1 - ((cy1 - py1) / (py2 - py1)) * (y1 - y0);
          const oy1 = y1 - ((cy2 - py1) / (py2 - py1)) * (y1 - y0);
          oaBbox = [
            Number(Math.min(ox1, ox2).toFixed(4)),
            Number(Math.min(oy1, oy2).toFixed(4)),
            Number(Math.max(ox1, ox2).toFixed(4)),
            Number(Math.max(oy1, oy2).toFixed(4)),
          ];
        }
      }

      onRegionCaptured?.({
        cropDataUrl,
        oaBbox,
        lib: meta.lib || defaultFocus?.lib || '',
        cell: meta.cell || meta.top || defaultFocus?.cell || '',
        view:
          meta.view ||
          (frame.subkind === 'layout'
            ? 'layout'
            : frame.subkind === 'schematic'
              ? 'schematic'
              : defaultFocus?.view || ''),
        frameTitle: friendlyFrameTitle(frame, lang),
      });
    };

    return (
      <div className="vh-artifact-view">
        <div className="vh-artifact-toolbar">
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flex: '1 1 0', overflow: 'hidden' }}>
            <span className="vh-badge vh-badge-artifact" style={{ flex: 'none' }}>
              {frame.subkind === 'wave'
                ? lang === 'zh' ? '波形图' : 'Wave'
                : frame.subkind === 'layout'
                  ? lang === 'zh' ? '版图' : 'Layout'
                  : frame.subkind === 'schematic'
                    ? t.badgeSchematic
                    : lang === 'zh' ? '切图' : 'Snap'}
            </span>
            <span className="vh-value" style={{ minWidth: 0 }}>{friendlyFrameTitle(frame, lang)}</span>
            {matchedHighlights.length > 0 && (
              <span className="vh-badge vh-pill-info" style={{ flex: 'none' }}>
                {t.reviewHighlightCount(matchedHighlights.length)}
              </span>
            )}
            {frame.caption && frame.caption !== 'Local .vh_cache snapshot' && (
              <span className="vh-hint" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 }}>
                · {frame.caption}
              </span>
            )}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, flex: 'none' }}>
            {onToggleRegionMode && (
              <button
                type="button"
                className={`vh-btn vh-btn-sm ${regionMode ? 'vh-btn-review-active' : 'vh-btn-review-accent'}`}
                title={t.btnAskRegionTitle}
                onClick={onToggleRegionMode}
              >
                {regionMode ? t.btnAskRegionActive : t.btnAskRegion}
              </button>
            )}
            {matchedHighlights.length > 0 && onClearHighlights && (
              <button
                type="button"
                className="vh-btn vh-btn-sm"
                onClick={() =>
                  onClearHighlights({
                    lib: meta.lib || defaultFocus?.lib || '',
                    cell: meta.cell || meta.top || defaultFocus?.cell || '',
                    view: meta.view || (frame.subkind === 'schematic' ? 'schematic' : 'layout'),
                  })
                }
              >
                {t.btnClearHighlights}
              </button>
            )}
            {waveSpec && (
              <button
                type="button"
                className="vh-btn vh-btn-sm vh-btn-primary"
                onClick={() => setPreferInteractive(true)}
              >
                {t.waveInteractiveToggle}
              </button>
            )}
            {['fit', 100, 150, 200].map((level) => (
              <button
                key={String(level)}
                type="button"
                className={`vh-btn vh-btn-sm ${zoom === level ? 'vh-btn-active' : ''}`}
                onClick={() => setZoom(level)}
              >
                {level === 'fit' ? (lang === 'zh' ? '适配' : 'Fit') : `${level}%`}
              </button>
            ))}
          </div>
        </div>
        <div className="vh-artifact-canvas">
          {loadErr ? (
            <div className="vh-error">{loadErr}</div>
          ) : imgData?.dataUrl ? (
            <div className="vh-artifact-img-wrap">
              <img
                ref={imgRef}
                src={imgData.dataUrl}
                alt={friendlyFrameTitle(frame, lang)}
                style={imgStyle}
                draggable={false}
              />
              <HighlightSvgOverlay items={matchedHighlights} metadata={meta} />
              {regionMode && (
                <div
                  className="vh-region-capture"
                  onMouseDown={handleArtDown}
                  onMouseMove={handleArtMove}
                  onMouseUp={handleArtUp}
                  onMouseLeave={handleArtUp}
                >
                  <div className="vh-region-hint">{t.reviewRegionHint}</div>
                  {dragBox && (
                    <div
                      className="vh-region-box"
                      style={{
                        left: Math.min(dragBox.x0, dragBox.x1),
                        top: Math.min(dragBox.y0, dragBox.y1),
                        width: Math.abs(dragBox.x1 - dragBox.x0),
                        height: Math.abs(dragBox.y1 - dragBox.y0),
                      }}
                    />
                  )}
                </div>
              )}
            </div>
          ) : (
            <div className="vh-hint">...</div>
          )}
        </div>
      </div>
    );
  }

  // Clean structured summary card for non-image milestone events (NEVER raw JSON dump!)
  const summaryRows = [];
  if (frame.data?.cell) summaryRows.push([lang === 'zh' ? '电路单元' : 'Cell', `${frame.data.cell}/${frame.data.view || ''}`]);
  if (frame.data?.engine) summaryRows.push([lang === 'zh' ? '引擎' : 'Engine', frame.data.engine]);
  if (frame.data?.state) summaryRows.push([lang === 'zh' ? '状态' : 'Status', frame.data.state]);
  if (frame.data?.diagnostic) summaryRows.push([lang === 'zh' ? '说明' : 'Diagnostic', frame.data.diagnostic]);
  return (
    <div className="vh-empty">
      <div className="vh-empty-title">{friendlyFrameTitle(frame, lang)}</div>
      {summaryRows.length > 0 && (
        <div className="vh-summary-card">
          {summaryRows.map(([k, v]) => (
            <div key={k} className="vh-row">
              <span className="vh-label">{k}</span>
              <span className="vh-value">{String(v)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** Shared Live Stage used by both Conversation View and Right Sidebar Split View */
function LiveStageCore({ sessionId, store, visible, variant = 'sidebar', bindRefresh, onOpenSplit }) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const stageRef = useRef(null);
  const state = useVirtuosoState(store, sessionId);
  const [selectedFrameId, setSelectedFrameId] = useState(null);
  const [busy, setBusy] = useState(false);
  const [modeError, setModeError] = useState(null);
  const [actionToast, setActionToast] = useState(null);
  const [unsavedPrompt, setUnsavedPrompt] = useState(false);
  const [notifyOnHandback, setNotifyOnHandback] = useState(true);
  const [connectEpoch, setConnectEpoch] = useState(0);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [activeModal, setActiveModal] = useState(null); // 'libs' | 'draft' | 'doctor' | 'connect' | 'stop-confirm' | null
  const [connectModalOpts, setConnectModalOpts] = useState(null);
  const [dismissPresetTip, setDismissPresetTip] = useState(false);
  const [regionMode, setRegionMode] = useState(false);
  const [reviewDraft, setReviewDraft] = useState(null);
  const [liveSelection, setLiveSelection] = useState(null);
  const [selDismissedSig, setSelDismissedSig] = useState('');
  const selSyncInFlightRef = useRef(false);

  useEffect(() => {
    if (!regionMode || typeof window === 'undefined') return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') setRegionMode(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [regionMode]);

  useEffect(() => {
    if (typeof document === 'undefined') return undefined;
    const onFsChange = () => {
      setIsFullscreen(Boolean(stageRef.current && document.fullscreenElement === stageRef.current));
    };
    document.addEventListener('fullscreenchange', onFsChange);
    return () => document.removeEventListener('fullscreenchange', onFsChange);
  }, []);

  const toggleFullscreen = useCallback(async () => {
    const el = stageRef.current;
    if (!el || typeof document === 'undefined') return;
    try {
      if (document.fullscreenElement === el) {
        await document.exitFullscreen?.();
      } else {
        await el.requestFullscreen?.();
      }
    } catch {
      // ignore
    }
  }, []);

  const status = state.status;
  const detached = Boolean(state.detached);
  const running = !detached && Boolean(status?.running);
  const guiMode = status?.display_mode === 'gui';
  const isHuman = status?.control_mode === 'human';
  const autoFollow = status?.auto_follow !== false;
  const frames = state.frames || [];
  const activeProfileEntry = (state.profiles || []).find((p) => p.profile === state.profile) || null;

  // Keep real viewable charts, schematics, layouts, and structured Review Cards, deduplicated.
  const artifactFrames = useMemo(() => {
    const raw = frames.filter(
      (f) => f.kind === 'artifact' || f.kind === 'snap.wave' || f.kind === 'review.card',
    );
    const seenWaveKeys = new Set();
    // Prefer artifact frames carrying waveSpec (supports both interactive + PNG toggle)
    for (const f of raw) {
      if (f.kind === 'artifact' && f.waveSpec?.runId) {
        seenWaveKeys.add(`${f.waveSpec.runId}|${f.waveSpec.signals || ''}|${f.waveSpec.analysis || ''}`);
      }
    }
    const deduped = [];
    const seenSnapKeys = new Set();
    for (const f of raw) {
      if (f.kind === 'snap.wave') {
        const key = `${f.data?.run_id || ''}|${f.data?.signals || ''}|${f.data?.analysis || ''}`;
        if (seenWaveKeys.has(key) || seenSnapKeys.has(key)) continue;
        seenSnapKeys.add(key);
      }
      deduped.push(f);
    }
    return deduped;
  }, [frames]);

  const selectedFrame = useMemo(() => {
    if (selectedFrameId) {
      return artifactFrames.find((f) => f.id === selectedFrameId) || frames.find((f) => f.id === selectedFrameId) || null;
    }
    return artifactFrames[artifactFrames.length - 1] || null;
  }, [frames, artifactFrames, selectedFrameId]);

  useEffect(() => {
    if (typeof bindRefresh !== 'function') return undefined;
    return bindRefresh(() => {
      void store.refresh(sessionId, true);
      setConnectEpoch((n) => n + 1);
    });
  }, [bindRefresh, store, sessionId]);

  const showQuickToast = (text) => {
    setActionToast(text);
    setTimeout(() => setActionToast((cur) => (cur === text ? null : cur)), 3200);
  };

  const handleModeSwitch = useCallback(
    async (targetMode, { saveUnsaved = false, discardUnsaved = false } = {}) => {
      setBusy(true);
      setModeError(null);
      setUnsavedPrompt(false);
      try {
        await store.setMode(sessionId, {
          mode: targetMode,
          saveUnsaved,
          discardUnsaved,
          notifyAgent: targetMode === 'agent' && notifyOnHandback,
        });
        if (targetMode === 'human') {
          setSelectedFrameId(null);
          await store.setStageMode(sessionId, 'virtuoso');
        }
      } catch (err) {
        const raw = err?.message || String(err);
        if (raw.includes('Unsaved GUI edits')) {
          setUnsavedPrompt(true);
        }
        setModeError(translateError(raw, lang));
      } finally {
        setBusy(false);
      }
    },
    [store, sessionId, notifyOnHandback, lang],
  );

  const handleEnableGui = async () => {
    setBusy(true);
    setModeError(null);
    try {
      await store.switchToGui(sessionId);
      setSelectedFrameId(null);
      await store.setStageMode(sessionId, 'virtuoso');
      setConnectEpoch((n) => n + 1);
    } catch (err) {
      setModeError(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const handleCadenceAction = async (action) => {
    setBusy(true);
    setModeError(null);
    try {
      const res = await store.guiAction(sessionId, action);
      if (action === 'check_save') {
        const count = Array.isArray(res?.result) ? res.result[2] : 1;
        showQuickToast(t.cadenceActionSaved(count));
      } else {
        showQuickToast(t.cadenceActionDone);
      }
    } catch (err) {
      setModeError(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const handleAutoFollow = async () => {
    setBusy(true);
    setModeError(null);
    try {
      await store.setMode(sessionId, { autoFollow: !autoFollow });
    } catch (err) {
      setModeError(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const handleRefocus = async () => {
    const focus = status?.focus;
    if (!focus?.lib || !focus?.cell || !focus?.view) {
      await handleCadenceAction('fit');
      return;
    }
    setBusy(true);
    setModeError(null);
    try {
      await store.focusView(sessionId, {
        lib: focus.lib,
        cell: focus.cell,
        view: focus.view,
        inst: focus.inst || undefined,
      });
    } catch (err) {
      setModeError(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const handleStartAiSetupFromMenu = async () => {
    setBusy(true);
    setModeError(null);
    try {
      const res = await store.askAgentSetup(sessionId, {});
      if (res?.delivered) {
        showQuickToast(t.connectSentChat);
      } else if (res?.suggestedPrompt) {
        setConnectModalOpts({ defaultManualOpen: false, initialCopyPrompt: res.suggestedPrompt });
        setActiveModal('connect');
      }
    } catch (err) {
      setModeError(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const hasAnyHighlights = useMemo(
    () =>
      Object.values(state.highlights || {}).some(
        (entry) => Array.isArray(entry?.items) && entry.items.length > 0,
      ),
    [state.highlights],
  );

  const selectionSig = (sel) => {
    if (!sel || !sel.selection_count) return '';
    const keys = (sel.items || [])
      .slice(0, 8)
      .map((i) => `${i.obj_type}:${i.name || i.net || i.label || ''}`)
      .join('|');
    return `${sel.lib || ''}/${sel.cell || ''}/${sel.view || ''}:${sel.selection_count}:${keys}`;
  };

  const syncLiveSelection = useCallback(async () => {
    if (!running || !guiMode || selSyncInFlightRef.current) return;
    selSyncInFlightRef.current = true;
    try {
      const sel = await store.getSelection(sessionId);
      if (sel && sel.selection_count > 0) {
        setLiveSelection(sel);
      } else {
        setLiveSelection(null);
        setSelDismissedSig('');
      }
    } catch {
      // silent background sync
    } finally {
      selSyncInFlightRef.current = false;
    }
  }, [running, guiMode, store, sessionId]);

  const activeLiveSelection = useMemo(() => {
    if (!liveSelection || !liveSelection.selection_count) return null;
    const sig = selectionSig(liveSelection);
    if (selDismissedSig && selDismissedSig === sig) return null;
    return liveSelection;
  }, [liveSelection, selDismissedSig]);

  const handleOpenSelectionReview = (sel) => {
    if (!sel || !sel.selection_count) return;
    setRegionMode(false);
    setReviewDraft({
      id: `sel-${Date.now()}`,
      mode: 'selection',
      loading: false,
      cropDataUrl: null,
      context: sel,
    });
  };

  const handleVncRegionCaptured = async ({ cropDataUrl, cropPx }) => {
    setRegionMode(false);
    const draftId = `vnc-${Date.now()}`;
    const baseCtx = {
      lib: status?.focus?.lib || '',
      cell: status?.focus?.cell || '',
      view: status?.focus?.view || '',
      crop_px: cropPx || null,
    };
    setReviewDraft({
      id: draftId,
      mode: 'vnc-region',
      loading: true,
      cropDataUrl,
      context: baseCtx,
    });
    try {
      const sel = await store.getSelection(sessionId);
      setReviewDraft((cur) =>
        cur && cur.id === draftId
          ? {
              ...cur,
              loading: false,
              context: {
                ...cur.context,
                lib: sel?.lib || cur.context.lib,
                cell: sel?.cell || cur.context.cell,
                view: sel?.view || cur.context.view,
                view_bbox: sel?.view_bbox || null,
                selection: sel?.selection_count ? sel : null,
              },
            }
          : cur,
      );
    } catch {
      setReviewDraft((cur) => (cur && cur.id === draftId ? { ...cur, loading: false } : cur));
    }
  };

  const handleArtifactRegionCaptured = async ({ cropDataUrl, oaBbox, lib, cell, view, frameTitle }) => {
    setRegionMode(false);
    const draftId = `reg-${Date.now()}`;
    const canQuery = Boolean(running && oaBbox && lib && cell && view);
    setReviewDraft({
      id: draftId,
      mode: 'region',
      loading: canQuery,
      cropDataUrl,
      context: {
        lib,
        cell,
        view,
        frame_title: frameTitle || '',
        bbox: oaBbox,
        region: null,
      },
    });
    if (!canQuery) return;
    try {
      const region = await store.queryRegion(sessionId, { lib, cell, view, bbox: oaBbox });
      setReviewDraft((cur) =>
        cur && cur.id === draftId
          ? { ...cur, loading: false, context: { ...cur.context, region } }
          : cur,
      );
    } catch {
      setReviewDraft((cur) => (cur && cur.id === draftId ? { ...cur, loading: false } : cur));
    }
  };

  const handleAskWaveform = ({ cropDataUrl, context }) => {
    setRegionMode(false);
    setReviewDraft({
      id: `wave-${Date.now()}`,
      mode: 'waveform',
      loading: false,
      cropDataUrl,
      context,
    });
  };

  const handleCrossProbe = async ({ lib, cell, inst = '', net = '', targetView = '' }) => {
    if (!lib || !cell) return;
    setBusy(true);
    setModeError(null);
    try {
      const res = await store.crossProbe(sessionId, {
        lib,
        cell,
        inst,
        net,
        view: targetView,
        highlight: true,
        zoom: true,
      });
      if (res?.crossprobe) {
        setReviewDraft({
          id: `cp-${Date.now()}`,
          mode: 'crossprobe',
          loading: false,
          cropDataUrl: null,
          context: res.crossprobe,
        });
      }
      if (guiMode) {
        setSelectedFrameId(null);
        await store.setStageMode(sessionId, 'virtuoso');
      }
    } catch (err) {
      setModeError(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const handleClearHighlights = async (opts = {}) => {
    setBusy(true);
    setModeError(null);
    try {
      await store.clearHighlight(sessionId, opts);
    } catch (err) {
      setModeError(translateError(err?.message || String(err), lang));
    } finally {
      setBusy(false);
    }
  };

  const scrubbingArtifact = Boolean(
    selectedFrameId &&
      (selectedFrame?.kind === 'artifact' ||
        selectedFrame?.kind === 'snap.wave' ||
        selectedFrame?.kind === 'review.card'),
  );
  const showVnc =
    !detached &&
    running &&
    guiMode &&
    !scrubbingArtifact &&
    (isHuman ||
      state.stageMode === 'virtuoso' ||
      (state.stageMode === 'auto' && state.activeStageKind !== 'artifact'));

  const showWelcomeHub = detached || (!running && artifactFrames.length === 0);
  const offlineProfile =
    !detached && !running && (state.profiles || []).length > 0 ? state.profile : null;

  const headerCaption = !running
    ? ''
    : isHuman
      ? `${status?.focus?.cell || ''}${status?.focus?.view ? `/${status.focus.view}` : ''}`
      : !showVnc && selectedFrame
        ? friendlyFrameTitle(selectedFrame, lang)
        : status?.focus
          ? `${status.focus.cell}/${status.focus.view}`
          : '';

  return (
    <div ref={stageRef} className="vh-stage">
      <div className="vh-stage-header">
        <div className="vh-stage-title">
          <EnvironmentMenu
            sessionId={sessionId}
            store={store}
            state={state}
            running={running}
            isHuman={isHuman}
            showVnc={showVnc}
            busy={busy}
            onStartAiSetup={handleStartAiSetupFromMenu}
            onOpenManualConnect={() => {
              setConnectModalOpts({ defaultManualOpen: true, initialCopyPrompt: null });
              setActiveModal('connect');
            }}
            onOpenDoctor={() => setActiveModal('doctor')}
            onRequestStopDaemon={() => setActiveModal('stop-confirm')}
            onDetached={() => {
              setSelectedFrameId(null);
              setLiveSelection(null);
              setReviewDraft(null);
              setModeError(null);
              setUnsavedPrompt(false);
            }}
            onSwitched={() => {
              setSelectedFrameId(null);
              setLiveSelection(null);
              setReviewDraft(null);
              setModeError(null);
              setConnectEpoch((n) => n + 1);
            }}
          />
          {running && (
            <ProjectMenu
              sessionId={sessionId}
              store={store}
              status={status}
              busy={busy}
              onOpenNewProject={() => setActiveModal('new-project')}
              onSwitched={(projName) => {
                setSelectedFrameId(null);
                showQuickToast(t.projSwitchedToast(projName));
              }}
            />
          )}
          {headerCaption && (
            <span className="vh-stage-caption" title={headerCaption}>
              {headerCaption}
            </span>
          )}
        </div>

        <div className="vh-stage-controls">
          {!showWelcomeHub && (
            <div className="vh-seg" role="tablist">
              {[
                { id: 'auto', label: t.segAuto },
                { id: 'virtuoso', label: t.segVirtuoso },
                { id: 'artifact', label: t.segSnaps },
              ].map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  data-active={String(state.stageMode === opt.id && !selectedFrameId)}
                  onClick={() => {
                    setSelectedFrameId(null);
                    void store.setStageMode(sessionId, opt.id);
                  }}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          )}

          {running && guiMode && (
            <button
              type="button"
              className={`vh-btn vh-btn-sm ${isHuman ? 'vh-btn-amber' : 'vh-btn-primary'}`}
              disabled={busy}
              onClick={() => handleModeSwitch(isHuman ? 'agent' : 'human')}
            >
              {busy ? '...' : isHuman ? t.btnHandBack : t.btnTakeOver}
            </button>
          )}

          {variant === 'conversation' && onOpenSplit && !isFullscreen && (
            <button type="button" className="vh-btn vh-btn-sm" onClick={onOpenSplit}>
              {t.btnSplitSide}
            </button>
          )}

          <button
            type="button"
            className={`vh-btn vh-btn-sm vh-btn-icon ${isFullscreen ? 'vh-btn-active' : ''}`}
            title={isFullscreen ? t.btnExitFs : t.btnFullscreen}
            onClick={toggleFullscreen}
          >
            {isFullscreen ? t.btnExitFs : '⛶'}
          </button>

          <button
            type="button"
            className="vh-btn vh-btn-sm vh-btn-icon"
            title={t.btnReconnect}
            onClick={() => {
              void store.refresh(sessionId, true);
              setConnectEpoch((n) => n + 1);
            }}
          >
            ↻
          </button>
        </div>
      </div>

      {running && !isHuman && (
        <div className="vh-stage-subbar">
          <div className="vh-subbar-group">
            <button
              type="button"
              className="vh-subbar-btn"
              disabled={busy}
              onClick={() => setActiveModal('libs')}
            >
              {t.btnLibs}
            </button>
            {status?.workspace && (
              <button
                type="button"
                className="vh-subbar-btn"
                disabled={busy}
                onClick={() => setActiveModal('draft')}
              >
                {t.btnDraftCommit}
              </button>
            )}
            {guiMode && (showVnc || hasAnyHighlights) && (
              <>
                <span className="vh-subbar-sep" aria-hidden="true" />
                {showVnc && (
                  <button
                    type="button"
                    className={`vh-subbar-btn ${regionMode ? 'vh-subbar-btn-active' : 'vh-subbar-btn-review'}`}
                    disabled={busy}
                    title={t.btnAskRegionTitle}
                    onClick={() => setRegionMode((v) => !v)}
                  >
                    {regionMode ? t.btnAskRegionActive : t.btnAskRegion}
                  </button>
                )}
                {hasAnyHighlights && (
                  <button
                    type="button"
                    className="vh-subbar-btn"
                    disabled={busy}
                    onClick={() => void handleClearHighlights()}
                  >
                    {t.btnClearHighlights}
                  </button>
                )}
              </>
            )}
          </div>

          <div className="vh-subbar-group">
            {guiMode && (
              <>
                <button
                  type="button"
                  className="vh-subbar-btn"
                  disabled={busy}
                  onClick={handleRefocus}
                >
                  {t.btnFit}
                </button>
                <button
                  type="button"
                  className="vh-subbar-btn vh-subbar-toggle"
                  data-on={String(autoFollow)}
                  disabled={busy}
                  onClick={handleAutoFollow}
                >
                  <span className="vh-subbar-dot" aria-hidden="true" />
                  <span>{autoFollow ? t.btnFollowOn : t.btnFollowOff}</span>
                </button>
              </>
            )}
            {!showWelcomeHub && (
              <span
                className={`vh-badge ${showVnc ? 'vh-badge-watch' : 'vh-badge-artifact'}`}
                style={{ fontSize: 10.5, padding: '1px 7px' }}
              >
                {showVnc ? t.badgeLiveWatch : t.badgeStageWave}
              </span>
            )}
          </div>
        </div>
      )}

      {state.isVirtuosoPreset === false && !dismissPresetTip && (
        <div className="vh-preset-banner">
          <span>{t.presetNotice}</span>
          <button type="button" className="vh-btn vh-btn-sm" onClick={() => setDismissPresetTip(true)}>
            {t.btnClose}
          </button>
        </div>
      )}

      {isHuman && (
        <div className="vh-stage-banner">
          <div className="vh-subbar-group">
            <span className="vh-badge vh-badge-human" style={{ fontSize: 10.5, padding: '1px 7px' }}>
              {t.badgeHuman}
            </span>
            <button
              type="button"
              className="vh-btn vh-btn-sm vh-btn-primary"
              disabled={busy}
              onClick={() => handleCadenceAction('check_save')}
            >
              {t.cadenceCheckSave}
            </button>
            <button
              type="button"
              className="vh-btn vh-btn-sm"
              disabled={busy}
              onClick={() => handleCadenceAction('fit')}
            >
              {t.cadenceFit}
            </button>
            <button
              type="button"
              className="vh-btn vh-btn-sm"
              disabled={busy}
              onClick={() => handleCadenceAction('undo')}
            >
              {t.cadenceUndo}
            </button>
            <button
              type="button"
              className="vh-btn vh-btn-sm"
              disabled={busy}
              onClick={() => handleCadenceAction('lib_manager')}
            >
              {t.cadenceLibMgr}
            </button>
            {(showVnc || hasAnyHighlights) && <span className="vh-subbar-sep" aria-hidden="true" />}
            {showVnc && (
              <button
                type="button"
                className={`vh-btn vh-btn-sm ${regionMode ? 'vh-btn-review-active' : 'vh-btn-review-accent'}`}
                disabled={busy}
                title={t.btnAskRegionTitle}
                onClick={() => setRegionMode((v) => !v)}
              >
                {regionMode ? t.btnAskRegionActive : t.btnAskRegion}
              </button>
            )}
            {hasAnyHighlights && (
              <button
                type="button"
                className="vh-btn vh-btn-sm"
                disabled={busy}
                onClick={() => void handleClearHighlights()}
              >
                {t.btnClearHighlights}
              </button>
            )}
          </div>
          <label className="vh-subbar-group" style={{ cursor: 'pointer', gap: 5 }}>
            <input
              type="checkbox"
              checked={notifyOnHandback}
              onChange={(e) => setNotifyOnHandback(e.target.checked)}
            />
            <span>{t.humanNotifyCheck}</span>
          </label>
        </div>
      )}

      {isHuman && isFullscreen && (
        <div className="vh-fs-tip">{t.cadenceFsEscHint}</div>
      )}

      {actionToast && (
        <div className="vh-ok-banner" style={{ margin: '6px 10px 0' }}>{actionToast}</div>
      )}

      {modeError && (
        <div className="vh-error" style={{ margin: '8px 10px 0' }}>
          <div><strong>{unsavedPrompt ? t.unsavedTitle : modeError}</strong></div>
          {unsavedPrompt && (
            <>
              <div className="vh-hint" style={{ marginTop: 4 }}>{t.unsavedHint}</div>
              <div className="vh-actions" style={{ marginTop: 6 }}>
                <button
                  type="button"
                  className="vh-btn vh-btn-sm vh-btn-primary"
                  disabled={busy}
                  onClick={() => handleModeSwitch('agent', { saveUnsaved: true })}
                >
                  {busy ? '...' : t.btnSaveAndHandBack}
                </button>
                <button
                  type="button"
                  className="vh-btn vh-btn-sm vh-btn-amber"
                  disabled={busy}
                  onClick={() => handleModeSwitch('agent', { discardUnsaved: true })}
                >
                  {t.btnDiscardAndHandBack}
                </button>
              </div>
            </>
          )}
        </div>
      )}

      <div className="vh-stage-body">
        {showVnc ? (
          <VirtuosoVncViewport
            sessionId={sessionId}
            store={store}
            isHuman={isHuman}
            visible={visible}
            connectEpoch={connectEpoch}
            regionMode={regionMode}
            onRegionCaptured={(payload) => void handleVncRegionCaptured(payload)}
            onCanvasActivity={() => void syncLiveSelection()}
            liveSelection={activeLiveSelection}
            hideSelectionPill={Boolean(reviewDraft)}
            onAskSelection={handleOpenSelectionReview}
            onCrossProbe={(opts) => void handleCrossProbe(opts)}
            onDismissSelection={() => setSelDismissedSig(selectionSig(liveSelection))}
            onReconnect={() => {
              void store.refresh(sessionId, true);
              setConnectEpoch((n) => n + 1);
            }}
          />
        ) : showWelcomeHub ? (
          <div className="vh-empty vh-empty-hub">
            <VirtuosoGlyph size={30} />
            <QuickConnectBox
              sessionId={sessionId}
              store={store}
              sshHosts={state.sshHosts || []}
              profiles={state.profiles || []}
              detached={detached}
              offlineProfile={offlineProfile}
              offlineError={state.lastError}
              onRetry={() => store.selectProfile(sessionId, state.profile)}
            />
          </div>
        ) : state.stageMode === 'virtuoso' && (!running || !guiMode) ? (
          <div className="vh-empty">
            <VirtuosoGlyph size={30} />
            <div className="vh-empty-title">
              {!running ? t.noDaemonTitle : t.headlessTitle}
            </div>
            <div className="vh-hint" style={{ maxWidth: 400 }}>
              {!running ? t.noDaemonHint : t.headlessHint}
            </div>
            {running && !guiMode && (
              <button
                type="button"
                className="vh-btn vh-btn-primary"
                disabled={busy}
                onClick={handleEnableGui}
              >
                {busy ? '...' : t.btnOpenGui}
              </button>
            )}
          </div>
        ) : (
          <ArtifactViewport
            sessionId={sessionId}
            store={store}
            frame={selectedFrame}
            defaultFocus={status?.focus}
            highlights={state.highlights}
            regionMode={regionMode}
            onToggleRegionMode={() => setRegionMode((v) => !v)}
            onClearHighlights={(opts) => void handleClearHighlights(opts)}
            onRegionCaptured={(payload) => void handleArtifactRegionCaptured(payload)}
            onAskWaveform={handleAskWaveform}
            onFocused={() => {
              setSelectedFrameId(null);
              void store.setStageMode(sessionId, 'virtuoso');
            }}
            onCrossProbed={(cpData) => {
              setReviewDraft({
                id: `cp-${Date.now()}`,
                mode: 'crossprobe',
                loading: false,
                cropDataUrl: null,
                context: cpData,
              });
              if (guiMode) {
                setSelectedFrameId(null);
                void store.setStageMode(sessionId, 'virtuoso');
              }
            }}
          />
        )}
      </div>

      {reviewDraft && (
        <ReviewComposerBar
          sessionId={sessionId}
          store={store}
          draft={reviewDraft}
          isHuman={isHuman}
          onClose={() => setReviewDraft(null)}
          onSent={(msg) => showQuickToast(msg)}
          onCrossProbe={(opts) => void handleCrossProbe(opts)}
          onJumpView={({ lib, cell, view }) => {
            void store.focusView(sessionId, { lib, cell, view }).then(() => {
              if (guiMode) {
                setSelectedFrameId(null);
                void store.setStageMode(sessionId, 'virtuoso');
              }
            });
          }}
        />
      )}

      {!detached && artifactFrames.length > 0 && (
        <div className="vh-timeline" aria-label={t.timelineLabel}>
          <span className="vh-timeline-label">{t.timelineLabel}</span>
          {running && guiMode && (
            <button
              type="button"
              className="vh-chip"
              data-selected={String(showVnc)}
              onClick={() => {
                setSelectedFrameId(null);
                void store.setStageMode(sessionId, 'virtuoso');
              }}
            >
              <span className="vh-dot vh-dot-live" />
              <span>{t.timelineLive}</span>
            </button>
          )}
          {artifactFrames.slice(-24).map((frame) => {
            const title = friendlyFrameTitle(frame, lang);
            const active = !showVnc && selectedFrame?.id === frame.id;
            return (
              <button
                key={frame.id}
                type="button"
                className="vh-chip"
                data-selected={String(active)}
                title={`${title} (${formatTimeShort(frame.ts)})`}
                onClick={() => {
                  setSelectedFrameId(frame.id);
                  if (state.stageMode === 'virtuoso') {
                    void store.setStageMode(sessionId, 'auto');
                  }
                }}
              >
                {frame.pinned && <span aria-hidden="true">★</span>}
                <span>{title}</span>
              </button>
            );
          })}
        </div>
      )}

      {activeModal === 'libs' && (
        <LibraryBrowserOverlay
          sessionId={sessionId}
          store={store}
          onFocused={() => {
            setSelectedFrameId(null);
            void store.setStageMode(sessionId, 'virtuoso');
          }}
          onClose={() => setActiveModal(null)}
        />
      )}
      {activeModal === 'draft' && (
        <DraftManagerOverlay
          sessionId={sessionId}
          store={store}
          projectName={status?.project || ''}
          onClose={() => setActiveModal(null)}
        />
      )}
      {activeModal === 'new-project' && (
        <NewProjectOverlay
          sessionId={sessionId}
          store={store}
          onCreated={(proj) => {
            setSelectedFrameId(null);
            showQuickToast(t.projCreatedToast(proj?.project || ''));
          }}
          onClose={() => setActiveModal(null)}
        />
      )}
      {activeModal === 'doctor' && (
        <DoctorOverlay
          sessionId={sessionId}
          store={store}
          onClose={() => setActiveModal(null)}
        />
      )}
      {activeModal === 'connect' && (
        <div className="vh-modal-backdrop" onClick={() => setActiveModal(null)}>
          <div className="vh-modal" onClick={(e) => e.stopPropagation()}>
            <div className="vh-modal-head">
              <strong>{t.connectTitle}</strong>
              <button type="button" className="vh-btn vh-btn-sm" onClick={() => setActiveModal(null)}>
                {t.btnClose}
              </button>
            </div>
            <div className="vh-modal-body">
              <QuickConnectBox
                sessionId={sessionId}
                store={store}
                sshHosts={state.sshHosts || []}
                profiles={state.profiles || []}
                detached={detached}
                defaultManualOpen={Boolean(connectModalOpts?.defaultManualOpen)}
                initialCopyPrompt={connectModalOpts?.initialCopyPrompt || null}
                inModal
                onDone={() => {
                  setActiveModal(null);
                  setConnectEpoch((n) => n + 1);
                }}
              />
            </div>
          </div>
        </div>
      )}
      {activeModal === 'stop-confirm' && (
        <StopDaemonConfirmModal
          sessionId={sessionId}
          store={store}
          profileName={state.profile}
          hostLabel={
            activeProfileEntry?.host === 'local'
              ? t.connectOptLocal
              : activeProfileEntry?.host || ''
          }
          onClosed={() => setActiveModal(null)}
          onStopped={() => {
            setSelectedFrameId(null);
            setModeError(null);
            setUnsavedPrompt(false);
          }}
        />
      )}
    </div>
  );
}

/** Right Sidebar Live Stage Tab Body (side-by-side split view) */
function LiveStageSidebarBody({ sessionId, useTabInfo, store }) {
  const { tab } = useTabInfo();
  const bindRefresh = useCallback(
    (fn) => tab.actions.bindCommands({ refresh: fn }),
    [tab.actions],
  );
  return (
    <LiveStageCore
      sessionId={sessionId}
      store={store}
      visible={tab.visible}
      variant="sidebar"
      bindRefresh={bindRefresh}
    />
  );
}

/** 3rd Conversation View ("对话 | 轨迹 | 实时画布") docked above the composer */
function LiveStageConversationView({ sessionId, store, openLiveSidebar }) {
  const onOpenSplit = useCallback(
    () => openLiveSidebar(sessionId),
    [openLiveSidebar, sessionId],
  );
  return (
    <div className="vh-stage-conv">
      <LiveStageCore
        sessionId={sessionId}
        store={store}
        visible={true}
        variant="conversation"
        onOpenSplit={onOpenSplit}
      />
    </div>
  );
}

function LiveStageTitle({ sessionId, store }) {
  const { t } = useMemo(() => getTranslator(), []);
  const state = useVirtuosoState(store, sessionId);
  const isHuman = state.status?.control_mode === 'human';
  const guiLive = state.status?.running && state.status?.display_mode === 'gui';
  return (
    <span className="vh-tab-title">
      <span
        className={
          isHuman ? 'vh-dot vh-dot-human' : guiLive ? 'vh-dot vh-dot-live' : 'vh-dot vh-dot-off'
        }
      />
      <span>{t.sidebarTabTitle}</span>
    </span>
  );
}

function mapJobStatus(jobState) {
  if (jobState === 'running') return 'running';
  if (jobState === 'queued') return 'waiting';
  if (jobState === 'succeeded') return 'done';
  return 'failed';
}

export const inject = ['connection', 'slots', 'sidebarRight', 'sidebarRightTabs'];

export function apply(ctx) {
  const store = createVirtuosoClientStore(ctx);
  ctx.effect(() => () => store.dispose(), 'virtuoso-harness: client store');

  const openLiveStage = (sessionId) => {
    ctx.sidebarRight.openTabIn(sessionId, LIVE_TAB_KIND, { revealIfOpened: true });
  };

  // 0. Register 3rd Conversation View ("对话 | 轨迹 | 实时画布")
  ctx.effect(
    () =>
      ctx.slots.inject('conversation.view', () =>
        ctx.slots.register(
          {
            name: 'conversation.view',
            id: LIVE_VIEW_ID,
            order: 20,
            label: () => getTranslator().t.convViewLabel,
            inject: (sessionId) => ({ sessionId, store, openLiveSidebar: openLiveStage }),
          },
          LiveStageConversationView,
        ),
      ),
    'virtuoso-harness: conversation view',
  );

  // 1. Register Right Sidebar Live Stage tab
  ctx.effect(
    () =>
      ctx.sidebarRightTabs.register({
        id: LIVE_TAB_ID,
        kind: LIVE_TAB_KIND,
        multiple: false,
        keepMounted: true,
        priority: 'extension',
        title: () => getTranslator().t.sidebarTabTitle,
        guide: [
          {
            id: 'live',
            order: 45,
            title: () => getTranslator().t.sidebarGuideTitle,
            description: () => getTranslator().t.sidebarGuideDesc,
            icon: VirtuosoGlyph,
          },
        ],
      }),
    'virtuoso-harness: sidebarRight tab type',
  );

  ctx.effect(
    () =>
      ctx.slots.inject('sidebar.right.pane.tab', () =>
        ctx.slots.register(
          {
            name: 'sidebar.right.pane.tab',
            key: LIVE_TAB_ID,
            inject: (sessionId) => ({ sessionId, store }),
          },
          LiveStageSidebarBody,
        ),
      ),
    'virtuoso-harness: sidebarRight tab body',
  );

  ctx.effect(
    () =>
      ctx.slots.inject('sidebar.right.pane.tab.title', () =>
        ctx.slots.register(
          {
            name: 'sidebar.right.pane.tab.title',
            key: LIVE_TAB_ID,
            inject: (sessionId) => ({ sessionId, store }),
          },
          LiveStageTitle,
        ),
      ),
    'virtuoso-harness: sidebarRight tab title',
  );

  // 2. Register Session Panel "Cadence Virtuoso" section
  ctx.effect(
    () =>
      ctx.slots.inject('conversation.session.panel.section', () =>
        ctx.slots.register(
          {
            name: 'conversation.session.panel.section',
            id: 'virtuoso',
            order: 50,
            label: () => getTranslator().t.sessionPanelTitle,
            inject: (sessionId) => ({ sessionId, store, openLiveStage }),
          },
          VirtuosoSessionSection,
        ),
      ),
    'virtuoso-harness: session panel section',
  );

  // 3. Register Session Panel Activities for simulation & verification jobs
  ctx.inject(['sessionPanelActivities'], (scope) => {
    scope.effect(
      () =>
        scope.sessionPanelActivities.register({
          id: 'virtuoso-sims',
          order: 280,
          title: () => getTranslator().t.simActivitiesTitle,
          observe: (sessionId) => {
            const source = store.observe(sessionId);
            let lastJobs = null;
            let cachedItems = [];
            return {
              getSnapshot: () => {
                const jobs = source.getSnapshot().jobs || [];
                if (jobs !== lastJobs) {
                  lastJobs = jobs;
                  const { lang, t } = getTranslator();
                  cachedItems = jobs.slice(0, 12).map((job) => {
                    const status = mapJobStatus(job.state);
                    const startMs = (job.started_at || job.submitted_at || 0) * 1000;
                    const endMs = (job.finished_at || 0) * 1000;
                    const title = formatJobTitle(job, lang);
                    const stateLbl =
                      status === 'running'
                        ? t.simStateRunning
                        : status === 'waiting'
                          ? t.simStateQueued
                          : status === 'done'
                            ? t.simStateDone
                            : t.simStateFailed;
                    return {
                      id: job.run_id,
                      status,
                      text: `${title} · ${stateLbl}`,
                      time: status === 'running' ? startMs || undefined : endMs || startMs || undefined,
                      action: {
                        kind: 'goto',
                        onClick: () => {
                          void store.setStageMode(sessionId, 'artifact');
                          openLiveStage(sessionId);
                        },
                      },
                      details: {
                        title,
                        description: [
                          ...(job.diagnostic
                            ? [job.diagnostic]
                            : job.error
                              ? [translateError(job.error, lang)]
                              : [stateLbl]),
                        ],
                      },
                    };
                  });
                }
                return cachedItems;
              },
              subscribe: source.subscribe,
            };
          },
        }),
      'virtuoso-harness: sim activities',
    );
  });

  ctx.effect(
    () =>
      ctx.slots.inject('conversation.session.panel.activity.icon', () =>
        ctx.slots.register(
          {
            name: 'conversation.session.panel.activity.icon',
            key: 'virtuoso-sims',
          },
          () => <VirtuosoGlyph size={16} />,
        ),
      ),
    'virtuoso-harness: sim activity icon',
  );
}
