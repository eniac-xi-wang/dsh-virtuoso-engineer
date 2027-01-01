/**
 * Publication-styled zero-dependency interactive SVG Oscilloscope & Bode Plot viewer (Phase 2.3):
 * - Clean Light (paper/datasheet) default + neutral Charcoal Dark toggle (no neon pills, no area fill)
 * - Boxed rectangular axes with major/minor ticks, rotated Y-axis labels, tightly coupled Bode panels
 * - Hover crosshair with snapped multi-trace value readout
 * - Click-to-place dual cursors (A / B) with live Δf / ratio / ΔdB / Δφ / 1/Δt measurements
 * - Horizontal drag-to-zoom + double-click reset + solid/dashed compare overlays
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  formatAnalysisLabel,
  getTranslator,
  inferLinearYAxis,
  translateError,
} from './i18n.js';

const WAVE_THEMES = {
  light: {
    bg: '#ffffff',
    surface: '#ffffff',
    spine: '#1f2937',
    gridMajor: '#d1d5db',
    gridMinor: '#eef2f6',
    refLine: '#6b7280',
    textPri: '#111827',
    textSec: '#374151',
    textMuted: '#6b7280',
    crosshair: '#374151',
    cursorA: '#1d4ed8',
    cursorB: '#c2410c',
    zoomFill: '#1d4ed8',
    halo: '#ffffff',
    colors: ['#1d4ed8', '#c2410c', '#0f766e', '#6d28d9', '#b91c1c', '#0369a1', '#4d7c0f', '#a16207'],
  },
  dark: {
    bg: '#141517',
    surface: '#181a1d',
    spine: '#525866',
    gridMajor: '#282c34',
    gridMinor: '#1f2228',
    refLine: '#6b7280',
    textPri: '#eceef2',
    textSec: '#b4bac6',
    textMuted: '#828997',
    crosshair: '#9ca3af',
    cursorA: '#60a5fa',
    cursorB: '#fb923c',
    zoomFill: '#60a5fa',
    halo: '#181a1d',
    colors: ['#60a5fa', '#fb923c', '#2dd4bf', '#c084fc', '#f87171', '#38bdf8', '#a3e635', '#facc15'],
  },
};

function fmtEng(value, unit = '', prec = 3, compact = false) {
  if (!Number.isFinite(value)) return '—';
  if (value === 0) return unit ? `0 ${unit}` : '0';
  const abs = Math.abs(value);
  const prefixes = [
    [1e12, 'T'],
    [1e9, 'G'],
    [1e6, 'M'],
    [1e3, 'k'],
    [1, ''],
    [1e-3, 'm'],
    [1e-6, 'µ'],
    [1e-9, 'n'],
    [1e-12, 'p'],
    [1e-15, 'f'],
  ];
  const sep = compact && !unit ? '' : ' ';
  for (const [factor, prefix] of prefixes) {
    if (abs >= factor * (1 - 1e-9)) {
      const scaled = value / factor;
      const suffix = `${prefix}${unit}`;
      return suffix ? `${Number(scaled.toPrecision(prec))}${sep}${suffix}` : `${Number(scaled.toPrecision(prec))}`;
    }
  }
  return `${value.toExponential(2)} ${unit}`.trim();
}

function niceTicks(lo, hi, count) {
  const span = hi - lo;
  if (!Number.isFinite(span) || span <= 0) return [lo];
  const rawStep = span / Math.max(1, count);
  const base = 10 ** Math.floor(Math.log10(rawStep));
  const mult = [1, 2, 2.5, 5, 10].find((m) => m * base >= rawStep) || 10;
  const step = mult * base;
  const start = Math.ceil(lo / step - 1e-9);
  const end = Math.floor(hi / step + 1e-9);
  const out = [];
  for (let i = start; i <= end; i += 1) {
    const v = i * step;
    out.push(Math.abs(v) < step * 1e-9 ? 0 : v);
  }
  return out;
}

function logTicks(lo, hi) {
  if (lo <= 0 || hi <= lo) return { majors: [], minors: [] };
  const d0 = Math.floor(Math.log10(lo));
  const d1 = Math.ceil(Math.log10(hi));
  const majors = [];
  const minors = [];
  for (let exp = d0; exp <= d1; exp += 1) {
    const base = 10 ** exp;
    if (base >= lo * (1 - 1e-9) && base <= hi * (1 + 1e-9)) majors.push(base);
    for (let m = 2; m <= 9; m += 1) {
      const v = m * base;
      if (v > lo && v < hi) minors.push(v);
    }
  }
  if (majors.length < 2) {
    majors.length = 0;
    for (let exp = d0; exp <= d1; exp += 1) {
      const base = 10 ** exp;
      for (const m of [1, 2, 5]) {
        const v = m * base;
        if (v >= lo * (1 - 1e-9) && v <= hi * (1 + 1e-9)) majors.push(v);
      }
    }
  }
  return { majors, minors };
}

function phaseTicks(lo, hi) {
  const span = hi - lo;
  const step = [15, 30, 45, 90, 180].find((s) => span / s <= 6) || 180;
  const out = [];
  for (let i = Math.ceil(lo / step - 1e-9); i <= Math.floor(hi / step + 1e-9); i += 1) {
    out.push(i * step);
  }
  return out;
}

function sampleAt(xs, ys, targetX, logX) {
  if (!xs || !ys || xs.length === 0) return null;
  if (targetX <= xs[0]) return ys[0];
  const last = xs.length - 1;
  if (targetX >= xs[last]) return ys[last];
  let lo = 0;
  let hi = last;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (xs[mid] <= targetX) lo = mid;
    else hi = mid;
  }
  const x0 = xs[lo];
  const x1 = xs[hi];
  const y0 = ys[lo];
  const y1 = ys[hi];
  const f =
    logX && x0 > 0 && x1 > 0 && targetX > 0
      ? (Math.log10(targetX) - Math.log10(x0)) / Math.max(Math.log10(x1) - Math.log10(x0), 1e-15)
      : (targetX - x0) / Math.max(x1 - x0, 1e-30);
  return y0 + f * (y1 - y0);
}

function yBoundsFor(arrays, kind, logY = false) {
  let lo = Infinity;
  let hi = -Infinity;
  for (const arr of arrays) {
    for (const v of arr) {
      if (!Number.isFinite(v)) continue;
      if (logY && v <= 0) continue;
      if (v < lo) lo = v;
      if (v > hi) hi = v;
    }
  }
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return logY ? [1e-12, 1] : [0, 1];
  if (logY && kind === 'linear') {
    const d0 = Math.floor(Math.log10(Math.max(lo, 1e-18)));
    const d1 = Math.ceil(Math.log10(Math.max(hi, lo * 10)));
    return [10 ** d0, 10 ** Math.max(d1, d0 + 1)];
  }
  if (kind === 'db') {
    lo = Math.max(lo, hi - 140);
    const span = Math.max(hi - lo, 6);
    const ymin = Math.floor((lo - 0.08 * span) / 5) * 5;
    const ymax = Math.ceil((hi + 0.12 * span) / 5) * 5;
    return ymax - ymin < 10 ? [ymin - 5, ymax + 5] : [ymin, ymax];
  }
  if (kind === 'phase') {
    const span = Math.max(hi - lo, 30);
    const ymin = Math.floor((lo - 0.1 * span) / 15) * 15;
    const ymax = Math.ceil((hi + 0.1 * span) / 15) * 15;
    return ymax - ymin < 45 ? [ymin - 15, ymax + 15] : [ymin, ymax];
  }
  const span = hi - lo;
  const pad = span > 1e-15 ? span * 0.12 : Math.abs(hi) * 0.1 || 1;
  return [lo - pad, hi + pad];
}

function InteractiveSvgPanel({
  ylabel,
  xAxisTitle,
  kind,
  traces,
  xDomain,
  logX,
  logY,
  isFreq,
  showBottomAxis,
  pal,
  hoverX,
  cursorA,
  cursorB,
  dragRange,
  onHover,
  onLeave,
  onDragStart,
  onDragMove,
  onDragEnd,
  onResetZoom,
}) {
  const svgRef = useRef(null);
  const W = 940;
  const H = showBottomAxis ? 256 : 216;
  const padL = 82;
  const padR = 24;
  const padT = 10;
  const padB = showBottomAxis ? 46 : 8;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const [xLo, xHi] = xDomain;
  const useLogY = Boolean(logY && kind === 'linear');

  const toPx = useCallback(
    (xv) => {
      if (logX) {
        const l0 = Math.log10(xLo);
        const l1 = Math.log10(xHi);
        return padL + ((Math.log10(Math.max(xv, xLo)) - l0) / Math.max(l1 - l0, 1e-12)) * plotW;
      }
      return padL + ((xv - xLo) / Math.max(xHi - xLo, 1e-30)) * plotW;
    },
    [logX, xLo, xHi, plotW],
  );

  const fromClientX = useCallback(
    (clientX) => {
      const svg = svgRef.current;
      if (!svg) return null;
      const rect = svg.getBoundingClientRect();
      if (!rect.width) return null;
      const svgX = ((clientX - rect.left) / rect.width) * W;
      const clamped = Math.max(padL, Math.min(W - padR, svgX));
      const frac = (clamped - padL) / plotW;
      if (logX) {
        const l0 = Math.log10(xLo);
        const l1 = Math.log10(xHi);
        return 10 ** (l0 + frac * (l1 - l0));
      }
      return xLo + frac * (xHi - xLo);
    },
    [logX, xLo, xHi, plotW],
  );

  const filteredTraces = useMemo(() => {
    return traces.map((tr) => {
      const xs = kind === 'db' ? tr.x_db : kind === 'phase' ? tr.x_phase : tr.x_lin;
      const ys = kind === 'db' ? tr.mag_db : kind === 'phase' ? tr.phase_deg : tr.linear;
      const subX = [];
      const subY = [];
      if (xs && ys) {
        for (let i = 0; i < xs.length; i += 1) {
          const yv = ys[i];
          if (xs[i] >= xLo && xs[i] <= xHi && (!useLogY || yv > 0)) {
            subX.push(xs[i]);
            subY.push(yv);
          }
        }
      }
      return { ...tr, xs: subX, ys: subY, fullX: xs || [], fullY: ys || [] };
    });
  }, [traces, kind, xLo, xHi, useLogY]);

  const [yLo, yHi] = useMemo(() => {
    const arrays = filteredTraces.map((t) => (t.ys.length ? t.ys : t.fullY));
    return yBoundsFor(arrays, kind, useLogY);
  }, [filteredTraces, kind, useLogY]);

  const toPy = useCallback(
    (yv) => {
      if (useLogY) {
        const l0 = Math.log10(Math.max(yLo, 1e-18));
        const l1 = Math.log10(Math.max(yHi, yLo * 10));
        const lv = Math.log10(Math.max(yv, yLo));
        const clamped = Math.max(l0, Math.min(l1, lv));
        return padT + plotH - ((clamped - l0) / Math.max(l1 - l0, 1e-12)) * plotH;
      }
      const clamped = Math.max(yLo, Math.min(yHi, yv));
      return padT + plotH - ((clamped - yLo) / Math.max(yHi - yLo, 1e-30)) * plotH;
    },
    [yLo, yHi, plotH, useLogY],
  );

  const { majors: xMajors, minors: xMinors } = useMemo(() => {
    if (logX) return logTicks(xLo, xHi);
    return { majors: niceTicks(xLo, xHi, 8), minors: [] };
  }, [logX, xLo, xHi]);

  const yTicks = useMemo(() => {
    if (useLogY) return logTicks(yLo, yHi).majors;
    if (kind === 'phase') return phaseTicks(yLo, yHi);
    return niceTicks(yLo, yHi, 5);
  }, [kind, yLo, yHi, useLogY]);

  const handleMouseMove = (e) => {
    const xv = fromClientX(e.clientX);
    if (xv === null) return;
    onHover(xv);
    if (dragRange) onDragMove(xv);
  };

  const handleMouseDown = (e) => {
    if (e.button !== 0) return;
    const xv = fromClientX(e.clientX);
    if (xv !== null) onDragStart(xv);
  };

  const handleMouseUp = (e) => {
    const xv = fromClientX(e.clientX);
    onDragEnd(xv);
  };

  return (
    <svg
      ref={svgRef}
      viewBox={`0 0 ${W} ${H}`}
      className="vh-wave-svg"
      style={{ background: pal.bg }}
      onMouseMove={handleMouseMove}
      onMouseLeave={onLeave}
      onMouseDown={handleMouseDown}
      onMouseUp={handleMouseUp}
      onDoubleClick={onResetZoom}
    >
      <rect x={padL} y={padT} width={plotW} height={plotH} fill={pal.surface} />

      {/* Rotated Y-axis label */}
      <text
        x={20}
        y={padT + plotH / 2}
        fill={pal.textPri}
        fontSize="11.5"
        fontWeight="600"
        textAnchor="middle"
        transform={`rotate(-90 20 ${padT + plotH / 2})`}
      >
        {ylabel}
      </text>

      {/* Minor log grid + minor bottom ticks */}
      {xMinors.map((xv, i) => {
        const gx = toPx(xv);
        return (
          <g key={`m-${i}`}>
            <line x1={gx} y1={padT} x2={gx} y2={padT + plotH} stroke={pal.gridMinor} strokeWidth="1" />
            <line x1={gx} y1={padT + plotH - 3} x2={gx} y2={padT + plotH} stroke={pal.spine} strokeWidth="1" />
          </g>
        );
      })}

      {/* Major X grid + major ticks + compact labels */}
      {xMajors.map((xv, i) => {
        const gx = toPx(xv);
        return (
          <g key={`x-${i}`}>
            <line x1={gx} y1={padT} x2={gx} y2={padT + plotH} stroke={pal.gridMajor} strokeWidth="1" />
            <line x1={gx} y1={padT + plotH - 5} x2={gx} y2={padT + plotH} stroke={pal.spine} strokeWidth="1" />
            <line x1={gx} y1={padT} x2={gx} y2={padT + 3} stroke={pal.spine} strokeWidth="1" />
            {showBottomAxis && (
              <text x={gx} y={padT + plotH + 16} fill={pal.textSec} fontSize="10.5" textAnchor="middle">
                {fmtEng(xv, '', 3, true)}
              </text>
            )}
          </g>
        );
      })}

      {/* Bottom X-axis title */}
      {showBottomAxis && (
        <text
          x={padL + plotW / 2}
          y={H - 8}
          fill={pal.textPri}
          fontSize="11.5"
          fontWeight="600"
          textAnchor="middle"
        >
          {xAxisTitle || (isFreq ? `Frequency (Hz${logX ? ', log' : ''})` : 'Time (s)')}
        </text>
      )}

      {/* Y grid + ticks + labels */}
      {yTicks.map((yv, i) => {
        const gy = toPy(yv);
        const isRef =
          (kind === 'db' && Math.abs(yv) < 1e-6) ||
          (kind === 'phase' && Math.abs(yv + 180) < 1e-6) ||
          (kind === 'linear' && Math.abs(yv) < 1e-9);
        const yLbl = kind === 'db' ? `${yv}` : kind === 'phase' ? `${yv}°` : fmtEng(yv, '', 3, true);
        return (
          <g key={`y-${i}`}>
            <line
              x1={padL}
              y1={gy}
              x2={padL + plotW}
              y2={gy}
              stroke={isRef ? pal.refLine : pal.gridMajor}
              strokeDasharray={isRef ? '5 4' : undefined}
              strokeWidth="1"
            />
            <line x1={padL} y1={gy} x2={padL + 5} y2={gy} stroke={pal.spine} strokeWidth="1" />
            <line x1={padL + plotW - 3} y1={gy} x2={padL + plotW} y2={gy} stroke={pal.spine} strokeWidth="1" />
            <text x={padL - 8} y={gy + 3.5} fill={pal.textSec} fontSize="10.5" textAnchor="end">
              {yLbl}
            </text>
          </g>
        );
      })}

      {/* Curves (clean solid / dashed engineering strokes, NO area fill) */}
      {filteredTraces.map((tr) => {
        if (tr.xs.length < 2) return null;
        const pts = tr.xs.map((xv, i) => `${toPx(xv).toFixed(1)},${toPy(tr.ys[i]).toFixed(1)}`).join(' ');
        return (
          <polyline
            key={tr.name}
            fill="none"
            stroke={tr.themedColor}
            strokeWidth="1.9"
            strokeDasharray={tr.dashed ? '6 3.5' : undefined}
            strokeLinejoin="round"
            points={pts}
          />
        );
      })}

      {/* Drag zoom band */}
      {dragRange && Math.abs(toPx(dragRange[1]) - toPx(dragRange[0])) > 4 && (
        <rect
          x={Math.min(toPx(dragRange[0]), toPx(dragRange[1]))}
          y={padT}
          width={Math.abs(toPx(dragRange[1]) - toPx(dragRange[0]))}
          height={plotH}
          fill={pal.zoomFill}
          fillOpacity="0.12"
          stroke={pal.zoomFill}
          strokeOpacity="0.55"
          strokeWidth="1"
        />
      )}

      {/* Dual cursors A / B */}
      {cursorA !== null && cursorA >= xLo && cursorA <= xHi && (
        <g>
          <line x1={toPx(cursorA)} y1={padT} x2={toPx(cursorA)} y2={padT + plotH} stroke={pal.cursorA} strokeDasharray="4 3" strokeWidth="1.1" />
          <text x={toPx(cursorA) + 4} y={padT + 13} fill={pal.cursorA} fontSize="10" fontWeight="700">A</text>
        </g>
      )}
      {cursorB !== null && cursorB >= xLo && cursorB <= xHi && (
        <g>
          <line x1={toPx(cursorB)} y1={padT} x2={toPx(cursorB)} y2={padT + plotH} stroke={pal.cursorB} strokeDasharray="4 3" strokeWidth="1.1" />
          <text x={toPx(cursorB) + 4} y={padT + 13} fill={pal.cursorB} fontSize="10" fontWeight="700">B</text>
        </g>
      )}

      {/* Hover hairline & snapped dots */}
      {hoverX !== null && hoverX >= xLo && hoverX <= xHi && (
        <g pointerEvents="none">
          <line x1={toPx(hoverX)} y1={padT} x2={toPx(hoverX)} y2={padT + plotH} stroke={pal.crosshair} strokeOpacity="0.6" strokeWidth="1" />
          {filteredTraces.map((tr) => {
            const yv = sampleAt(tr.fullX, tr.fullY, hoverX, logX);
            if (yv === null) return null;
            return (
              <circle
                key={`h-${tr.name}`}
                cx={toPx(hoverX)}
                cy={toPy(yv)}
                r="3.5"
                fill={tr.themedColor}
                stroke={pal.halo}
                strokeWidth="1.5"
              />
            );
          })}
        </g>
      )}

      {/* Crisp boxed axis border */}
      <rect x={padL} y={padT} width={plotW} height={plotH} fill="none" stroke={pal.spine} strokeWidth="1.2" />
    </svg>
  );
}

function triggerDownload(blob, filename) {
  if (typeof document === 'undefined' || typeof URL === 'undefined') return;
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function InteractiveWaveViewport({ sessionId, store, waveSpec, onShowPng, onAskWaveform }) {
  const { lang, t } = useMemo(() => getTranslator(), []);
  const panelsWrapRef = useRef(null);
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [loading, setLoading] = useState(true);
  const [theme, setTheme] = useState('light');
  const [mode, setMode] = useState(null);
  const [logX, setLogX] = useState(null);
  const [logY, setLogY] = useState(false);
  const [hidden, setHidden] = useState({});
  const [zoomDomain, setZoomDomain] = useState(null);
  const [hoverX, setHoverX] = useState(null);
  const [cursorA, setCursorA] = useState(null);
  const [cursorB, setCursorB] = useState(null);
  const [dragRange, setDragRange] = useState(null);

  const specKey = JSON.stringify(waveSpec || {});

  useEffect(() => {
    if (!waveSpec?.runId || !waveSpec?.signals) return undefined;
    let alive = true;
    setLoading(true);
    setErr(null);
    store
      .getWaveData(sessionId, waveSpec)
      .then((res) => {
        if (!alive) return;
        setData(res);
        setMode(res.mode || 'linear');
        setLogX(res.x_scale === 'log');
        setLogY(false);
        setZoomDomain(null);
        setCursorA(null);
        setCursorB(null);
        setHidden({});
      })
      .catch((e) => {
        if (alive) setErr(e?.message || String(e));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [sessionId, store, specKey]);

  const pal = WAVE_THEMES[theme] || WAVE_THEMES.light;
  const isFreq = data?.axis === 'freq' || data?.axis === 'frequency';
  const activeMode = mode || data?.mode || 'linear';
  const activeLogX = Boolean(logX && (zoomDomain ? zoomDomain[0] > 0 : (data?.window?.[0] || 0) > 0));
  const xDomain = zoomDomain || data?.window || [0, 1];

  const themedTraces = useMemo(
    () =>
      (data?.traces || []).map((tr, idx) => ({
        ...tr,
        themedColor: pal.colors[idx % pal.colors.length],
      })),
    [data, pal],
  );
  const visibleTraces = useMemo(
    () => themedTraces.filter((tr) => !hidden[tr.name]),
    [themedTraces, hidden],
  );
  const linearAxis = useMemo(() => inferLinearYAxis(visibleTraces.length ? visibleTraces : themedTraces, t), [visibleTraces, themedTraces, t]);

  const canLogY = useMemo(() => {
    if (activeMode !== 'linear') return false;
    const list = visibleTraces.length ? visibleTraces : themedTraces;
    return list.some((tr) => (tr.linear || []).some((v) => Number.isFinite(v) && v > 0));
  }, [activeMode, visibleTraces, themedTraces]);

  const handleDragStart = (xv) => setDragRange([xv, xv]);
  const handleDragMove = (xv) => setDragRange((prev) => (prev ? [prev[0], xv] : null));
  const handleDragEnd = (xv) => {
    if (!dragRange) return;
    const x0 = dragRange[0];
    const x1 = xv ?? dragRange[1];
    setDragRange(null);
    const lo = Math.min(x0, x1);
    const hi = Math.max(x0, x1);
    const span = xDomain[1] - xDomain[0];
    const moved = activeLogX
      ? Math.abs(Math.log10(Math.max(hi, 1e-30)) - Math.log10(Math.max(lo, 1e-30))) > 0.04
      : hi - lo > span * 0.015;
    if (moved) {
      setZoomDomain([lo, hi]);
    } else if (cursorA === null) {
      setCursorA(x0);
    } else if (cursorB === null) {
      setCursorB(x0);
    } else {
      setCursorA(x0);
      setCursorB(null);
    }
  };

  const handleExportCsv = useCallback(() => {
    const list = visibleTraces.length ? visibleTraces : themedTraces;
    if (!list.length) return;
    const xName = isFreq ? 'frequency_Hz' : 'time_s';
    const ref = list[0];
    const xs =
      activeMode === 'bode' || activeMode === 'mag'
        ? ref.x_db || []
        : activeMode === 'phase'
          ? ref.x_phase || []
          : ref.x_lin || [];
    const cols = [xName];
    for (const tr of list) {
      if (activeMode === 'bode') {
        cols.push(`${tr.name}_dB`, `${tr.name}_deg`);
      } else if (activeMode === 'mag') {
        cols.push(`${tr.name}_dB`);
      } else if (activeMode === 'phase') {
        cols.push(`${tr.name}_deg`);
      } else {
        cols.push(linearAxis.unit ? `${tr.name}_${linearAxis.unit}` : tr.name);
      }
    }
    const rows = [cols.join(',')];
    for (let i = 0; i < xs.length; i += 1) {
      const xv = xs[i];
      if (xv < xDomain[0] || xv > xDomain[1]) continue;
      const line = [String(xv)];
      for (const tr of list) {
        if (activeMode === 'bode') {
          const db = sampleAt(tr.x_db, tr.mag_db, xv, activeLogX);
          const ph = sampleAt(tr.x_phase, tr.phase_deg, xv, activeLogX);
          line.push(db === null ? '' : String(db), ph === null ? '' : String(ph));
        } else if (activeMode === 'mag') {
          const db = sampleAt(tr.x_db, tr.mag_db, xv, activeLogX);
          line.push(db === null ? '' : String(db));
        } else if (activeMode === 'phase') {
          const ph = sampleAt(tr.x_phase, tr.phase_deg, xv, activeLogX);
          line.push(ph === null ? '' : String(ph));
        } else {
          const yv = sampleAt(tr.x_lin, tr.linear, xv, activeLogX);
          line.push(yv === null ? '' : String(yv));
        }
      }
      rows.push(line.join(','));
    }
    const safeName = String(data?.analysis || 'waveform').replace(/[^A-Za-z0-9_.-]+/g, '_');
    triggerDownload(new Blob([rows.join('\n') + '\n'], { type: 'text/csv;charset=utf-8' }), `${safeName}.csv`);
  }, [visibleTraces, themedTraces, isFreq, activeMode, xDomain, activeLogX, linearAxis.unit, data?.analysis]);

  const renderPanelsCanvas = useCallback(async () => {
    const wrap = panelsWrapRef.current;
    if (!wrap || typeof document === 'undefined') return null;
    const svgs = [...wrap.querySelectorAll('svg.vh-wave-svg')];
    if (!svgs.length) return null;
    const scale = 2;
    const width = 940;
    const headerH = 38;
    const panelHeights = svgs.map((el) => {
      const vb = (el.getAttribute('viewBox') || '').split(/\s+/).map(Number);
      return vb[3] || 240;
    });
    const totalH = headerH + panelHeights.reduce((a, b) => a + b, 0);
    const canvas = document.createElement('canvas');
    canvas.width = width * scale;
    canvas.height = totalH * scale;
    const ctx2d = canvas.getContext('2d');
    if (!ctx2d) return null;
    ctx2d.scale(scale, scale);
    ctx2d.fillStyle = pal.bg;
    ctx2d.fillRect(0, 0, width, totalH);
    ctx2d.fillStyle = pal.textPri;
    ctx2d.font = '600 13px -apple-system, BlinkMacSystemFont, sans-serif';
    ctx2d.fillText(formatAnalysisLabel(data?.analysis, lang) || 'Waveform', 18, 24);
    let yOff = headerH;
    for (let i = 0; i < svgs.length; i += 1) {
      const xml = new XMLSerializer().serializeToString(svgs[i]);
      const svgBlob = new Blob([xml], { type: 'image/svg+xml;charset=utf-8' });
      const url = URL.createObjectURL(svgBlob);
      try {
        const img = await new Promise((resolveImg, rejectImg) => {
          const im = new Image();
          im.onload = () => resolveImg(im);
          im.onerror = rejectImg;
          im.src = url;
        });
        ctx2d.drawImage(img, 0, yOff, width, panelHeights[i]);
      } finally {
        URL.revokeObjectURL(url);
      }
      yOff += panelHeights[i];
    }
    return canvas;
  }, [pal, data?.analysis, lang]);

  const handleExportPng = useCallback(async () => {
    const canvas = await renderPanelsCanvas();
    if (!canvas) return;
    const safeName = String(data?.analysis || 'waveform').replace(/[^A-Za-z0-9_.-]+/g, '_');
    canvas.toBlob((blob) => {
      if (blob) triggerDownload(blob, `${safeName}.png`);
    }, 'image/png');
  }, [renderPanelsCanvas, data?.analysis]);

  const handleAskSlice = useCallback(async () => {
    if (typeof onAskWaveform !== 'function' || !data) return;
    const hasBothCursors = cursorA !== null && cursorB !== null;
    const sliceSource = hasBothCursors ? 'cursors_ab' : zoomDomain ? 'zoom_window' : 'full_view';
    const [raw0, raw1] = hasBothCursors
      ? [Math.min(cursorA, cursorB), Math.max(cursorA, cursorB)]
      : xDomain;
    const xUnit = isFreq ? 'Hz' : 's';
    const tracesOut = [];
    const activeTraces = visibleTraces.length ? visibleTraces : themedTraces;
    for (const tr of activeTraces.slice(0, 8)) {
      if (activeMode === 'bode' || activeMode === 'mag' || activeMode === 'phase') {
        const db0 = sampleAt(tr.x_db, tr.mag_db, raw0, activeLogX);
        const db1 = sampleAt(tr.x_db, tr.mag_db, raw1, activeLogX);
        const ph0 = sampleAt(tr.x_phase, tr.phase_deg, raw0, activeLogX);
        const ph1 = sampleAt(tr.x_phase, tr.phase_deg, raw1, activeLogX);
        let minDb = Infinity;
        let maxDb = -Infinity;
        let minPh = Infinity;
        let maxPh = -Infinity;
        for (let i = 0; i < (tr.x_db?.length || 0); i += 1) {
          const x = tr.x_db[i];
          const y = tr.mag_db[i];
          if (x >= raw0 && x <= raw1 && Number.isFinite(y)) {
            if (y < minDb) minDb = y;
            if (y > maxDb) maxDb = y;
          }
        }
        for (let i = 0; i < (tr.x_phase?.length || 0); i += 1) {
          const x = tr.x_phase[i];
          const y = tr.phase_deg[i];
          if (x >= raw0 && x <= raw1 && Number.isFinite(y)) {
            if (y < minPh) minPh = y;
            if (y > maxPh) maxPh = y;
          }
        }
        tracesOut.push({
          signal: tr.name,
          mag_start_db: db0 !== null ? Number(db0.toFixed(3)) : null,
          mag_end_db: db1 !== null ? Number(db1.toFixed(3)) : null,
          delta_db: db0 !== null && db1 !== null ? Number((db1 - db0).toFixed(3)) : null,
          mag_min_db: Number.isFinite(minDb) ? Number(minDb.toFixed(3)) : null,
          mag_max_db: Number.isFinite(maxDb) ? Number(maxDb.toFixed(3)) : null,
          phase_start_deg: ph0 !== null ? Number(ph0.toFixed(2)) : null,
          phase_end_deg: ph1 !== null ? Number(ph1.toFixed(2)) : null,
          delta_phase_deg: ph0 !== null && ph1 !== null ? Number((ph1 - ph0).toFixed(2)) : null,
          phase_min_deg: Number.isFinite(minPh) ? Number(minPh.toFixed(2)) : null,
          phase_max_deg: Number.isFinite(maxPh) ? Number(maxPh.toFixed(2)) : null,
        });
      } else {
        const y0 = sampleAt(tr.x_lin, tr.linear, raw0, activeLogX);
        const y1 = sampleAt(tr.x_lin, tr.linear, raw1, activeLogX);
        let minY = Infinity;
        let maxY = -Infinity;
        let xAtMax = null;
        let xAtMin = null;
        for (let i = 0; i < (tr.x_lin?.length || 0); i += 1) {
          const x = tr.x_lin[i];
          const y = tr.linear[i];
          if (x >= raw0 && x <= raw1 && Number.isFinite(y)) {
            if (y < minY) {
              minY = y;
              xAtMin = x;
            }
            if (y > maxY) {
              maxY = y;
              xAtMax = x;
            }
          }
        }
        const deltaY = y0 !== null && y1 !== null ? y1 - y0 : null;
        let overshootPct = null;
        if (deltaY !== null && Math.abs(deltaY) > 1e-9 && Number.isFinite(maxY) && Number.isFinite(minY)) {
          const os = deltaY > 0 ? (maxY - y1) / deltaY : (y1 - minY) / Math.abs(deltaY);
          overshootPct = Number((Math.max(0, os) * 100).toFixed(2));
        }
        tracesOut.push({
          signal: tr.name,
          unit: linearAxis.unit || '',
          y_start: y0,
          y_end: y1,
          delta_y: deltaY,
          y_min: Number.isFinite(minY) ? minY : null,
          y_max: Number.isFinite(maxY) ? maxY : null,
          pk_pk: Number.isFinite(minY) && Number.isFinite(maxY) ? maxY - minY : null,
          x_at_min: xAtMin,
          x_at_max: xAtMax,
          ...(overshootPct !== null ? { overshoot_pct: overshootPct } : {}),
        });
      }
    }
    let cropDataUrl = null;
    try {
      const canvas = await renderPanelsCanvas();
      if (canvas) cropDataUrl = canvas.toDataURL('image/png');
    } catch {
      cropDataUrl = null;
    }
    const rangeLabel = `${fmtEng(raw0, xUnit, 3)} → ${fmtEng(raw1, xUnit, 3)}`;
    let deltaSummary = `Δ${isFreq ? 'f' : 't'}=${fmtEng(raw1 - raw0, xUnit, 3)}`;
    const t0 = tracesOut[0];
    if (t0) {
      if (t0.delta_db !== undefined && t0.delta_db !== null) {
        deltaSummary += ` · ΔdB=${t0.delta_db} dB · Δφ=${t0.delta_phase_deg ?? 0}°`;
      } else if (t0.pk_pk !== undefined && t0.pk_pk !== null) {
        deltaSummary += ` · Pk-Pk=${fmtEng(t0.pk_pk, linearAxis.unit, 3)}`;
        if (t0.overshoot_pct !== undefined && t0.overshoot_pct > 0) {
          deltaSummary += ` · OS=${t0.overshoot_pct}%`;
        }
      }
    }
    onAskWaveform({
      cropDataUrl,
      context: {
        run_id: waveSpec?.runId || null,
        analysis: data.analysis || null,
        active_mode: activeMode,
        slice_source: sliceSource,
        x_unit: xUnit,
        x_range: [raw0, raw1],
        range_label: rangeLabel,
        delta_summary: deltaSummary,
        cursor_a: cursorA,
        cursor_b: cursorB,
        traces: tracesOut,
        global_metrics: data.metrics || {},
      },
    });
  }, [
    onAskWaveform,
    data,
    cursorA,
    cursorB,
    zoomDomain,
    xDomain,
    isFreq,
    visibleTraces,
    themedTraces,
    activeMode,
    activeLogX,
    linearAxis.unit,
    renderPanelsCanvas,
    waveSpec?.runId,
  ]);

  if (loading) {
    return (
      <div className="vh-empty">
        <div className="vh-hint">{t.waveLoading}</div>
      </div>
    );
  }
  if (err || !data) {
    return (
      <div className="vh-empty">
        <div className="vh-error">{err ? translateError(err, lang) : t.waveUnavailable}</div>
        {onShowPng && (
          <button type="button" className="vh-btn vh-btn-sm" onClick={onShowPng}>
            {t.waveViewPng}
          </button>
        )}
      </div>
    );
  }

  const primary = visibleTraces[0] || themedTraces[0];
  const pm = primary ? data.metrics?.[primary.name] || {} : {};
  const dm = primary ? data.deltas?.[primary.name] || {} : {};
  const panels =
    activeMode === 'bode'
      ? [
          { ylabel: t.waveYMag, kind: 'db' },
          { ylabel: t.waveYPhase, kind: 'phase' },
        ]
      : [
          {
            ylabel:
              activeMode === 'mag'
                ? t.waveYMag
                : activeMode === 'phase'
                  ? t.waveYPhase
                  : linearAxis.label,
            kind: activeMode === 'mag' ? 'db' : activeMode === 'phase' ? 'phase' : 'linear',
          },
        ];

  const specParts = [];
  if (pm.dc_db !== undefined) {
    specParts.push(`DC: ${Math.abs(pm.dc_db) < 0.005 ? '0.00' : pm.dc_db.toFixed(2)} dB`);
  }
  if (pm.f_3db_hz !== undefined) {
    const pct = dm.pct_f_3db_hz !== undefined ? ` (${dm.pct_f_3db_hz >= 0 ? '+' : ''}${dm.pct_f_3db_hz}%)` : '';
    specParts.push(`f-3dB: ${fmtEng(pm.f_3db_hz, 'Hz', 3)}${pct}`);
  }
  if (pm.ugbw_hz !== undefined) {
    specParts.push(`UGBW: ${fmtEng(pm.ugbw_hz, 'Hz', 3)}`);
  }
  if (pm.phase_margin_deg !== undefined) {
    specParts.push(`PM: ${pm.phase_margin_deg.toFixed(1)}°`);
  } else if (pm.phase_at_3db_deg !== undefined) {
    specParts.push(`φ@-3dB: ${pm.phase_at_3db_deg.toFixed(1)}°`);
  }
  if (pm.pp !== undefined) {
    specParts.push(`Pk-Pk: ${fmtEng(pm.pp, linearAxis.unit, 3)}`);
  }

  const primaryCursorReadout = (xv) => {
    if (xv === null || !primary) return null;
    if (activeMode === 'bode' || activeMode === 'mag' || activeMode === 'phase') {
      const db = sampleAt(primary.x_db, primary.mag_db, xv, activeLogX);
      const ph = sampleAt(primary.x_phase, primary.phase_deg, xv, activeLogX);
      return { x: xv, db, ph };
    }
    const y = sampleAt(primary.x_lin, primary.linear, xv, activeLogX);
    return { x: xv, y };
  };

  const cA = primaryCursorReadout(cursorA);
  const cB = primaryCursorReadout(cursorB);
  const xAxisTitle = isFreq ? t.waveXFreq : t.waveXTime;

  return (
    <div className="vh-wave-interactive" data-theme={theme}>
      <div className="vh-wave-bar">
        <div className="vh-wave-spec">
          <strong>{formatAnalysisLabel(data.analysis, lang)}</strong>
          {specParts.map((part) => (
            <span key={part}>| {part}</span>
          ))}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
          {(isFreq || data.has_complex) && (
            <div className="vh-wave-seg">
              {[
                ['bode', t.waveModeBode],
                ['mag', t.waveModeDb],
                ['phase', t.waveModePhase],
                ['linear', t.waveModeLin],
              ].map(([id, lbl]) => (
                <button key={id} type="button" data-active={String(activeMode === id)} onClick={() => setMode(id)}>
                  {lbl}
                </button>
              ))}
            </div>
          )}
          {isFreq && (
            <button
              type="button"
              className="vh-wave-btn"
              data-active={String(activeLogX)}
              onClick={() => setLogX((v) => !v)}
            >
              {activeLogX ? t.waveLogX : t.waveLinX}
            </button>
          )}
          {canLogY && (
            <button
              type="button"
              className="vh-wave-btn"
              data-active={String(logY)}
              onClick={() => setLogY((v) => !v)}
            >
              {logY ? t.waveLogY : t.waveLinY}
            </button>
          )}
          <button
            type="button"
            className="vh-wave-btn"
            onClick={() => setTheme((cur) => (cur === 'light' ? 'dark' : 'light'))}
          >
            {theme === 'light' ? t.waveDark : t.waveLight}
          </button>
          {zoomDomain && (
            <button type="button" className="vh-wave-btn" onClick={() => setZoomDomain(null)}>
              {t.waveResetZoom}
            </button>
          )}
          {(cursorA !== null || cursorB !== null) && (
            <button
              type="button"
              className="vh-wave-btn"
              onClick={() => {
                setCursorA(null);
                setCursorB(null);
              }}
            >
              {t.waveClearCursors}
            </button>
          )}
          {onAskWaveform && (
            <button
              type="button"
              className="vh-wave-btn vh-wave-btn-ask"
              title={t.btnAskWaveSliceTitle}
              onClick={() => void handleAskSlice()}
            >
              {t.btnAskWaveSlice}
            </button>
          )}
          <button type="button" className="vh-wave-btn" onClick={handleExportPng}>
            {t.waveExportPng}
          </button>
          <button type="button" className="vh-wave-btn" onClick={handleExportCsv}>
            {t.waveExportCsv}
          </button>
          {onShowPng && (
            <button type="button" className="vh-wave-btn" onClick={onShowPng}>
              {t.wavePngToggle}
            </button>
          )}
        </div>
      </div>

      {/* Trace legend + live crosshair readout */}
      <div className="vh-wave-hud">
        <div className="vh-wave-legend">
          {themedTraces.map((tr) => (
            <button
              key={tr.name}
              type="button"
              className="vh-wave-item"
              data-hidden={String(Boolean(hidden[tr.name]))}
              onClick={() => setHidden((prev) => ({ ...prev, [tr.name]: !prev[tr.name] }))}
            >
              <span
                className="vh-wave-swatch"
                style={{
                  borderTop: `2px ${tr.dashed ? 'dashed' : 'solid'} ${tr.themedColor}`,
                }}
              />
              <span>{tr.name}</span>
            </button>
          ))}
        </div>

        <div className="vh-wave-readout">
          {hoverX !== null ? (
            <>
              <span>{isFreq ? 'f' : 't'} = {fmtEng(hoverX, isFreq ? 'Hz' : 's', 4)}</span>
              {visibleTraces.slice(0, 3).map((tr) => {
                if (activeMode === 'bode') {
                  const db = sampleAt(tr.x_db, tr.mag_db, hoverX, activeLogX);
                  const ph = sampleAt(tr.x_phase, tr.phase_deg, hoverX, activeLogX);
                  return (
                    <span key={tr.name} style={{ color: tr.themedColor }}>
                      {tr.name}: {db?.toFixed(2)} dB / {ph?.toFixed(1)}°
                    </span>
                  );
                }
                const xs = activeMode === 'mag' ? tr.x_db : activeMode === 'phase' ? tr.x_phase : tr.x_lin;
                const ys = activeMode === 'mag' ? tr.mag_db : activeMode === 'phase' ? tr.phase_deg : tr.linear;
                const yv = sampleAt(xs, ys, hoverX, activeLogX);
                const suffix = activeMode === 'mag' ? ' dB' : activeMode === 'phase' ? '°' : '';
                return (
                  <span key={tr.name} style={{ color: tr.themedColor }}>
                    {tr.name}: {activeMode === 'linear' ? fmtEng(yv, linearAxis.unit, 4) : `${yv?.toFixed(2)}${suffix}`}
                  </span>
                );
              })}
            </>
          ) : (
            <span style={{ opacity: 0.72 }}>{t.waveHintBar}</span>
          )}
        </div>
      </div>

      {/* Dual cursor A/B delta strip */}
      {(cA || cB) && (
        <div className="vh-wave-cursors">
          {cA && (
            <span>
              <strong style={{ color: pal.cursorA }}>A:</strong> {fmtEng(cA.x, isFreq ? 'Hz' : 's', 4)}
              {cA.db !== undefined
                ? ` (${cA.db.toFixed(2)} dB, ${cA.ph?.toFixed(1)}°)`
                : ` (${fmtEng(cA.y, linearAxis.unit, 4)})`}
            </span>
          )}
          {cB && (
            <span>
              <strong style={{ color: pal.cursorB }}>B:</strong> {fmtEng(cB.x, isFreq ? 'Hz' : 's', 4)}
              {cB.db !== undefined
                ? ` (${cB.db.toFixed(2)} dB, ${cB.ph?.toFixed(1)}°)`
                : ` (${fmtEng(cB.y, linearAxis.unit, 4)})`}
            </span>
          )}
          {cA && cB && (
            <span>
              <strong>Δ:</strong> Δ{isFreq ? 'f' : 't'}={fmtEng(cB.x - cA.x, isFreq ? 'Hz' : 's', 4)}
              {!isFreq && Math.abs(cB.x - cA.x) > 0 ? ` (1/Δt=${fmtEng(1 / Math.abs(cB.x - cA.x), 'Hz', 3)})` : ''}
              {isFreq && cA.x > 0 ? ` (${(cB.x / cA.x).toFixed(2)}×)` : ''}
              {cA.db !== undefined && cB.db !== undefined
                ? ` · ΔdB=${(cB.db - cA.db).toFixed(2)} dB · Δφ=${((cB.ph || 0) - (cA.ph || 0)).toFixed(1)}°`
                : ` · Δy=${fmtEng((cB.y || 0) - (cA.y || 0), linearAxis.unit, 4)}`}
            </span>
          )}
          {onAskWaveform && (
            <button
              type="button"
              className="vh-wave-btn vh-wave-btn-ask"
              style={{ marginLeft: 'auto' }}
              title={t.btnAskWaveSliceTitle}
              onClick={() => void handleAskSlice()}
            >
              {t.btnAskWaveSlice}
            </button>
          )}
        </div>
      )}

      <div ref={panelsWrapRef} className="vh-wave-panels">
        {panels.map((p, idx) => (
          <InteractiveSvgPanel
            key={p.kind}
            ylabel={p.ylabel}
            xAxisTitle={xAxisTitle}
            kind={p.kind}
            traces={visibleTraces}
            xDomain={xDomain}
            logX={activeLogX}
            logY={logY && canLogY}
            isFreq={isFreq}
            showBottomAxis={idx === panels.length - 1}
            pal={pal}
            hoverX={hoverX}
            cursorA={cursorA}
            cursorB={cursorB}
            dragRange={dragRange}
            onHover={setHoverX}
            onLeave={() => {
              setHoverX(null);
              setDragRange(null);
            }}
            onDragStart={handleDragStart}
            onDragMove={handleDragMove}
            onDragEnd={handleDragEnd}
            onResetZoom={() => setZoomDomain(null)}
          />
        ))}
      </div>
    </div>
  );
}
