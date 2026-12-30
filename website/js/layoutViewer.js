/**
 * Interactive 60fps HTML5 Canvas TSMC 65nm GDS Viewer
 * Supports 2D Planar (pan/zoom/cursor µm readout) AND smooth 2.5D Isometric
 * Exploded Metal-Stack visualization over all 5,325 real silicon rectangles.
 */

export const LAYER_META = [
  { id: 'NW',    label: 'N-Well',    gds: '3/0',   fill: 'rgba(217, 119, 6, 0.14)',   stroke: '#d97706', z: 0.0,  defaultOn: true },
  { id: 'OD',    label: 'Active OD', gds: '6/0',   fill: 'rgba(16, 185, 129, 0.34)',  stroke: '#10b981', z: 1.0,  defaultOn: true },
  { id: 'VTL_N', label: 'LVT Imp',   gds: '12/0',  fill: 'rgba(45, 212, 191, 0.14)',  stroke: '#2dd4bf', z: 1.35, defaultOn: true },
  { id: 'VTH_N', label: 'HVT Imp',   gds: '67/0',  fill: 'rgba(167, 139, 250, 0.16)', stroke: '#a78bfa', z: 1.35, defaultOn: true },
  { id: 'RPO',   label: 'Res RPO',   gds: '29/0',  fill: 'rgba(251, 146, 60, 0.18)',  stroke: '#fb923c', z: 1.7,  defaultOn: true },
  { id: 'PO',    label: 'Poly PO',   gds: '17/0',  fill: 'rgba(245, 158, 11, 0.42)',  stroke: '#f59e0b', z: 2.2,  defaultOn: true },
  { id: 'CO',    label: 'Contact',   gds: '30/0',  fill: 'rgba(226, 232, 240, 0.85)', stroke: '#94a3b8', z: 3.1,  defaultOn: true },
  { id: 'M1',    label: 'Metal 1',   gds: '31/0',  fill: 'rgba(56, 189, 248, 0.48)',  stroke: '#38bdf8', z: 4.1,  defaultOn: true },
  { id: 'VIA1',  label: 'Via 1',     gds: '51/0',  fill: 'rgba(244, 63, 94, 0.92)',   stroke: '#fb7185', z: 5.1,  defaultOn: true },
  { id: 'M2',    label: 'Metal 2',   gds: '32/0',  fill: 'rgba(244, 114, 182, 0.56)', stroke: '#f472b6', z: 6.1,  defaultOn: true },
  { id: 'VIA2',  label: 'Via 2',     gds: '52/0',  fill: 'rgba(250, 204, 21, 0.92)',  stroke: '#facc15', z: 7.1,  defaultOn: true },
  { id: 'M3',    label: 'Metal 3',   gds: '33/0',  fill: 'rgba(96, 165, 250, 0.62)',  stroke: '#60a5fa', z: 8.1,  defaultOn: true },
];

export class LayoutViewer {
  constructor(canvas, data, options = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.data = data;
    this.onHover = options.onHover || null;
    this.showPins = options.showPins !== false;
    this.compact = Boolean(options.compact);

    const [x1, y1, x2, y2] = data.bbox_um;
    this.cx = (x1 + x2) / 2;
    this.cy = (y1 + y2) / 2;
    this.wUm = Math.max(1, x2 - x1);
    this.hUm = Math.max(1, y2 - y1);

    this.visible = new Set(LAYER_META.filter((l) => l.defaultOn).map((l) => l.id));

    // View state (0 = pure 2D planar, 1 = isometric 3D exploded metal stack)
    this.mode3d = options.initial3d ? 1 : 0;
    this.targetMode3d = this.mode3d;
    this.explode = options.explode ?? 0.68; // 0..1 Z separation factor
    this.yaw = -0.58;   // radians
    this.pitch = 0.62;  // tilt factor
    this.zoom = 1.0;
    this.panX = 0;
    this.panY = 0;

    this.dragging = false;
    this.lastX = 0;
    this.lastY = 0;
    this.animating = false;

    this._bindEvents();
    this.resize();
    this.render();
  }

  _bindEvents() {
    const c = this.canvas;
    const onResize = () => {
      this.resize();
      this.render();
    };
    window.addEventListener('resize', onResize);
    this._ro = new ResizeObserver(onResize);
    if (c.parentElement) this._ro.observe(c.parentElement);

    c.addEventListener('pointerdown', (e) => {
      this.dragging = true;
      this.lastX = e.clientX;
      this.lastY = e.clientY;
      c.setPointerCapture(e.pointerId);
    });

    c.addEventListener('pointermove', (e) => {
      const rect = c.getBoundingClientRect();
      const px = e.clientX - rect.left;
      const py = e.clientY - rect.top;

      if (this.dragging) {
        const dx = e.clientX - this.lastX;
        const dy = e.clientY - this.lastY;
        this.lastX = e.clientX;
        this.lastY = e.clientY;
        if (this.targetMode3d > 0.5) {
          this.yaw += dx * 0.008;
          this.pitch = Math.max(0.28, Math.min(0.95, this.pitch + dy * 0.004));
        } else {
          this.panX += dx;
          this.panY += dy;
        }
        this.render();
      } else if (this.onHover && this.mode3d < 0.05) {
        const um = this.screenToUm2D(px, py);
        if (um) this.onHover(um.x, um.y);
      }
    });

    const endDrag = () => {
      this.dragging = false;
    };
    c.addEventListener('pointerup', endDrag);
    c.addEventListener('pointercancel', endDrag);

    c.addEventListener('wheel', (e) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.12 : 0.89;
      this.zoom = Math.max(0.55, Math.min(6.0, this.zoom * factor));
      this.render();
    }, { passive: false });
  }

  resize() {
    const parent = this.canvas.parentElement;
    if (!parent) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(100, parent.clientWidth);
    const h = Math.max(100, parent.clientHeight);
    this.cssW = w;
    this.cssH = h;
    this.canvas.width = Math.round(w * dpr);
    this.canvas.height = Math.round(h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  setMode3D(enabled) {
    this.targetMode3d = enabled ? 1 : 0;
    this._startAnim();
  }

  setExplode(val) {
    this.explode = Math.max(0, Math.min(1.4, Number(val)));
    this.render();
  }

  setYaw(val) {
    this.yaw = Number(val);
    this.render();
  }

  toggleLayer(id) {
    if (this.visible.has(id)) this.visible.delete(id);
    else this.visible.add(id);
    this.render();
    return this.visible.has(id);
  }

  setAllLayers(on) {
    this.visible.clear();
    if (on) LAYER_META.forEach((l) => this.visible.add(l.id));
    this.render();
  }

  resetView() {
    this.zoom = 1.0;
    this.panX = 0;
    this.panY = 0;
    this.yaw = -0.58;
    this.pitch = 0.62;
    this.render();
  }

  _startAnim() {
    if (this.animating) return;
    this.animating = true;
    const tick = () => {
      const diff = this.targetMode3d - this.mode3d;
      if (Math.abs(diff) < 0.008) {
        this.mode3d = this.targetMode3d;
        this.animating = false;
        this.render();
        return;
      }
      this.mode3d += diff * 0.16;
      this.render();
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  _baseScale() {
    const pad = this.compact ? 42 : 68;
    const s2d = Math.min((this.cssW - pad) / this.wUm, (this.cssH - pad) / this.hUm);
    const s3d = s2d * 0.72;
    const t = this.mode3d;
    return (s2d * (1 - t) + s3d * t) * this.zoom;
  }

  project(xUm, yUm, zLevel = 0) {
    const scale = this._baseScale();
    const dx = xUm - this.cx;
    const dy = yUm - this.cy;
    const t = this.mode3d;

    // 2D coordinates (y flipped so +Y is up like GDS)
    const x2d = this.cssW / 2 + this.panX + dx * scale;
    const y2d = this.cssH / 2 + this.panY - dy * scale;

    if (t < 0.001) return [x2d, y2d];

    // 2.5D Isometric projection with user yaw & tilt
    const cosY = Math.cos(this.yaw);
    const sinY = Math.sin(this.yaw);
    const rx = dx * cosY - dy * sinY;
    const ry = dx * sinY + dy * cosY;
    const zLift = (zLevel - 3.8) * (14.5 * this.explode) * (this.zoom * 0.75 + 0.25);

    const x3d = this.cssW / 2 + this.panX + rx * scale;
    const y3d = this.cssH / 2 + this.panY - ry * scale * this.pitch - zLift;

    return [x2d * (1 - t) + x3d * t, y2d * (1 - t) + y3d * t];
  }

  screenToUm2D(px, py) {
    const scale = this._baseScale();
    if (!scale) return null;
    const x = (px - this.cssW / 2 - this.panX) / scale + this.cx;
    const y = -(py - this.cssH / 2 - this.panY) / scale + this.cy;
    return { x, y };
  }

  render() {
    const ctx = this.ctx;
    if (!ctx || !this.cssW || !this.cssH) return;
    ctx.clearRect(0, 0, this.cssW, this.cssH);

    // Subtle coordinate grid on silicon substrate plane (z = -0.3)
    this._drawSubstrateGrid(ctx);

    const t = this.mode3d;
    const isFlat = t < 0.005;

    for (const layer of LAYER_META) {
      if (!this.visible.has(layer.id)) continue;
      const rects = this.data.layers[layer.id];
      if (!rects || !rects.length) continue;

      // In 3D mode, draw a subtle translucent substrate/layer plane outline for major metal/poly planes
      if (t > 0.25 && ['NW', 'PO', 'M1', 'M2', 'M3'].includes(layer.id)) {
        const [bx1, by1, bx2, by2] = this.data.bbox_um;
        const p1 = this.project(bx1, by1, layer.z);
        const p2 = this.project(bx2, by1, layer.z);
        const p3 = this.project(bx2, by2, layer.z);
        const p4 = this.project(bx1, by2, layer.z);
        ctx.beginPath();
        ctx.moveTo(p1[0], p1[1]);
        ctx.lineTo(p2[0], p2[1]);
        ctx.lineTo(p3[0], p3[1]);
        ctx.lineTo(p4[0], p4[1]);
        ctx.closePath();
        ctx.strokeStyle = layer.stroke + '38';
        ctx.lineWidth = 1;
        ctx.stroke();

        // Layer Z-tag along the right edge in 3D mode
        if (!this.compact && t > 0.55) {
          ctx.font = '600 10px "JetBrains Mono", monospace';
          ctx.fillStyle = layer.stroke;
          ctx.fillText(layer.id, p2[0] + 8, p2[1] + 3);
        }
      }

      ctx.fillStyle = layer.fill;
      ctx.strokeStyle = layer.stroke;
      const skipStroke = layer.id === 'CO' || (rects.length > 800 && this.zoom < 1.5);
      ctx.lineWidth = layer.id === 'NW' ? 1.25 : 0.75;

      if (isFlat) {
        const scale = this._baseScale();
        const ox = this.cssW / 2 + this.panX;
        const oy = this.cssH / 2 + this.panY;
        ctx.beginPath();
        for (let i = 0; i < rects.length; i++) {
          const r = rects[i];
          const sx = ox + (r[0] - this.cx) * scale;
          const sy = oy - (r[3] - this.cy) * scale;
          const sw = Math.max(0.7, (r[2] - r[0]) * scale);
          const sh = Math.max(0.7, (r[3] - r[1]) * scale);
          ctx.rect(sx, sy, sw, sh);
        }
        ctx.fill();
        if (!skipStroke) ctx.stroke();
      } else {
        // 3D Projected Manhattan Quads (batched per layer for smooth 60fps!)
        ctx.beginPath();
        for (let i = 0; i < rects.length; i++) {
          const r = rects[i];
          // Skip dense contacts when zoomed out in 3D for ultra-crisp 60fps
          if (layer.id === 'CO' && i % 2 === 1 && this.zoom < 1.6) continue;
          const p1 = this.project(r[0], r[1], layer.z);
          const p2 = this.project(r[2], r[1], layer.z);
          const p3 = this.project(r[2], r[3], layer.z);
          const p4 = this.project(r[0], r[3], layer.z);
          ctx.moveTo(p1[0], p1[1]);
          ctx.lineTo(p2[0], p2[1]);
          ctx.lineTo(p3[0], p3[1]);
          ctx.lineTo(p4[0], p4[1]);
          ctx.closePath();
        }
        ctx.fill();
        if (!skipStroke) ctx.stroke();
      }
    }

    // Draw top-level pin callouts
    if (this.showPins && this.data.pins) {
      this._drawPins(ctx);
    }

    // Draw subtle 10µm scale bar in 2D mode
    if (isFlat) {
      this._drawScaleBar(ctx);
    }
  }

  _drawSubstrateGrid(ctx) {
    const [bx1, by1, bx2, by2] = this.data.bbox_um;
    const step = 10;
    const gx0 = Math.floor(bx1 / step) * step;
    const gy0 = Math.floor(by1 / step) * step;
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.08)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let x = gx0; x <= bx2 + step; x += step) {
      const a = this.project(x, gy0, -0.3);
      const b = this.project(x, by2 + 2, -0.3);
      ctx.moveTo(a[0], a[1]);
      ctx.lineTo(b[0], b[1]);
    }
    for (let y = gy0; y <= by2 + step; y += step) {
      const a = this.project(gx0, y, -0.3);
      const b = this.project(bx2 + 2, y, -0.3);
      ctx.moveTo(a[0], a[1]);
      ctx.lineTo(b[0], b[1]);
    }
    ctx.stroke();
  }

  _drawPins(ctx) {
    const zPin = 6.35; // M2 pin plane
    ctx.font = '600 10.5px "JetBrains Mono", monospace';
    for (const pin of this.data.pins) {
      const [x1, y1, x2, y2] = pin.bbox;
      const [px, py] = this.project((x1 + x2) / 2, (y1 + y2) / 2, zPin);
      const label = pin.name.toUpperCase();
      const tw = ctx.measureText(label).width;
      const padX = 5;
      const bw = tw + padX * 2;
      const bh = 16;

      let ox = -bw / 2;
      let oy = -bh - 5;
      if (pin.name === 'vinp' || pin.name === 'vinm') { ox = -bw - 6; oy = -bh / 2; }
      if (pin.name === 'out') { ox = 8; oy = -bh / 2; }
      if (pin.name === 'gnd') { oy = 7; }

      ctx.fillStyle = 'rgba(7, 10, 16, 0.9)';
      ctx.strokeStyle = pin.name === 'vdd' ? '#f59e0b' : pin.name === 'gnd' ? '#10b981' : '#38bdf8';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(px + ox, py + oy, bw, bh, 4);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = '#f1f5f9';
      ctx.fillText(label, px + ox + padX, py + oy + 11.5);
    }
  }

  _drawScaleBar(ctx) {
    const scale = this._baseScale();
    const barPx = 10 * scale;
    if (barPx < 25 || barPx > 240) return;
    const x2 = this.cssW - 18;
    const x1 = x2 - barPx;
    const y = this.cssH - 16;
    ctx.strokeStyle = '#94a3b8';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(x1, y - 4);
    ctx.lineTo(x1, y);
    ctx.lineTo(x2, y);
    ctx.lineTo(x2, y - 4);
    ctx.stroke();
    ctx.font = '500 10px "JetBrains Mono", monospace';
    ctx.fillStyle = '#94a3b8';
    ctx.textAlign = 'center';
    ctx.fillText('10 µm', (x1 + x2) / 2, y - 6);
    ctx.textAlign = 'left';
  }
}
