/**
 * Cadence-designer-friendly overlays for Live Stage & Session Panel:
 * - LibraryBrowserOverlay: visual Library Manager (Lib -> Cell -> schematic/layout/symbol -> focus)
 * - DraftManagerOverlay: visual Scratch diff + explicit Save to Formal Library / Discard Draft
 * - DoctorOverlay: plain-language Environment Health Check (green/amber/red status lights)
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { formatViewBadge, getTranslator, translateError } from './i18n.js';

export function LibraryBrowserOverlay({ sessionId, store, onClose, onFocused }) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const [libs, setLibs] = useState([]);
  const [selectedLib, setSelectedLib] = useState('');
  const [cells, setCells] = useState([]);
  const [query, setQuery] = useState('');
  const [showBuiltin, setShowBuiltin] = useState(false);
  const [loadingLibs, setLoadingLibs] = useState(true);
  const [loadingCells, setLoadingCells] = useState(false);
  const [openingKey, setOpeningKey] = useState('');
  const [err, setErr] = useState(null);

  const loadLibs = useCallback(async () => {
    setLoadingLibs(true);
    setErr(null);
    try {
      const res = await store.listLibs(sessionId);
      const list = res?.libs || [];
      setLibs(list);
      const preferred =
        list.find((l) => l.category === 'scratch') ||
        list.find((l) => l.category === 'user') ||
        list.find((l) => l.category === 'pdk') ||
        list[0];
      if (preferred) setSelectedLib((prev) => prev || preferred.name);
    } catch (e) {
      setErr(translateError(e?.message || String(e), lang));
    } finally {
      setLoadingLibs(false);
    }
  }, [sessionId, store, lang]);

  useEffect(() => {
    void loadLibs();
  }, [loadLibs]);

  useEffect(() => {
    if (!selectedLib) {
      setCells([]);
      return undefined;
    }
    let alive = true;
    setLoadingCells(true);
    setErr(null);
    store
      .listCells(sessionId, selectedLib)
      .then((res) => {
        if (alive) setCells(res?.cells || []);
      })
      .catch((e) => {
        if (alive) setErr(translateError(e?.message || String(e), lang));
      })
      .finally(() => {
        if (alive) setLoadingCells(false);
      });
    return () => {
      alive = false;
    };
  }, [sessionId, store, selectedLib, lang]);

  const grouped = useMemo(() => {
    const groups = { scratch: [], user: [], pdk: [], builtin: [] };
    for (const item of libs) {
      (groups[item.category] || groups.user).push(item);
    }
    return groups;
  }, [libs]);

  const filteredCells = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return cells;
    return cells.filter((c) => String(c.cell || '').toLowerCase().includes(q));
  }, [cells, query]);

  const handleOpenView = async (lib, cell, view) => {
    const key = `${lib}/${cell}/${view}`;
    setOpeningKey(key);
    setErr(null);
    try {
      await store.focusView(sessionId, { lib, cell, view });
      onFocused?.();
      onClose?.();
    } catch (e) {
      setErr(translateError(e?.message || String(e), lang));
    } finally {
      setOpeningKey('');
    }
  };

  const renderLibGroup = (title, items, badgeClass = '') => {
    if (!items.length) return null;
    return (
      <div className="vh-lib-group">
        <div className="vh-lib-group-title">{title}</div>
        {items.map((item) => (
          <button
            key={item.name}
            type="button"
            className="vh-lib-item"
            data-active={String(selectedLib === item.name)}
            onClick={() => setSelectedLib(item.name)}
          >
            <span className="vh-lib-name">{item.name}</span>
            {item.tech && item.tech !== item.name && (
              <span className={`vh-mini-tag ${badgeClass}`}>{item.tech}</span>
            )}
            {item.category === 'pdk' && (
              <span className="vh-mini-tag vh-mini-pdk">PDK</span>
            )}
          </button>
        ))}
      </div>
    );
  };

  return (
    <div className="vh-modal-backdrop" onClick={onClose}>
      <div className="vh-modal vh-modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="vh-modal-head">
          <strong>{t.libBrowserTitle}</strong>
          <div style={{ display: 'flex', gap: 6 }}>
            <button type="button" className="vh-btn vh-btn-sm" onClick={loadLibs}>
              ↻
            </button>
            <button type="button" className="vh-btn vh-btn-sm" onClick={onClose}>
              {t.btnClose}
            </button>
          </div>
        </div>

        {err && <div className="vh-error" style={{ margin: '8px 12px 0' }}>{err}</div>}

        <div className="vh-lib-layout">
          <div className="vh-lib-sidebar">
            {loadingLibs ? (
              <div className="vh-hint" style={{ padding: 10 }}>...</div>
            ) : (
              <>
                {renderLibGroup(t.libGroupScratch, grouped.scratch)}
                {renderLibGroup(t.libGroupUser, grouped.user)}
                {renderLibGroup(t.libGroupPdk, grouped.pdk)}
                {grouped.builtin.length > 0 && (
                  <div className="vh-lib-group">
                    <button
                      type="button"
                      className="vh-lib-toggle"
                      onClick={() => setShowBuiltin((v) => !v)}
                    >
                      {showBuiltin ? '▾' : '▸'} {t.libGroupBuiltin} ({grouped.builtin.length})
                    </button>
                    {showBuiltin &&
                      grouped.builtin.map((item) => (
                        <button
                          key={item.name}
                          type="button"
                          className="vh-lib-item"
                          data-active={String(selectedLib === item.name)}
                          onClick={() => setSelectedLib(item.name)}
                        >
                          <span className="vh-lib-name">{item.name}</span>
                        </button>
                      ))}
                  </div>
                )}
              </>
            )}
          </div>

          <div className="vh-lib-main">
            <input
              className="vh-input"
              placeholder={t.libSearchPlaceholder}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <div className="vh-lib-cells">
              {!selectedLib ? (
                <div className="vh-hint" style={{ padding: 16 }}>{t.libPickPrompt}</div>
              ) : loadingCells ? (
                <div className="vh-hint" style={{ padding: 16 }}>...</div>
              ) : filteredCells.length === 0 ? (
                <div className="vh-hint" style={{ padding: 16 }}>{t.libEmptyCells}</div>
              ) : (
                filteredCells.slice(0, 120).map((cellObj) => {
                  const views = (cellObj.views || []).filter((v) =>
                    ['schematic', 'layout', 'symbol', 'cmos_sch'].includes(String(v).toLowerCase()),
                  );
                  const displayViews = views.length ? views : (cellObj.views || []).slice(0, 4);
                  return (
                    <div key={cellObj.cell} className="vh-cell-row">
                      <span className="vh-cell-name">{cellObj.cell}</span>
                      <div className="vh-cell-views">
                        {displayViews.map((v) => {
                          const key = `${selectedLib}/${cellObj.cell}/${v}`;
                          const isBusy = openingKey === key;
                          return (
                            <button
                              key={v}
                              type="button"
                              className={`vh-btn vh-btn-sm ${v === 'schematic' || v === 'layout' ? 'vh-btn-primary' : ''}`}
                              disabled={Boolean(openingKey)}
                              onClick={() => handleOpenView(selectedLib, cellObj.cell, v)}
                            >
                              {isBusy ? t.libOpening : formatViewBadge(v, t)}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

export function DraftManagerOverlay({ sessionId, store, projectName = '', onClose }) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const [diff, setDiff] = useState(null);
  const [snapshots, setSnapshots] = useState([]);
  const [snapUnsupported, setSnapUnsupported] = useState(false);
  const [snapLabel, setSnapLabel] = useState('');
  const [snapNote, setSnapNote] = useState('');
  const [confirmRestore, setConfirmRestore] = useState(null);

  const [branches, setBranches] = useState([]);
  const [activeBranch, setActiveBranch] = useState('main');
  const [branchUnsupported, setBranchUnsupported] = useState(false);
  const [branchName, setBranchName] = useState('');
  const [branchNote, setBranchNote] = useState('');
  const [branchCompare, setBranchCompare] = useState(null);

  const [selectedCells, setSelectedCells] = useState([]);
  const [keepRemaining, setKeepRemaining] = useState(true);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [confirmAction, setConfirmAction] = useState(null); // 'commit' | 'discard' | null
  const [err, setErr] = useState(null);
  const [notice, setNotice] = useState(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const [diffRes, snapRes, branchRes] = await Promise.allSettled([
        store.wsDiff(sessionId),
        store.wsSnapshots ? store.wsSnapshots(sessionId) : Promise.reject(new Error('unsupported')),
        store.wsBranches ? store.wsBranches(sessionId) : Promise.reject(new Error('unsupported')),
      ]);
      if (diffRes.status === 'fulfilled') {
        const dVal = diffRes.value;
        setDiff(dVal);
        const cells = Array.from(
          new Set([
            ...(dVal?.all_dirty_cells || []),
            ...(dVal?.views || []).map((v) => v.cell),
            ...(dVal?.changes || []).map((c) => c.cell),
          ].filter(Boolean)),
        );
        setSelectedCells(cells);
      } else {
        setErr(translateError(diffRes.reason?.message || String(diffRes.reason), lang));
      }
      if (snapRes.status === 'fulfilled') {
        setSnapshots(snapRes.value?.snapshots || []);
        setSnapUnsupported(false);
      } else {
        const msg = String(snapRes.reason?.message || '');
        if (msg.includes('Unknown method') || msg.includes('unsupported')) {
          setSnapUnsupported(true);
        }
      }
      if (branchRes.status === 'fulfilled') {
        setBranches(branchRes.value?.branches || []);
        setActiveBranch(branchRes.value?.active_branch || 'main');
        setBranchUnsupported(false);
      } else {
        const msg = String(branchRes.reason?.message || '');
        if (msg.includes('Unknown method') || msg.includes('unsupported')) {
          setBranchUnsupported(true);
        }
      }
    } finally {
      setLoading(false);
    }
  }, [sessionId, store, lang]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreateBranch = async () => {
    const clean = branchName.trim();
    if (!clean) return;
    setBusy(true);
    setErr(null);
    setNotice(null);
    setBranchCompare(null);
    try {
      await store.wsBranch(sessionId, { name: clean, note: branchNote.trim() });
      setBranchName('');
      setBranchNote('');
      setNotice(t.branchCreatedOk(clean));
      await loadAll();
    } catch (e) {
      setErr(translateError(e?.message || String(e), lang));
    } finally {
      setBusy(false);
    }
  };

  const handleSwitchBranch = async (name) => {
    setBusy(true);
    setErr(null);
    setNotice(null);
    setBranchCompare(null);
    try {
      await store.wsSwitch(sessionId, name);
      setNotice(t.branchSwitchedOk(name));
      await loadAll();
    } catch (e) {
      setErr(translateError(e?.message || String(e), lang));
    } finally {
      setBusy(false);
    }
  };

  const handleCompareBranch = async (otherName) => {
    setBusy(true);
    setErr(null);
    try {
      const cmp = await store.wsCompare(sessionId, { branchA: activeBranch, branchB: otherName });
      setBranchCompare(cmp);
    } catch (e) {
      setErr(translateError(e?.message || String(e), lang));
    } finally {
      setBusy(false);
    }
  };

  const handleSaveSnapshot = async () => {
    setBusy(true);
    setErr(null);
    setNotice(null);
    try {
      const res = await store.wsSnapshot(sessionId, {
        label: snapLabel.trim(),
        note: snapNote.trim(),
      });
      const created = res?.snapshot;
      setSnapLabel('');
      setSnapNote('');
      setNotice(t.snapSavedOk(created?.label || created?.id || ''));
      await loadAll();
    } catch (e) {
      setErr(translateError(e?.message || String(e), lang));
    } finally {
      setBusy(false);
    }
  };

  const handleRestoreSnapshot = async (snap) => {
    setBusy(true);
    setErr(null);
    setNotice(null);
    try {
      await store.wsRestore(sessionId, snap.id);
      setConfirmRestore(null);
      setNotice(t.snapRestoredOk(snap.label || snap.id));
      await loadAll();
    } catch (e) {
      setErr(translateError(e?.message || String(e), lang));
    } finally {
      setBusy(false);
    }
  };

  const dirtyCells = useMemo(
    () =>
      Array.from(
        new Set(
          [
            ...(diff?.all_dirty_cells || []),
            ...(diff?.views || []).map((v) => v.cell),
            ...(diff?.changes || []).map((c) => c.cell),
          ].filter(Boolean),
        ),
      ),
    [diff],
  );

  const isPartialSelection =
    dirtyCells.length > 1 && selectedCells.length > 0 && selectedCells.length < dirtyCells.length;

  const toggleCell = (cellName) => {
    setSelectedCells((prev) =>
      prev.includes(cellName) ? prev.filter((c) => c !== cellName) : [...prev, cellName],
    );
  };

  const executeCommit = async () => {
    setBusy(true);
    setErr(null);
    try {
      const opts =
        isPartialSelection || (dirtyCells.length > 0 && keepRemaining && selectedCells.length < dirtyCells.length)
          ? { cells: selectedCells, keep: keepRemaining }
          : selectedCells.length > 0 && keepRemaining && dirtyCells.length > 1
            ? { cells: selectedCells, keep: false }
            : {};
      const res = await store.wsCommit(sessionId, opts);
      setConfirmAction(null);
      if (res?.result?.kept_scratch) {
        setNotice(t.selectiveSavedOk(res.result.committed || selectedCells.length));
        await loadAll();
      } else {
        setNotice(t.draftSavedOk);
        setTimeout(() => onClose?.(), 900);
      }
    } catch (e) {
      setErr(translateError(e?.message || String(e), lang));
    } finally {
      setBusy(false);
    }
  };

  const executeDiscard = async () => {
    setBusy(true);
    setErr(null);
    try {
      await store.wsRollback(sessionId);
      setNotice(t.draftDiscardedOk);
      setConfirmAction(null);
      setTimeout(() => onClose?.(), 900);
    } catch (e) {
      setErr(translateError(e?.message || String(e), lang));
    } finally {
      setBusy(false);
    }
  };

  const changes = diff?.changes || [];
  const viewDiffs = diff?.views || [];
  const hasAny = changes.length > 0 || viewDiffs.length > 0;

  return (
    <div className="vh-modal-backdrop" onClick={onClose}>
      <div className="vh-modal vh-modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="vh-modal-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <strong>{t.draftDiffTitle}</strong>
            {projectName && <span className="vh-mini-tag vh-mini-pdk">{projectName}</span>}
            {activeBranch && <span className="vh-mini-tag">{activeBranch}</span>}
          </div>
          <button type="button" className="vh-btn vh-btn-sm" onClick={onClose}>
            {t.btnClose}
          </button>
        </div>

        <div className="vh-modal-body">
          {err && <div className="vh-error">{err}</div>}
          {notice && <div className="vh-ok-banner">{notice}</div>}

          {/* Parallel Candidate Branches (P2.2) */}
          <div className="vh-snap-section">
            <div className="vh-lib-group-title">{t.branchSectionTitle}</div>
            {branchUnsupported ? (
              <div className="vh-hint">{t.branchUnsupported}</div>
            ) : (
              <>
                <div className="vh-snap-form">
                  <input
                    className="vh-input"
                    style={{ flex: '1 1 130px' }}
                    placeholder={t.branchNamePlaceholder}
                    value={branchName}
                    disabled={busy}
                    onChange={(e) => setBranchName(e.target.value)}
                  />
                  <input
                    className="vh-input"
                    style={{ flex: '1.2 1 150px' }}
                    placeholder={t.branchNotePlaceholder}
                    value={branchNote}
                    disabled={busy}
                    onChange={(e) => setBranchNote(e.target.value)}
                  />
                  <button
                    type="button"
                    className="vh-btn vh-btn-sm vh-btn-primary"
                    disabled={busy || !branchName.trim()}
                    onClick={handleCreateBranch}
                  >
                    {busy ? '...' : t.branchCreateBtn}
                  </button>
                </div>

                {branches.length > 0 && (
                  <div className="vh-snap-list">
                    {branches.map((br) => (
                      <div key={br.name} className="vh-diff-row">
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                            <strong>{br.name}</strong>
                            {br.parent && <span className="vh-hint">← {br.parent}</span>}
                            {br.active && <span className="vh-badge vh-badge-ok">{t.branchActiveBadge}</span>}
                          </div>
                          {br.note && <div className="vh-hint">{br.note}</div>}
                        </div>
                        {!br.active && (
                          <div style={{ display: 'flex', gap: 4, flex: 'none' }}>
                            <button
                              type="button"
                              className="vh-btn vh-btn-sm"
                              disabled={busy}
                              onClick={() => handleCompareBranch(br.name)}
                            >
                              {t.branchCompareBtn}
                            </button>
                            <button
                              type="button"
                              className="vh-btn vh-btn-sm vh-btn-primary"
                              disabled={busy}
                              onClick={() => handleSwitchBranch(br.name)}
                            >
                              {t.branchSwitchBtn}
                            </button>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                {branchCompare && (
                  <div className="vh-branch-compare">
                    <div className="vh-row">
                      <strong>{t.branchCompareTitle(branchCompare.branch_a, branchCompare.branch_b)}</strong>
                      <button
                        type="button"
                        className="vh-btn vh-btn-sm"
                        onClick={() => setBranchCompare(null)}
                      >
                        ✕
                      </button>
                    </div>
                    {branchCompare.identical ? (
                      <div className="vh-hint">{t.branchIdentical}</div>
                    ) : (
                      <>
                        {branchCompare.only_in_a?.length > 0 && (
                          <div>+{branchCompare.branch_a}: {branchCompare.only_in_a.join(', ')}</div>
                        )}
                        {branchCompare.only_in_b?.length > 0 && (
                          <div>+{branchCompare.branch_b}: {branchCompare.only_in_b.join(', ')}</div>
                        )}
                        {(branchCompare.changes || []).slice(0, 12).map((ch, idx) => (
                          <div key={idx} className="vh-row">
                            <span>{ch.cell}/{ch.inst}.{ch.param}</span>
                            <span className="vh-value">
                              {String(ch.a ?? '—')} ↔ {String(ch.b ?? '—')}
                            </span>
                          </div>
                        ))}
                      </>
                    )}
                  </div>
                )}
              </>
            )}
          </div>

          {/* Multi-Step Scratch Checkpoints for Topology Exploration */}
          <div className="vh-snap-section">
            <div className="vh-lib-group-title">{t.snapSectionTitle}</div>
            {snapUnsupported ? (
              <div className="vh-hint">{t.snapUnsupported}</div>
            ) : (
              <>
                <div className="vh-snap-form">
                  <input
                    className="vh-input"
                    style={{ flex: '1 1 130px' }}
                    placeholder={t.snapLabelPlaceholder}
                    value={snapLabel}
                    disabled={busy}
                    onChange={(e) => setSnapLabel(e.target.value)}
                  />
                  <input
                    className="vh-input"
                    style={{ flex: '1.4 1 160px' }}
                    placeholder={t.snapNotePlaceholder}
                    value={snapNote}
                    disabled={busy}
                    onChange={(e) => setSnapNote(e.target.value)}
                  />
                  <button
                    type="button"
                    className="vh-btn vh-btn-sm vh-btn-primary"
                    disabled={busy}
                    onClick={handleSaveSnapshot}
                  >
                    {busy ? '...' : t.snapSaveBtn}
                  </button>
                </div>

                {snapshots.length === 0 ? (
                  <div className="vh-hint">{t.snapEmpty}</div>
                ) : (
                  <div className="vh-snap-list">
                    {[...snapshots].reverse().map((snap) => {
                      const confirming = confirmRestore === snap.id;
                      const ts = snap.created_at
                        ? new Date(snap.created_at * 1000).toLocaleTimeString([], {
                            hour: '2-digit',
                            minute: '2-digit',
                          })
                        : '';
                      return (
                        <div key={snap.id} className="vh-snap-item-wrap">
                          <div className="vh-diff-row">
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
                              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                                <strong>{snap.label}</strong>
                                <span className="vh-mini-tag">{snap.id}</span>
                                {snap.active && <span className="vh-badge vh-badge-ok">{t.snapActiveBadge}</span>}
                                {ts && <span className="vh-hint">{ts}</span>}
                              </div>
                              {snap.note && <div className="vh-hint">{snap.note}</div>}
                            </div>
                            {!snap.active && (
                              <button
                                type="button"
                                className="vh-btn vh-btn-sm"
                                disabled={busy}
                                onClick={() => setConfirmRestore(confirming ? null : snap.id)}
                              >
                                {t.snapRestoreBtn}
                              </button>
                            )}
                          </div>
                          {confirming && (
                            <div className="vh-env-confirm">
                              <span>{t.snapRestoreConfirm(snap.label || snap.id)}</span>
                              <div className="vh-actions">
                                <button
                                  type="button"
                                  className="vh-btn vh-btn-sm vh-btn-amber"
                                  disabled={busy}
                                  onClick={() => handleRestoreSnapshot(snap)}
                                >
                                  {busy ? '...' : t.snapRestoreBtn}
                                </button>
                                <button
                                  type="button"
                                  className="vh-btn vh-btn-sm"
                                  disabled={busy}
                                  onClick={() => setConfirmRestore(null)}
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
              </>
            )}
          </div>

          {loading ? (
            <div className="vh-hint">...</div>
          ) : !hasAny ? (
            <div className="vh-hint" style={{ padding: '12px 0' }}>{t.draftNoChanges}</div>
          ) : (
            <div className="vh-diff-list">
              {dirtyCells.length > 1 && (
                <div className="vh-diff-section">
                  <div className="vh-row">
                    <span className="vh-lib-group-title">{t.diffViewsSection}</span>
                    <button
                      type="button"
                      className="vh-btn vh-btn-sm"
                      onClick={() =>
                        setSelectedCells(
                          selectedCells.length === dirtyCells.length ? [] : [...dirtyCells],
                        )
                      }
                    >
                      {t.selectiveSelectAll} ({selectedCells.length}/{dirtyCells.length})
                    </button>
                  </div>
                  {dirtyCells.map((cellName) => {
                    const cellViews = viewDiffs.filter((vd) => vd.cell === cellName);
                    const checked = selectedCells.includes(cellName);
                    return (
                      <div key={cellName} className="vh-check-row">
                        <label className="vh-check-label">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleCell(cellName)}
                          />
                          <strong>{cellName}</strong>
                          <span className="vh-hint">
                            ({cellViews.map((v) => v.view).join(', ') || 'modified'})
                          </span>
                        </label>
                      </div>
                    );
                  })}
                  {isPartialSelection && (
                    <label className="vh-check-label" style={{ fontSize: 11, padding: '2px 4px' }}>
                      <input
                        type="checkbox"
                        checked={keepRemaining}
                        onChange={(e) => setKeepRemaining(e.target.checked)}
                      />
                      <span>{t.selectiveKeepScratch}</span>
                    </label>
                  )}
                </div>
              )}

              {viewDiffs.length > 0 && (
                <div className="vh-diff-section">
                  {dirtyCells.length <= 1 && (
                    <div className="vh-lib-group-title">{t.diffViewsSection}</div>
                  )}
                  {viewDiffs.map((vd, idx) => {
                    const addedInst = (vd.instances?.added || []).map((i) => i.name || i);
                    const removedInst = (vd.instances?.removed || []).map((i) => i.name || i);
                    const addedNets = vd.connectivity?.added_nets || [];
                    return (
                      <div key={`${vd.cell}-${vd.view}-${idx}`} className="vh-diff-row">
                        <strong>
                          {vd.cell}/{vd.view}
                        </strong>
                        <span className="vh-hint">
                          {vd.new_view ? ' [NEW]' : ''}
                          {addedInst.length ? ` +${addedInst.length} inst` : ''}
                          {removedInst.length ? ` -${removedInst.length} inst` : ''}
                          {addedNets.length ? ` +${addedNets.length} net` : ''}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}

              {changes.length > 0 && (
                <div className="vh-diff-section">
                  <div className="vh-lib-group-title">{t.diffParamsSection}</div>
                  {changes.slice(0, 60).map((ch, idx) => (
                    <div key={idx} className="vh-diff-row">
                      <span>
                        <strong>{ch.cell}/{ch.inst || ch.instance}</strong> · {ch.param || ch.name}
                      </span>
                      <span className="vh-value">
                        {String(ch.before ?? '—')} → {String(ch.after ?? '—')}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {confirmAction === 'commit' && (
            <div className="vh-confirm-box">
              <strong>{t.draftCommitConfirmTitle}</strong>
              <div className="vh-hint">{t.draftCommitConfirmBody}</div>
              <div className="vh-actions">
                <button type="button" className="vh-btn vh-btn-primary vh-btn-sm" disabled={busy} onClick={executeCommit}>
                  {busy ? '...' : t.btnConfirmSave}
                </button>
                <button type="button" className="vh-btn vh-btn-sm" disabled={busy} onClick={() => setConfirmAction(null)}>
                  {t.btnCancel}
                </button>
              </div>
            </div>
          )}

          {confirmAction === 'discard' && (
            <div className="vh-confirm-box vh-confirm-danger">
              <strong>{t.draftDiscardConfirmTitle}</strong>
              <div className="vh-hint">{t.draftDiscardConfirmBody}</div>
              <div className="vh-actions">
                <button type="button" className="vh-btn vh-btn-amber vh-btn-sm" disabled={busy} onClick={executeDiscard}>
                  {busy ? '...' : t.btnConfirmDiscard}
                </button>
                <button type="button" className="vh-btn vh-btn-sm" disabled={busy} onClick={() => setConfirmAction(null)}>
                  {t.btnCancel}
                </button>
              </div>
            </div>
          )}
        </div>

        <div className="vh-modal-foot">
          <button
            type="button"
            className="vh-btn vh-btn-primary"
            disabled={busy || loading || (dirtyCells.length > 1 && selectedCells.length === 0)}
            onClick={() => setConfirmAction('commit')}
          >
            {isPartialSelection ? t.selectiveCommitBtn(selectedCells.length) : t.btnDraftCommit}
          </button>
          <button
            type="button"
            className="vh-btn vh-btn-amber"
            disabled={busy || loading}
            onClick={() => setConfirmAction('discard')}
          >
            {t.btnDraftDiscard}
          </button>
        </div>
      </div>
    </div>
  );
}

export function NewProjectOverlay({ sessionId, store, onClose, onCreated }) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const [name, setName] = useState('');
  const [lib, setLib] = useState('');
  const [tech, setTech] = useState('');
  const [pdkLibs, setPdkLibs] = useState([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  useEffect(() => {
    let alive = true;
    store
      .listLibs(sessionId)
      .then((res) => {
        if (!alive) return;
        const list = (res?.libs || []).filter((l) => l.category === 'pdk' || l.tech);
        const uniq = Array.from(new Set(list.map((l) => l.tech || l.name).filter(Boolean)));
        setPdkLibs(uniq);
        if (uniq.length === 1) setTech(uniq[0]);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [sessionId, store]);

  const handleSubmit = async (e) => {
    e?.preventDefault?.();
    const clean = name.trim();
    if (!clean) return;
    setBusy(true);
    setErr(null);
    try {
      const res = await store.wsNewProject(sessionId, {
        name: clean,
        lib: lib.trim(),
        tech: tech.trim(),
      });
      onCreated?.(res?.project || { project: clean });
      onClose?.();
    } catch (ex) {
      setErr(translateError(ex?.message || String(ex), lang));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="vh-modal-backdrop" onClick={onClose}>
      <div className="vh-modal" onClick={(e) => e.stopPropagation()}>
        <div className="vh-modal-head">
          <strong>{t.projModalTitle}</strong>
          <button type="button" className="vh-btn vh-btn-sm" onClick={onClose}>
            {t.btnClose}
          </button>
        </div>
        <form onSubmit={handleSubmit}>
          <div className="vh-modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div className="vh-hint">{t.projModalHint}</div>
            {err && <div className="vh-error">{err}</div>}
            <label className="vh-field">
              <span>{t.projNameLabel}</span>
              <input
                className="vh-input"
                placeholder={t.projNamePlaceholder}
                value={name}
                disabled={busy}
                autoFocus
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <label className="vh-field">
              <span>{t.projTechLabel}</span>
              {pdkLibs.length > 0 ? (
                <select
                  className="vh-select"
                  value={tech}
                  disabled={busy}
                  onChange={(e) => setTech(e.target.value)}
                >
                  <option value="">{t.projTechAuto}</option>
                  {pdkLibs.map((p) => (
                    <option key={p} value={p}>{p}</option>
                  ))}
                </select>
              ) : (
                <input
                  className="vh-input"
                  placeholder="e.g. tsmcN65"
                  value={tech}
                  disabled={busy}
                  onChange={(e) => setTech(e.target.value)}
                />
              )}
            </label>
            <label className="vh-field">
              <span>{t.projLibLabel}</span>
              <input
                className="vh-input"
                placeholder={t.projLibPlaceholder}
                value={lib}
                disabled={busy}
                onChange={(e) => setLib(e.target.value)}
              />
            </label>
          </div>
          <div className="vh-modal-foot">
            <button
              type="submit"
              className="vh-btn vh-btn-primary"
              disabled={busy || !name.trim()}
            >
              {busy ? '...' : t.projCreateConfirm}
            </button>
            <button type="button" className="vh-btn" disabled={busy} onClick={onClose}>
              {t.btnCancel}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export function DoctorOverlay({ sessionId, store, onClose }) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState(null);

  const runCheck = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const res = await store.runDoctor(sessionId);
      setReport(res);
    } catch (e) {
      setErr(translateError(e?.message || String(e), lang));
    } finally {
      setLoading(false);
    }
  }, [sessionId, store, lang]);

  useEffect(() => {
    void runCheck();
  }, [runCheck]);

  const rows = useMemo(() => {
    if (!report) return [];
    const c = report.checks || {};
    const py = report.python_extras || {};
    const displayOk = Boolean(c.display_xvnc?.ok || (c.display_xvfb?.ok && c.display_x11vnc?.ok));
    return [
      { label: t.doctorItemVirtuoso, ok: Boolean(c.virtuoso?.ok), optional: false },
      { label: t.doctorItemSpectre, ok: Boolean(c.spectre?.ok), optional: false },
      { label: t.doctorItemStrmout, ok: Boolean(c.strmout?.ok), optional: true },
      { label: t.doctorItemDisplay, ok: displayOk, optional: false },
      { label: t.doctorItemWm, ok: Boolean(c.window_manager?.ok), optional: true },
      { label: t.doctorItemPillow, ok: Boolean(py.pillow), optional: false },
      {
        label: t.doctorItemKlayout,
        ok: Boolean(py.klayout),
        optional: true,
        customWarn: !py.klayout ? t.doctorLocalFallback : null,
      },
      { label: t.doctorItemDrc, ok: Boolean(c.drc?.ok), optional: true },
      { label: t.doctorItemLvs, ok: Boolean(c.lvs?.ok), optional: true },
      { label: t.doctorItemPex, ok: Boolean(c.pex?.ok), optional: true },
    ];
  }, [report, t]);

  const allCoreOk = rows.filter((r) => !r.optional).every((r) => r.ok);

  return (
    <div className="vh-modal-backdrop" onClick={onClose}>
      <div className="vh-modal" onClick={(e) => e.stopPropagation()}>
        <div className="vh-modal-head">
          <strong>{t.doctorTitle}</strong>
          <div style={{ display: 'flex', gap: 6 }}>
            <button type="button" className="vh-btn vh-btn-sm" disabled={loading} onClick={runCheck}>
              {t.doctorRefresh}
            </button>
            <button type="button" className="vh-btn vh-btn-sm" onClick={onClose}>
              {t.btnClose}
            </button>
          </div>
        </div>

        <div className="vh-modal-body">
          {err && <div className="vh-error">{err}</div>}
          {loading ? (
            <div className="vh-hint">...</div>
          ) : report ? (
            <>
              <div className={allCoreOk ? 'vh-ok-banner' : 'vh-hint'}>
                {allCoreOk ? t.doctorAllGood : t.doctorHasWarn}
              </div>
              <div className="vh-doctor-list">
                {rows.map((r) => (
                  <div key={r.label} className="vh-doctor-row">
                    <span>{r.label}</span>
                    <span
                      className={`vh-badge ${
                        r.ok ? 'vh-badge-ok' : r.optional ? '' : 'vh-badge-warn'
                      }`}
                    >
                      {r.ok ? `✓ ${t.doctorOk}` : r.customWarn || (r.optional ? t.doctorOptional : `✗ ${t.doctorMissing}`)}
                    </span>
                  </div>
                ))}
              </div>
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
