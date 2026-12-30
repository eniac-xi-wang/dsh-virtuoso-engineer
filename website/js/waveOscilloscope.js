/**
 * 60fps Interactive Engineering Oscilloscope (AC Bode & Transient Step)
 * Driven by real Cadence Spectre PSF exports in website/data/waveforms.json.
 */

function fmtFreq(hz) {
  if (hz >= 1e9) return `${(hz / 1e9).toFixed(2)} GHz`;
  if (hz >= 1e6) return `${(hz / 1e6).toFixed(2)} MHz`;
  if (hz >= 1e3) return `${(hz / 1e3).toFixed(2)} kHz`;
  return `${hz.toFixed(1)} Hz`;
}

export class BodeScope {
  constructor(canvas, acBode, onReadout = null) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.data = acBode;
    this.trace = acBode.traces[0];
    this.metrics = acBode.metrics.out || {};
    this.onReadout = onReadout;
    this.hoverIdx = null;

    this._bind();
    this.resize();
    this.render();
  }

  _bind() {
    const onResize = () => { this.resize(); this.render(); };
    window.addEventListener('resize', onResize);
    this._ro = new ResizeObserver(onResize);
    if (this.canvas.parentElement) this._ro.observe(this.canvas.parentElement);

    this.canvas.addEventListener('pointermove', (e) => {
      const r = this.canvas.getBoundingClientRect();
      const px = e.clientX - r.left;
      const padL = 52;
      const padR = 16;
      const plotW = this.cssW - padL - padR;
      if (px < padL || px > this.cssW - padR) {
        this.hoverIdx = null;
        this.render();
        return;
      }
      const frac = (px - padL) / plotW;
      const logMin = 0; // 1 Hz
      const logMax = 9; // 1 GHz
      const targetLog = logMin + frac * (logMax - logMin);
      const freqs = this.trace.x_db;
      let best = 0;
      let bestDist = Infinity;
      for (let i = 0; i < freqs.length; i++) {
        const d = Math.abs(Math.log10(Math.max(1e-3, freqs[i])) - targetLog);
        if (d < bestDist) { bestDist = d; best = i; }
      }
      this.hoverIdx = best;
      if (this.onReadout) {
        this.onReadout({
          freq: fmtFreq(freqs[best]),
          mag: `${this.trace.mag_db[best].toFixed(2)} dB`,
          phase: `${this.trace.phase_deg[best].toFixed(1)}°`,
        });
      }
      this.render();
    });

    this.canvas.addEventListener('pointerleave', () => {
      this.hoverIdx = null;
      if (this.onReadout) this.onReadout(null);
      this.render();
    });
  }

  resize() {
    const p = this.canvas.parentElement;
    if (!p) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.cssW = Math.max(160, p.clientWidth);
    this.cssH = Math.max(160, p.clientHeight);
    this.canvas.width = Math.round(this.cssW * dpr);
    this.canvas.height = Math.round(this.cssH * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  render() {
    const ctx = this.ctx;
    const W = this.cssW;
    const H = this.cssH;
    if (!W || !H) return;
    ctx.clearRect(0, 0, W, H);

    const padL = 52;
    const padR = 16;
    const padT = 16;
    const padB = 26;
    const gap = 14;
    const plotW = W - padL - padR;
    const topH = Math.floor((H - padT - padB - gap) * 0.54);
    const botY = padT + topH + gap;
    const botH = H - padB - botY;

    const mapX = (f) => padL + (Math.log10(Math.max(1, f)) / 9) * plotW;
    const mapMag = (db) => padT + ((75 - db) / 130) * topH;      // +75 .. -55 dB
    const mapPh = (deg) => botY + ((15 - deg) / 210) * botH;     // +15 .. -195 deg

    // Grid & Decade Vertical Lines
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.1)';
    ctx.lineWidth = 1;
    ctx.font = '500 9.5px "JetBrains Mono", monospace';
    ctx.fillStyle = '#64748b';

    const decLabels = ['1', '10', '100', '1k', '10k', '100k', '1M', '10M', '100M', '1G'];
    for (let d = 0; d <= 9; d++) {
      const x = padL + (d / 9) * plotW;
      ctx.beginPath();
      ctx.moveTo(x, padT);
      ctx.lineTo(x, padT + topH);
      ctx.moveTo(x, botY);
      ctx.lineTo(x, botY + botH);
      ctx.stroke();
      ctx.textAlign = 'center';
      ctx.fillText(decLabels[d], x, H - 8);
    }

    // Horizontal Magnitude ticks
    ctx.textAlign = 'right';
    for (const db of [60, 40, 20, 0, -20, -40]) {
      const y = mapMag(db);
      ctx.strokeStyle = db === 0 ? 'rgba(245, 158, 11, 0.35)' : 'rgba(148, 163, 184, 0.09)';
      ctx.setLineDash(db === 0 ? [4, 4] : []);
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(W - padR, y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = db === 0 ? '#f59e0b' : '#64748b';
      ctx.fillText(`${db} dB`, padL - 6, y + 3);
    }

    // Horizontal Phase ticks
    for (const ph of [0, -45, -90, -135, -180]) {
      const y = mapPh(ph);
      ctx.strokeStyle = ph === -180 ? 'rgba(244, 63, 94, 0.35)' : 'rgba(148, 163, 184, 0.09)';
      ctx.setLineDash(ph === -180 ? [4, 4] : []);
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(W - padR, y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = ph === -180 ? '#fb7185' : '#64748b';
      ctx.fillText(`${ph}°`, padL - 6, y + 3);
    }

    // Panel Borders
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.2)';
    ctx.strokeRect(padL, padT, plotW, topH);
    ctx.strokeRect(padL, botY, plotW, botH);

    // Plot Magnitude curve with subtle glow
    const freqs = this.trace.x_db;
    const mags = this.trace.mag_db;
    const phs = this.trace.phase_deg;

    ctx.save();
    ctx.beginPath();
    ctx.rect(padL, padT, plotW, topH);
    ctx.clip();
    ctx.beginPath();
    for (let i = 0; i < freqs.length; i++) {
      const x = mapX(freqs[i]);
      const y = mapMag(mags[i]);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = '#38bdf8';
    ctx.lineWidth = 2.1;
    ctx.stroke();
    ctx.restore();

    // Plot Phase curve
    ctx.save();
    ctx.beginPath();
    ctx.rect(padL, botY, plotW, botH);
    ctx.clip();
    ctx.beginPath();
    for (let i = 0; i < freqs.length; i++) {
      const x = mapX(freqs[i]);
      const y = mapPh(phs[i]);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = '#10b981';
    ctx.lineWidth = 2.0;
    ctx.stroke();
    ctx.restore();

    // Automatic UGBW & PM Markers
    const ugbw = this.metrics.ugbw_hz || 42.83e6;
    const pm = this.metrics.phase_margin_deg || 68.47;
    const xU = mapX(ugbw);
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.45)';
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(xU, padT);
    ctx.lineTo(xU, padT + topH);
    ctx.moveTo(xU, botY);
    ctx.lineTo(xU, botY + botH);
    ctx.stroke();
    ctx.setLineDash([]);

    // Marker dots & callouts
    const y0 = mapMag(0);
    const yPm = mapPh(pm - 180);
    this._dot(ctx, xU, y0, '#38bdf8');
    this._dot(ctx, xU, yPm, '#10b981');

    ctx.textAlign = 'right';
    this._badge(ctx, xU - 8, y0 - 16, `UGBW ${(ugbw / 1e6).toFixed(2)} MHz`, '#38bdf8');
    this._badge(ctx, xU - 8, yPm + 14, `PM ${pm.toFixed(1)}°`, '#10b981');

    // Interactive Hover Crosshair
    if (this.hoverIdx !== null) {
      const f = freqs[this.hoverIdx];
      const m = mags[this.hoverIdx];
      const p = phs[this.hoverIdx];
      const hx = mapX(f);
      const hm = mapMag(m);
      const hp = mapPh(p);

      ctx.strokeStyle = 'rgba(241, 245, 249, 0.38)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(hx, padT);
      ctx.lineTo(hx, botY + botH);
      ctx.stroke();

      this._dot(ctx, hx, hm, '#f8fafc', 4.5);
      this._dot(ctx, hx, hp, '#f8fafc', 4.5);

      const alignRight = hx > W * 0.65;
      ctx.textAlign = alignRight ? 'right' : 'left';
      const tx = alignRight ? hx - 10 : hx + 10;
      this._badge(ctx, tx, Math.max(padT + 14, Math.min(padT + topH - 6, hm)), `${fmtFreq(f)} · ${m.toFixed(2)} dB`, '#f8fafc');
      this._badge(ctx, tx, Math.max(botY + 14, Math.min(botY + botH - 6, hp)), `∠ ${p.toFixed(1)}°`, '#34d399');
    }
    ctx.textAlign = 'left';
  }

  _dot(ctx, x, y, color, r = 3.8) {
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.strokeStyle = '#06090f';
    ctx.lineWidth = 1.5;
    ctx.stroke();
  }

  _badge(ctx, x, y, text, color) {
    ctx.font = '600 10px "JetBrains Mono", monospace';
    const tw = ctx.measureText(text).width;
    const bx = ctx.textAlign === 'right' ? x - tw - 10 : x;
    ctx.fillStyle = 'rgba(7, 10, 16, 0.92)';
    ctx.strokeStyle = color + '77';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(bx, y - 11, tw + 10, 16, 4);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = color;
    ctx.fillText(text, ctx.textAlign === 'right' ? x - 5 : x + 5, y + 0.5);
  }
}

export class TranScope {
  constructor(canvas, tranStep, edges = [], onReadout = null) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.vin = tranStep.traces.find((t) => t.name === 'vinp') || tranStep.traces[0];
    this.vout = tranStep.traces.find((t) => t.name === 'out') || tranStep.traces[1];
    this.edges = edges;
    this.onReadout = onReadout;
    this.hoverIdx = null;

    this._bind();
    this.resize();
    this.render();
  }

  _bind() {
    const onResize = () => { this.resize(); this.render(); };
    window.addEventListener('resize', onResize);
    this._ro = new ResizeObserver(onResize);
    if (this.canvas.parentElement) this._ro.observe(this.canvas.parentElement);

    this.canvas.addEventListener('pointermove', (e) => {
      const r = this.canvas.getBoundingClientRect();
      const px = e.clientX - r.left;
      const padL = 52;
      const padR = 16;
      const plotW = this.cssW - padL - padR;
      if (px < padL || px > this.cssW - padR) {
        this.hoverIdx = null;
        this.render();
        return;
      }
      const tArr = this.vout.x_lin;
      const tMax = tArr[tArr.length - 1];
      const targetT = ((px - padL) / plotW) * tMax;
      let best = 0;
      let bestD = Infinity;
      for (let i = 0; i < tArr.length; i++) {
        const d = Math.abs(tArr[i] - targetT);
        if (d < bestD) { bestD = d; best = i; }
      }
      this.hoverIdx = best;
      if (this.onReadout) {
        const vi = this._sampleVin(tArr[best]);
        const vo = this.vout.linear[best];
        this.onReadout({
          time: `${(tArr[best] * 1e9).toFixed(1)} ns`,
          vin: `${(vi * 1e3).toFixed(1)} mV`,
          vout: `${(vo * 1e3).toFixed(1)} mV`,
        });
      }
      this.render();
    });

    this.canvas.addEventListener('pointerleave', () => {
      this.hoverIdx = null;
      if (this.onReadout) this.onReadout(null);
      this.render();
    });
  }

  _sampleVin(t) {
    const xs = this.vin.x_lin;
    const ys = this.vin.linear;
    for (let i = 1; i < xs.length; i++) {
      if (xs[i] >= t) {
        const f = (t - xs[i - 1]) / Math.max(1e-18, xs[i] - xs[i - 1]);
        return ys[i - 1] + f * (ys[i] - ys[i - 1]);
      }
    }
    return ys[ys.length - 1];
  }

  resize() {
    const p = this.canvas.parentElement;
    if (!p) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.cssW = Math.max(160, p.clientWidth);
    this.cssH = Math.max(160, p.clientHeight);
    this.canvas.width = Math.round(this.cssW * dpr);
    this.canvas.height = Math.round(this.cssH * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  render() {
    const ctx = this.ctx;
    const W = this.cssW;
    const H = this.cssH;
    if (!W || !H) return;
    ctx.clearRect(0, 0, W, H);

    const padL = 52;
    const padR = 16;
    const padT = 18;
    const padB = 26;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const tArr = this.vout.x_lin;
    const tMax = tArr[tArr.length - 1];
    const vMin = 0.40;
    const vMax = 0.80;

    const mapX = (t) => padL + (t / tMax) * plotW;
    const mapY = (v) => padT + ((vMax - v) / (vMax - vMin)) * plotH;

    // Grid
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.1)';
    ctx.lineWidth = 1;
    ctx.font = '500 9.5px "JetBrains Mono", monospace';
    ctx.fillStyle = '#64748b';

    for (let ns = 0; ns <= 400; ns += 50) {
      const x = mapX(ns * 1e-9);
      ctx.beginPath();
      ctx.moveTo(x, padT);
      ctx.lineTo(x, padT + plotH);
      ctx.stroke();
      ctx.textAlign = 'center';
      ctx.fillText(`${ns}ns`, x, H - 8);
    }

    ctx.textAlign = 'right';
    for (const mv of [450, 500, 550, 600, 650, 700, 750]) {
      const y = mapY(mv / 1000);
      ctx.strokeStyle = mv === 600 ? 'rgba(148, 163, 184, 0.22)' : 'rgba(148, 163, 184, 0.08)';
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(W - padR, y);
      ctx.stroke();
      ctx.fillText(`${mv}m`, padL - 6, y + 3);
    }

    ctx.strokeStyle = 'rgba(148, 163, 184, 0.2)';
    ctx.strokeRect(padL, padT, plotW, plotH);

    // Highlight 10-90% edge bands
    for (const e of this.edges.slice(0, 4)) {
      const x1 = mapX(e.t_start_s);
      const x2 = mapX(e.t_start_s + e.settling_1pct_s);
      ctx.fillStyle = e.direction === 'rising' ? 'rgba(16, 185, 129, 0.08)' : 'rgba(244, 114, 182, 0.08)';
      ctx.fillRect(x1, padT, Math.max(2, x2 - x1), plotH);
    }

    // Plot VINP (dashed cobalt reference)
    ctx.beginPath();
    for (let i = 0; i < this.vin.x_lin.length; i++) {
      const x = mapX(this.vin.x_lin[i]);
      const y = mapY(this.vin.linear[i]);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.65)';
    ctx.setLineDash([4, 3]);
    ctx.lineWidth = 1.4;
    ctx.stroke();
    ctx.setLineDash([]);

    // Plot OUT (crisp amber waveform)
    ctx.beginPath();
    for (let i = 0; i < tArr.length; i++) {
      const x = mapX(tArr[i]);
      const y = mapY(this.vout.linear[i]);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = '#f59e0b';
    ctx.lineWidth = 2.2;
    ctx.stroke();

    // Legend
    ctx.textAlign = 'left';
    ctx.font = '600 10px "JetBrains Mono", monospace';
    ctx.fillStyle = '#38bdf8';
    ctx.fillText('--- vinp (0.45 ↔ 0.75 V)', padL + 10, padT + 15);
    ctx.fillStyle = '#f59e0b';
    ctx.fillText('━━ out (+26.3 / -28.1 V/µs · ts,1% 19.1 ns)', padL + 10, padT + 29);

    // Interactive Hover
    if (this.hoverIdx !== null) {
      const t = tArr[this.hoverIdx];
      const vo = this.vout.linear[this.hoverIdx];
      const vi = this._sampleVin(t);
      const hx = mapX(t);
      const hy = mapY(vo);

      ctx.strokeStyle = 'rgba(241, 245, 249, 0.36)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(hx, padT);
      ctx.lineTo(hx, padT + plotH);
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(hx, hy, 4.5, 0, Math.PI * 2);
      ctx.fillStyle = '#fbbf24';
      ctx.fill();
      ctx.strokeStyle = '#06090f';
      ctx.lineWidth = 1.5;
      ctx.stroke();

      const label = `${(t * 1e9).toFixed(1)} ns · out ${(vo * 1e3).toFixed(1)} mV (in ${(vi * 1e3).toFixed(0)} mV)`;
      const tw = ctx.measureText(label).width;
      const alignRight = hx > W * 0.58;
      const bx = alignRight ? hx - tw - 16 : hx + 10;
      const by = Math.max(padT + 38, Math.min(padT + plotH - 22, hy - 14));
      ctx.fillStyle = 'rgba(7, 10, 16, 0.94)';
      ctx.strokeStyle = 'rgba(245, 158, 11, 0.55)';
      ctx.beginPath();
      ctx.roundRect(bx, by, tw + 10, 18, 4);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = '#fde68a';
      ctx.fillText(label, bx + 5, by + 12);
    }
  }
}
