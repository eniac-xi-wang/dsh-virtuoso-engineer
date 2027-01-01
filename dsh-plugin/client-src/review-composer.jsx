/**
 * Interactive Design Review UI Components:
 * - HighlightSvgOverlay: exact OA-to-pixel SVG visual grounding overlay on snap layout/schematic PNGs
 * - ReviewComposerBar: floating inline context composer for Ask Selection / Ask Region / Ask Waveform / Cross-Probe
 */

import React, { useEffect, useMemo, useRef, useState } from 'react';
import { getTranslator, translateError } from './i18n.js';

const COLOR_HEX = {
  amber: '#f59e0b',
  yellow: '#eab308',
  cyan: '#06b6d4',
  blue: '#3b82f6',
  green: '#10b981',
  magenta: '#ec4899',
  pink: '#f472b6',
  red: '#ef4444',
  orange: '#f97316',
  purple: '#a855f7',
};

function colorHex(name) {
  return COLOR_HEX[String(name || 'cyan').toLowerCase()] || '#06b6d4';
}

/**
 * Resolve matching highlight entries for a snapshot artifact.
 * Matches exact lib/cell/view first, or falls back to cell/view when Scratch/formal lib alias differs.
 */
export function matchHighlightsForMeta(highlightsMap, meta) {
  if (!highlightsMap || typeof highlightsMap !== 'object' || !meta) return [];
  const lib = String(meta.lib || '');
  const cell = String(meta.cell || meta.top || '');
  const view = String(meta.view || '');
  if (!cell || !view) return [];

  const exactKey = `${lib}/${cell}/${view}`;
  if (lib && highlightsMap[exactKey]?.items?.length) {
    return highlightsMap[exactKey].items;
  }
  const out = [];
  for (const entry of Object.values(highlightsMap)) {
    if (!entry || !Array.isArray(entry.items) || entry.items.length === 0) continue;
    if (entry.cell === cell && entry.view === view) {
      out.push(...entry.items);
    }
  }
  return out;
}

/**
 * Exact OA-micron to image-pixel SVG highlight overlay for snap layout & snap schematic PNGs.
 */
export function HighlightSvgOverlay({ items, metadata }) {
  if (!Array.isArray(items) || items.length === 0) return null;
  const roi = metadata?.roi;
  const plotPx = metadata?.plot_px;
  const width = Number(metadata?.width || 0);
  const height = Number(metadata?.height || 0);
  if (
    !Array.isArray(roi) ||
    roi.length !== 4 ||
    !Array.isArray(plotPx) ||
    plotPx.length !== 4 ||
    width <= 0 ||
    height <= 0
  ) {
    return null;
  }
  const [x0, y0, x1, y1] = roi.map(Number);
  const [px1, py1, px2, py2] = plotPx.map(Number);
  const dx = x1 - x0;
  const dy = y1 - y0;
  if (!(dx > 0 && dy > 0 && px2 > px1 && py2 > py1)) return null;

  const toPxX = (x) => px1 + ((x - x0) / dx) * (px2 - px1);
  const toPxY = (y) => py1 + ((y1 - y) / dy) * (py2 - py1);

  return (
    <svg
      className="vh-hl-svg"
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      {items.map((item, idx) => {
        const hex = colorHex(item.color);
        const boxes = Array.isArray(item.bboxes) ? item.bboxes : [];
        if (boxes.length === 0) return null;
        let ux1 = Infinity;
        let uy1 = Infinity;
        let ux2 = -Infinity;
        let uy2 = -Infinity;
        const rects = boxes
          .map((b) => {
            if (!Array.isArray(b) || b.length !== 4) return null;
            const bx1 = Math.max(x0, Math.min(b[0], b[2]));
            const by1 = Math.max(y0, Math.min(b[1], b[3]));
            const bx2 = Math.min(x1, Math.max(b[0], b[2]));
            const by2 = Math.min(y1, Math.max(b[1], b[3]));
            if (bx2 <= bx1 && by2 <= by1) return null;
            const rx1 = toPxX(bx1);
            const ry1 = toPxY(by2);
            const rx2 = toPxX(bx2);
            const ry2 = toPxY(by1);
            const rw = Math.max(6, rx2 - rx1);
            const rh = Math.max(6, ry2 - ry1);
            const cx = (rx1 + rx2) / 2;
            const cy = (ry1 + ry2) / 2;
            const x = cx - rw / 2;
            const y = cy - rh / 2;
            ux1 = Math.min(ux1, x);
            uy1 = Math.min(uy1, y);
            ux2 = Math.max(ux2, x + rw);
            uy2 = Math.max(uy2, y + rh);
            return { x, y, w: rw, h: rh };
          })
          .filter(Boolean);
        if (rects.length === 0) return null;
        const tag = String(item.label || item.target || (item.matched_names || [])[0] || '').slice(0, 28);
        const labelX = Math.max(px1 + 4, Math.min(px2 - 140, ux1));
        const labelY = Math.max(py1 + 18, uy1 - 6);
        const pillW = Math.max(44, tag.length * 7.2 + 14);
        return (
          <g key={`${item.kind}-${item.target}-${idx}`}>
            {rects.map((r, rIdx) => (
              <rect
                key={rIdx}
                x={r.x}
                y={r.y}
                width={r.w}
                height={r.h}
                rx={3}
                fill={hex}
                fillOpacity={0.16}
                stroke={hex}
                strokeWidth={2.5}
              />
            ))}
            {tag && (
              <g>
                <rect
                  x={labelX}
                  y={labelY - 15}
                  width={pillW}
                  height={19}
                  rx={4}
                  fill="#0f172a"
                  fillOpacity={0.88}
                  stroke={hex}
                  strokeWidth={1.2}
                />
                <text
                  x={labelX + 7}
                  y={labelY - 2}
                  fill="#f8fafc"
                  fontSize="11.5"
                  fontWeight="600"
                  fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                >
                  {tag}
                </text>
              </g>
            )}
          </g>
        );
      })}
    </svg>
  );
}

/**
 * Auto-floating bottom pill shown whenever the user clicks/selects an object in Virtuoso
 * (works in BOTH default Read-Only Browse mode and Human Edit mode).
 */
export function FloatingSelectionPill({ selection, onAsk, onCrossProbe, onDismiss }) {
  const { t } = useMemo(() => getTranslator(), []);
  if (!selection || !selection.selection_count || !Array.isArray(selection.items) || selection.items.length === 0) {
    return null;
  }
  const items = selection.items;
  const first = items[0];
  const primaryName = first.name || first.label || first.net || first.obj_type || 'object';
  const paramBrief = [];
  if (first.cell) paramBrief.push(first.cell);
  if (first.params?.w) paramBrief.push(`w=${first.params.w}`);
  if (first.params?.l) paramBrief.push(`l=${first.params.l}`);
  if (first.params?.r) paramBrief.push(`r=${first.params.r}`);
  if (first.params?.c) paramBrief.push(`c=${first.params.c}`);
  if (paramBrief.length === 0 && first.layer) paramBrief.push(first.layer);
  const metaText =
    items.length > 1
      ? `+${items.length - 1}`
      : paramBrief.length > 0
        ? paramBrief.slice(0, 3).join(', ')
        : '';

  let crossProbeTarget = null;
  if (selection.lib && selection.cell) {
    const firstInst = items.find((i) => i.name && (i.obj_type === 'inst' || i.obj_type === 'mosaic'));
    const firstNet = items.find((i) => i.net);
    if (firstInst) {
      crossProbeTarget = {
        lib: selection.lib,
        cell: selection.cell,
        inst: firstInst.sch_inst || firstInst.name,
        targetView: selection.view === 'schematic' ? 'layout' : 'schematic',
      };
    } else if (firstNet) {
      crossProbeTarget = {
        lib: selection.lib,
        cell: selection.cell,
        net: firstNet.net,
        targetView: selection.view === 'schematic' ? 'layout' : 'schematic',
      };
    }
  }

  return (
    <div
      className="vh-sel-pill"
      role="status"
      onMouseDown={(e) => e.stopPropagation()}
      onMouseUp={(e) => e.stopPropagation()}
    >
      <span className="vh-sel-pill-dot" aria-hidden="true" />
      <span className="vh-sel-pill-label">
        <strong>{t.selPillPrefix}:</strong> {primaryName}
      </span>
      {metaText && <span className="vh-sel-pill-meta">({metaText})</span>}
      <button
        type="button"
        className="vh-btn vh-btn-sm vh-btn-primary"
        onClick={() => onAsk?.(selection)}
      >
        {t.selPillAskBtn}
      </button>
      {crossProbeTarget && onCrossProbe && (
        <button
          type="button"
          className="vh-sel-pill-ghost"
          onClick={() => onCrossProbe(crossProbeTarget)}
        >
          ⇄ {crossProbeTarget.targetView === 'layout' ? t.reviewJumpLayout : t.reviewJumpSchematic}
        </button>
      )}
      {onDismiss && (
        <button
          type="button"
          className="vh-sel-pill-close"
          onClick={onDismiss}
          title={t.btnClose}
          aria-label={t.btnClose}
        >
          ×
        </button>
      )}
    </div>
  );
}

/**
 * Inline floating Context Composer docked cleanly at the bottom of Live Stage.
 */
export function ReviewComposerBar({
  sessionId,
  store,
  draft,
  isHuman = false,
  onClose,
  onSent,
  onCrossProbe,
  onJumpView,
}) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const inputRef = useRef(null);
  const [question, setQuestion] = useState('');
  const [sending, setSending] = useState(false);
  const [err, setErr] = useState(null);
  const [zoomThumb, setZoomThumb] = useState(false);
  const [handBack, setHandBack] = useState(false);
  const [needSaveHandback, setNeedSaveHandback] = useState(false);
  const [pendingText, setPendingText] = useState('');

  useEffect(() => {
    setErr(null);
    setQuestion(draft?.initialQuestion || '');
    setZoomThumb(false);
    setHandBack(false);
    setNeedSaveHandback(false);
    setPendingText('');
    setTimeout(() => inputRef.current?.focus?.(), 40);
  }, [draft?.id]);

  if (!draft) return null;

  const mode = draft.mode || 'selection';
  const modeLabel =
    mode === 'selection'
      ? t.reviewModeSelection
      : mode === 'region'
        ? t.reviewModeRegion
        : mode === 'vnc-region'
          ? t.reviewModeVncRegion
          : mode === 'waveform'
            ? t.reviewModeWaveform
            : t.reviewModeCrossprobe;

  const quickPrompts =
    mode === 'waveform'
      ? t.reviewQuickWaveform
      : mode === 'region' || mode === 'vnc-region'
        ? t.reviewQuickRegion
        : mode === 'crossprobe'
          ? t.reviewQuickCrossprobe
          : t.reviewQuickSelection;

  const ctx = draft.context || {};
  const chips = [];

  if (mode === 'selection') {
    if (ctx.cell) chips.push({ text: `${ctx.cell}/${ctx.view || ''}`, accent: true });
    const items = Array.isArray(ctx.items) ? ctx.items : [];
    for (const it of items.slice(0, 6)) {
      const nm = it.name || it.label || it.net || it.obj_type || 'obj';
      const detail = it.cell ? ` (${it.cell})` : it.layer ? ` [${it.layer}]` : '';
      chips.push({ text: `${nm}${detail}` });
    }
    if (items.length > 6) chips.push({ text: `+${items.length - 6}` });
  } else if (mode === 'region') {
    if (ctx.cell) chips.push({ text: `${ctx.cell}/${ctx.view || ''}`, accent: true });
    if (Array.isArray(ctx.bbox) && ctx.bbox.length === 4) {
      chips.push({
        text: `[${ctx.bbox.map((v) => Number(v).toFixed(2)).join(', ')}] µm`,
      });
    }
    const insts = Array.isArray(ctx.region?.instances) ? ctx.region.instances : [];
    const nets = Array.isArray(ctx.region?.nets) ? ctx.region.nets : [];
    if (insts.length > 0) {
      chips.push({
        text: `${lang === 'zh' ? '器件' : 'Insts'}: ${insts.slice(0, 5).map((i) => i.name).join(', ')}${insts.length > 5 ? ` +${insts.length - 5}` : ''}`,
        accent: true,
      });
    }
    if (nets.length > 0) {
      chips.push({
        text: `${lang === 'zh' ? '网络' : 'Nets'}: ${nets.slice(0, 5).join(', ')}${nets.length > 5 ? ` +${nets.length - 5}` : ''}`,
      });
    }
    if (Array.isArray(ctx.region?.layers) && ctx.region.layers.length > 0) {
      chips.push({
        text: `${lang === 'zh' ? '图层' : 'Layers'}: ${ctx.region.layers.slice(0, 5).join(', ')}`,
      });
    }
  } else if (mode === 'vnc-region') {
    if (ctx.cell) chips.push({ text: `${ctx.cell}/${ctx.view || ''}`, accent: true });
    if (ctx.crop_px) chips.push({ text: `${ctx.crop_px.w}×${ctx.crop_px.h} px` });
    const selItems = Array.isArray(ctx.selection?.items) ? ctx.selection.items : [];
    if (selItems.length > 0) {
      chips.push({
        text: `${lang === 'zh' ? '当前选中' : 'Selected'}: ${selItems.slice(0, 4).map((i) => i.name || i.net || i.obj_type).join(', ')}`,
      });
    }
  } else if (mode === 'waveform') {
    if (ctx.analysis) chips.push({ text: String(ctx.analysis), accent: true });
    if (ctx.range_label) chips.push({ text: ctx.range_label, accent: true });
    if (ctx.delta_summary) chips.push({ text: ctx.delta_summary });
  } else if (mode === 'crossprobe') {
    const q = ctx.query || {};
    if (ctx.cell) chips.push({ text: ctx.cell, accent: true });
    if (q.schematic_inst?.name) {
      chips.push({ text: `SCH: ${q.schematic_inst.name}`, accent: true });
    }
    if (Array.isArray(q.layout_insts) && q.layout_insts.length > 0) {
      chips.push({
        text: `LAY (${q.layout_insts.length}): ${q.layout_insts.map((i) => i.name).join(', ')}`,
        accent: true,
      });
    }
    if (q.net) chips.push({ text: `NET: ${q.net}`, accent: true });
    if (Array.isArray(q.connected_nets) && q.connected_nets.length > 0) {
      chips.push({ text: `Nets: ${q.connected_nets.slice(0, 5).join(', ')}` });
    }
  }

  // Determine whether a one-click Cross-Probe action makes sense from current draft
  let crossProbeTarget = null;
  if (mode === 'selection' && ctx.lib && ctx.cell && Array.isArray(ctx.items) && ctx.items.length > 0) {
    const firstInst = ctx.items.find((i) => i.name && (i.obj_type === 'inst' || i.obj_type === 'mosaic'));
    const firstNet = ctx.items.find((i) => i.net);
    if (firstInst) {
      crossProbeTarget = {
        lib: ctx.lib,
        cell: ctx.cell,
        inst: firstInst.sch_inst || firstInst.name,
        targetView: ctx.view === 'schematic' ? 'layout' : 'schematic',
      };
    } else if (firstNet) {
      crossProbeTarget = {
        lib: ctx.lib,
        cell: ctx.cell,
        net: firstNet.net,
        targetView: ctx.view === 'schematic' ? 'layout' : 'schematic',
      };
    }
  } else if (mode === 'region' && ctx.lib && ctx.cell && ctx.region?.instances?.length === 1) {
    const only = ctx.region.instances[0];
    crossProbeTarget = {
      lib: ctx.lib,
      cell: ctx.cell,
      inst: only.sch_inst || only.name,
      targetView: ctx.view === 'schematic' ? 'layout' : 'schematic',
    };
  }

  const handleSubmit = async (explicitText, { saveUnsaved = false } = {}) => {
    const qText = String(explicitText !== undefined ? explicitText : question).trim();
    if (!qText || sending) return;
    setSending(true);
    setErr(null);
    setNeedSaveHandback(false);
    try {
      const res = await store.askReview(sessionId, {
        mode,
        question: qText,
        cropDataUrl: draft.cropDataUrl || null,
        context: ctx,
        lang,
        handBack: Boolean(isHuman && handBack),
        saveUnsaved: Boolean(saveUnsaved),
      });
      if (res?.delivered) {
        onSent?.(t.reviewSentToast);
        onClose?.();
      } else if (res?.suggestedPrompt) {
        try {
          await navigator.clipboard?.writeText?.(res.suggestedPrompt);
        } catch {
          // ignore
        }
        onSent?.(t.connectCopied);
        onClose?.();
      }
    } catch (e) {
      const raw = e?.message || String(e);
      if (raw.includes('Unsaved GUI edits')) {
        setNeedSaveHandback(true);
        setPendingText(qText);
      }
      setErr(translateError(raw, lang));
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="vh-review-dock" role="region" aria-label={modeLabel}>
      <div className="vh-review-head">
        <div className="vh-review-head-left">
          <span className="vh-badge vh-badge-artifact">{modeLabel}</span>
          {draft.loading && <span className="vh-hint">{t.reviewQueryingRegion}</span>}
          {!draft.loading && crossProbeTarget && onCrossProbe && (
            <button
              type="button"
              className="vh-btn vh-btn-sm vh-btn-review-accent"
              onClick={() => onCrossProbe(crossProbeTarget)}
            >
              ⇄ {crossProbeTarget.targetView === 'layout' ? t.reviewJumpLayout : t.reviewJumpSchematic}
            </button>
          )}
          {mode === 'crossprobe' && ctx.lib && ctx.cell && onJumpView && (
            <>
              {ctx.has_schematic && (
                <button
                  type="button"
                  className="vh-btn vh-btn-sm"
                  onClick={() => onJumpView({ lib: ctx.lib, cell: ctx.cell, view: 'schematic' })}
                >
                  {t.reviewJumpSchematic}
                </button>
              )}
              {ctx.has_layout && (
                <button
                  type="button"
                  className="vh-btn vh-btn-sm"
                  onClick={() => onJumpView({ lib: ctx.lib, cell: ctx.cell, view: 'layout' })}
                >
                  {t.reviewJumpLayout}
                </button>
              )}
            </>
          )}
        </div>
        <button type="button" className="vh-btn vh-btn-sm" onClick={onClose} title={t.btnClose}>
          ×
        </button>
      </div>

      <div className="vh-review-context">
        {draft.cropDataUrl && (
          <img
            src={draft.cropDataUrl}
            alt={modeLabel}
            className="vh-review-thumb"
            style={zoomThumb ? { maxWidth: 280, maxHeight: 160 } : undefined}
            onClick={() => setZoomThumb((v) => !v)}
            title={lang === 'zh' ? '点击放大/缩小局部切图预览' : 'Click to toggle preview size'}
          />
        )}
        <div className="vh-review-chips">
          {chips.map((c, idx) => (
            <span
              key={idx}
              className={`vh-review-chip ${c.accent ? 'vh-review-chip-accent' : ''}`}
            >
              {c.text}
            </span>
          ))}
        </div>
      </div>

      <div className="vh-review-quick">
        {quickPrompts.map((qp) => (
          <button
            key={qp}
            type="button"
            className="vh-review-quick-btn"
            disabled={sending || Boolean(draft.loading)}
            onClick={() => void handleSubmit(qp)}
          >
            {qp}
          </button>
        ))}
      </div>

      {err && (
        <div className="vh-error">
          <div>{needSaveHandback ? t.reviewUnsavedHandBackHint : err}</div>
          {needSaveHandback && (
            <div className="vh-actions" style={{ marginTop: 6 }}>
              <button
                type="button"
                className="vh-btn vh-btn-sm vh-btn-primary"
                disabled={sending}
                onClick={() => void handleSubmit(pendingText || question, { saveUnsaved: true })}
              >
                {sending ? t.reviewSending : t.reviewSaveHandBackSend}
              </button>
            </div>
          )}
        </div>
      )}

      <div className="vh-review-input-row">
        <input
          ref={inputRef}
          type="text"
          className="vh-review-input"
          value={question}
          disabled={sending || Boolean(draft.loading)}
          placeholder={t.reviewPlaceholder}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              void handleSubmit();
            } else if (e.key === 'Escape') {
              onClose?.();
            }
          }}
        />
        <button
          type="button"
          className="vh-btn vh-btn-sm vh-btn-primary"
          disabled={sending || Boolean(draft.loading) || !question.trim()}
          onClick={() => void handleSubmit()}
        >
          {sending ? t.reviewSending : t.reviewSend}
        </button>
      </div>

      {isHuman && (
        <label className="vh-review-handback">
          <input
            type="checkbox"
            checked={handBack}
            onChange={(e) => {
              setHandBack(e.target.checked);
              setNeedSaveHandback(false);
            }}
          />
          <span>{t.reviewHandBackLabel}</span>
        </label>
      )}
    </div>
  );
}
