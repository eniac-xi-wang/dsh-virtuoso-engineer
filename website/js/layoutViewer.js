/**
 * Interactive 60fps HTML5 Canvas 2D / True-Extruded 3D Silicon Metal-Stack Viewer
 * Renders real GDS polygons across 12 foundry layers with extruded 3D slab sides,
 * rising 3D via pillars, translucent plane frames, and gentle optional auto-orbit.
 */

export const LAYER_META = [
  { id: 'NW',    label: 'N-Well',    gds: '3/0',   fill: 'rgba(217, 119, 6, 0.13)',   top3d: 'rgba(217, 119, 6, 0.16)',  side3d: 'rgba(146, 64, 14, 0.35)',  stroke: '#d97706', z: 0.0,  thick: 0.18, defaultOn: true },
  { id: 'OD',    label: 'Active OD', gds: '6/0',   fill: 'rgba(16, 185, 129, 0.36)',  top3d: 'rgba(16, 185, 129, 0.50)', side3d: 'rgba(5, 110, 76, 0.72)',   stroke: '#10b981', z: 0.9,  thick: 0.28, defaultOn: true },
  { id: 'VTL_N', label: 'LVT Imp',   gds: '12/0',  fill: 'rgba(45, 212, 191, 0.14)',  top3d: 'rgba(45, 212, 191, 0.14)', side3d: 'rgba(20, 140, 130, 0.25)', stroke: '#2dd4bf', z: 1.25, thick: 0.08, defaultOn: true },
  { id: 'VTH_N', label: 'HVT Imp',   gds: '67/0',  fill: 'rgba(167, 139, 250, 0.16)', top3d: 'rgba(167, 139, 250, 0.16)',side3d: 'rgba(109, 40, 217, 0.25)', stroke: '#a78bfa', z: 1.25, thick: 0.08, defaultOn: true },
  { id: 'RPO',   label: 'Res RPO',   gds: '29/0',  fill: 'rgba(251, 146, 60, 0.18)',  top3d: 'rgba(251, 146, 60, 0.20)', side3d: 'rgba(194, 65, 12, 0.35)',  stroke: '#fb923c', z: 1.65, thick: 0.12, defaultOn: true },
  { id: 'PO',    label: 'Poly PO',   gds: '17/0',  fill: 'rgba(245, 158, 11, 0.45)',  top3d: 'rgba(245, 158, 11, 0.62)', side3d: 'rgba(161, 98, 7, 0.85)',   stroke: '#f59e0b', z: 2.15, thick: 0.32, defaultOn: true },
  { id: 'CO',    label: 'Contact',   gds: '30/0',  fill: 'rgba(226, 232, 240, 0.85)', top3d: 'rgba(226, 232, 240, 0.85)',side3d: 'rgba(100, 116, 139, 0.85)',stroke: '#94a3b8', z: 2.55, thick: 1.45, defaultOn: true, isVia: true },
  { id: 'M1',    label: 'Metal 1',   gds: '31/0',  fill: 'rgba(56, 189, 248, 0.50)',  top3d: 'rgba(56, 189, 248, 0.68)', side3d: 'rgba(3, 105, 161, 0.88)',  stroke: '#38bdf8', z: 4.05, thick: 0.42, defaultOn: true },
  { id: 'VIA1',  label: 'Via 1',     gds: '51/0',  fill: 'rgba(244, 63, 94, 0.95)',   top3d: 'rgba(251, 113, 133, 0.96)',side3d: 'rgba(190, 18, 60, 0.92)',  stroke: '#fb7185', z: 4.55, thick: 1.50, defaultOn: true, isVia: true },
  { id: 'M2',    label: 'Metal 2',   gds: '32/0',  fill: 'rgba(244, 114, 182, 0.56)', top3d: 'rgba(244, 114, 182, 0.74)',side3d: 'rgba(157, 23, 77, 0.90)',  stroke: '#f472b6', z: 6.10, thick: 0.48, defaultOn: true },
  { id: 'VIA2',  label: 'Via 2',     gds: '52/0',  fill: 'rgba(250, 204, 21, 0.95)',  top3d: 'rgba(253, 224, 71, 0.96)', side3d: 'rgba(180, 83, 9, 0.92)',   stroke: '#facc15', z: 6.65, thick: 1.55, defaultOn: true, isVia: true },
  { id: 'M3',    label: 'Metal 3',   gds: '33/0',  fill: 'rgba(96, 165, 250, 0.64)',  top3d: 'rgba(96, 165, 250, 0.82)', side3d: 'rgba(29, 78, 216, 0.92)',  stroke: '#93c5fd', z: 8.25, thick: 0.56, defaultOn: true },
];

export class LayoutViewer {
  constructor(canvas, data, options = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.data = data;
    this.onHover = options.onHover || null;
    this.onYawChange = options.onYawChange || null;
    this.showPins = options.showPins !== false;
    this.compact = Boolean(options.compact);

    const [x1, y1, x2, y2] = data.bbox_um;
    this.cx = (x1 + x2) / 2;
    this.cy = (y1 + y2) / 2;
    this.wUm = Math.max(1, x2 - x1);
    this.hUm = Math.max(1, y2 - y1);

    this.visible = new Set(LAYER_META.filter((l) => l.defaultOn).map((l) => l.id));

    // View state (0 = pure 2D planar, 1 = isometric 3D extruded metal stack)
    this.mode3d = options.initial3d ? 1 : 0;
    this.targetMode3d = this.mode3d;
    this.explode = options.explode ?? 0.78;
    this.yaw = options.yaw ?? -0.58;
    this.pitch = options.pitch ?? 0.56;
    this.zoom = options.zoom ?? 1.05;
    this.panX = 0;
    this.panY = 0;

    this.autoOrbit = Boolean(options.autoOrbit && options.initial3d);
    this._orbitDir = 1;
    this._lastTs = 0;

    this.dragging = false;
    this.lastX = 0;
    this.lastY = 0;
    this.animating = false;

    this._bindEvents();
    this.resize();
    this.render();
    if (this.autoOrbit) this._startAnim();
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
      this.autoOrbit = false;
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
          this.pitch = Math.max(0.28, Math.min(0.88, this.pitch + dy * 0.0038));
          if (this.onYawChange) this.onYawChange(this.yaw);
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
      this.autoOrbit = false;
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

  setMode3D(enabled, { autoOrbit = false } = {}) {
    this.targetMode3d = enabled ? 1 : 0;
    this.autoOrbit = Boolean(enabled && autoOrbit);
    this._startAnim();
  }

  setExplode(val) {
    this.explode = Math.max(0, Math.min(1.4, Number(val)));
    this.render();
  }

  setYaw(val) {
    this.autoOrbit = false;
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
    this.zoom = 1.05;
    this.panX = 0;
    this.panY = 0;
    this.yaw = -0.58;
    this.pitch = 0.56;
    if (this.onYawChange) this.onYawChange(this.yaw);
    this.render();
  }

  _startAnim() {
    if (this.animating) return;
    this.animating = true;
    this._lastTs = performance.now();
    const tick = (ts) => {
      const dt = Math.min(0.05, (ts - this._lastTs) / 1000);
      this._lastTs = ts;
      let keepGoing = false;

      const diff = this.targetMode3d - this.mode3d;
      if (Math.abs(diff) >= 0.006) {
        this.mode3d += diff * 0.15;
        keepGoing = true;
      } else {
        this.mode3d = this.targetMode3d;
      }

      if (this.autoOrbit && this.mode3d > 0.9 && !this.dragging) {
        // Gentle pendulum sway between -0.82 and -0.32 rad so chip never flips awkwardly
        this.yaw += this._orbitDir * dt * 0.11;
        if (this.yaw > -0.30) { this.yaw = -0.30; this._orbitDir = -1; }
        if (this.yaw < -0.86) { this.yaw = -0.86; this._orbitDir = 1; }
        keepGoing = true;
      }

      this.render();
      if (keepGoing) {
        requestAnimationFrame(tick);
      } else {
        this.animating = false;
      }
    };
    requestAnimationFrame(tick);
  }

  _baseScale() {
    const pad = this.compact ? 40 : 68;
    const s2d = Math.min((this.cssW - pad) / this.wUm, (this.cssH - pad) / this.hUm);
    const s3d = s2d * 0.78;
    const t = this.mode3d;
    return (s2d * (1 - t) + s3d * t) * this.zoom;
  }

  _zLiftPx(zLevel) {
    return (zLevel - 3.9) * (15.5 * this.explode) * (this.zoom * 0.72 + 0.28);
  }

  project(xUm, yUm, zLevel = 0) {
    const scale = this._baseScale();
    const dx = xUm - this.cx;
    const dy = yUm - this.cy;
    const t = this.mode3d;

    const x2d = this.cssW / 2 + this.panX + dx * scale;
    const y2d = this.cssH / 2 + this.panY - dy * scale;

    if (t < 0.001) return [x2d, y2d];

    const cosY = Math.cos(this.yaw);
    const sinY = Math.sin(this.yaw);
    const rx = dx * cosY - dy * sinY;
    const ry = dx * sinY + dy * cosY;
    const zLift = this._zLiftPx(zLevel);

    const x3d = this.cssW / 2 + this.panX + rx * scale;
    const y3d = this.cssH / 2 + this.panY + 14 - ry * scale * this.pitch - zLift;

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

    const t = this.mode3d;
    const isFlat = t < 0.005;

    // 1. Silicon Die Base Slab (gives authentic 3D hardware depth in 3D mode)
    this._drawDieBase(ctx, t);
    this._drawSubstrateGrid(ctx);

    // 2. Render each layer bottom-to-top
    for (const layer of LAYER_META) {
      if (!this.visible.has(layer.id)) continue;
      const rects = this.data.layers[layer.id];
      if (!rects || !rects.length) continue;

      // Subtle translucent bounding plane for major interconnect tiers in 3D mode
      if (t > 0.25 && ['NW', 'PO', 'M1', 'M2', 'M3'].includes(layer.id)) {
        this._drawLayerFrame(ctx, layer, t);
      }

      if (isFlat) {
        this._drawLayer2D(ctx, layer, rects);
      } else {
        this._drawLayer3D(ctx, layer, rects, t);
      }
    }

    if (this.showPins && this.data.pins) {
      this._drawPins(ctx);
    }

    if (isFlat) {
      this._drawScaleBar(ctx);
    }
  }

  _drawDieBase(ctx, t) {
    if (t < 0.15) return;
    const [bx1, by1, bx2, by2] = this.data.bbox_um;
    const pad = 2.2;
    const zTop = -0.35;
    const zBot = -1.15;
    const t1 = this.project(bx1 - pad, by1 - pad, zTop);
    const t2 = this.project(bx2 + pad, by1 - pad, zTop);
    const t3 = this.project(bx2 + pad, by2 + pad, zTop);
    const t4 = this.project(bx1 - pad, by2 + pad, zTop);
    const b1 = this.project(bx1 - pad, by1 - pad, zBot);
    const b2 = this.project(bx2 + pad, by1 - pad, zBot);
    const b3 = this.project(bx2 + pad, by2 + pad, zBot);
    const b4 = this.project(bx1 - pad, by2 + pad, zBot);

    ctx.save();
    ctx.globalAlpha = Math.min(1, t * 1.15);

    // Silicon substrate top face
    ctx.beginPath();
    ctx.moveTo(t1[0], t1[1]); ctx.lineTo(t2[0], t2[1]);
    ctx.lineTo(t3[0], t3[1]); ctx.lineTo(t4[0], t4[1]);
    ctx.closePath();
    ctx.fillStyle = 'rgba(15, 23, 42, 0.72)';
    ctx.fill();
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.22)';
    ctx.lineWidth = 1;
    ctx.stroke();

    // Extruded silicon wafer front edge walls (choose lower-Y screen edges automatically)
    const edges = [
      [t1, t2, b2, b1],
      [t2, t3, b3, b2],
      [t3, t4, b4, b3],
      [t4, t1, b1, b4],
    ];
    // Draw the two front-facing side walls (those with highest screen Y midpoints)
    edges.sort((a, b) => (a[0][1] + a[1][1]) - (b[0][1] + b[1][1]));
    for (let i = 2; i < 4; i++) {
      const [p1, p2, q2, q1] = edges[i];
      ctx.beginPath();
      ctx.moveTo(p1[0], p1[1]); ctx.lineTo(p2[0], p2[1]);
      ctx.lineTo(q2[0], q2[1]); ctx.lineTo(q1[0], q1[1]);
      ctx.closePath();
      ctx.fillStyle = i === 3 ? 'rgba(30, 41, 59, 0.85)' : 'rgba(15, 23, 42, 0.92)';
      ctx.fill();
      ctx.strokeStyle = 'rgba(148, 163, 184, 0.16)';
      ctx.stroke();
    }
    ctx.restore();
  }

  _drawLayerFrame(ctx, layer, t) {
    const [bx1, by1, bx2, by2] = this.data.bbox_um;
    const p1 = this.project(bx1, by1, layer.z);
    const p2 = this.project(bx2, by1, layer.z);
    const p3 = this.project(bx2, by2, layer.z);
    const p4 = this.project(bx1, by2, layer.z);
    ctx.beginPath();
    ctx.moveTo(p1[0], p1[1]); ctx.lineTo(p2[0], p2[1]);
    ctx.lineTo(p3[0], p3[1]); ctx.lineTo(p4[0], p4[1]);
    ctx.closePath();
    ctx.fillStyle = layer.stroke + '08';
    ctx.fill();
    ctx.strokeStyle = layer.stroke + '38';
    ctx.lineWidth = 1;
    ctx.stroke();

    if (t > 0.55) {
      // Find rightmost corner for neat stack label
      const corners = [p1, p2, p3, p4];
      corners.sort((a, b) => b[0] - a[0]);
      const anchor = corners[0];
      ctx.font = '600 9.5px "JetBrains Mono", monospace';
      ctx.fillStyle = layer.stroke;
      ctx.fillText(layer.id, anchor[0] + 6, anchor[1] + 3);
    }
  }

  _drawLayer2D(ctx, layer, rects) {
    const scale = this._baseScale();
    const ox = this.cssW / 2 + this.panX;
    const oy = this.cssH / 2 + this.panY;
    const skipStroke = layer.id === 'CO' || (rects.length > 800 && this.zoom < 1.5);

    ctx.fillStyle = layer.fill;
    ctx.strokeStyle = layer.stroke;
    ctx.lineWidth = layer.id === 'NW' ? 1.25 : 0.75;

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
  }

  _drawLayer3D(ctx, layer, rects, t) {
    const zBot = layer.z;
    const zTop = layer.z + layer.thick * t;
    const skipStroke = layer.id === 'CO' || (rects.length > 800 && this.zoom < 1.5);

    // Special glowing vertical pillars for VIA1 / VIA2 (and sparse CO) so interconnects bridge layers in 3D!
    if (layer.isVia) {
      const step = layer.id === 'CO' ? (this.zoom < 1.5 ? 6 : 3) : 1;
      ctx.strokeStyle = layer.stroke;
      ctx.lineWidth = layer.id === 'CO' ? 0.9 : 1.9;
      ctx.beginPath();
      for (let i = 0; i < rects.length; i += step) {
        const r = rects[i];
        const mx = (r[0] + r[2]) * 0.5;
        const my = (r[1] + r[3]) * 0.5;
        const a = this.project(mx, my, zBot);
        const b = this.project(mx, my, zTop);
        ctx.moveTo(a[0], a[1]);
        ctx.lineTo(b[0], b[1]);
      }
      ctx.stroke();

      // Cap dots on top of VIA1/VIA2 pillars
      if (layer.id !== 'CO') {
        ctx.fillStyle = layer.top3d;
        ctx.beginPath();
        for (let i = 0; i < rects.length; i++) {
          const r = rects[i];
          const mx = (r[0] + r[2]) * 0.5;
          const my = (r[1] + r[3]) * 0.5;
          const b = this.project(mx, my, zTop);
          ctx.rect(b[0] - 1.5, b[1] - 1.2, 3.0, 2.4);
        }
        ctx.fill();
      }
      return;
    }

    // Extruded slab sides (for major metal/poly/OD layers) -> batched for 60fps!
    const extrudeSide = ['M1', 'M2', 'M3', 'PO', 'OD'].includes(layer.id) && t > 0.25;
    if (extrudeSide) {
      const dyPx = Math.max(1.5, (this._zLiftPx(zTop) - this._zLiftPx(zBot)));
      ctx.fillStyle = layer.side3d;
      ctx.beginPath();
      for (let i = 0; i < rects.length; i++) {
        const r = rects[i];
        const p1 = this.project(r[0], r[1], zTop);
        const p2 = this.project(r[2], r[1], zTop);
        const p3 = this.project(r[2], r[3], zTop);
        const p4 = this.project(r[0], r[3], zTop);
        // Bottom silhouette shifted down by slab thickness dyPx gives instant convincing 3D extrusion!
        ctx.moveTo(p1[0], p1[1] + dyPx);
        ctx.lineTo(p2[0], p2[1] + dyPx);
        ctx.lineTo(p3[0], p3[1] + dyPx);
        ctx.lineTo(p4[0], p4[1] + dyPx);
        ctx.closePath();
      }
      ctx.fill();
    }

    // Top bright illuminated face
    ctx.fillStyle = layer.top3d || layer.fill;
    ctx.strokeStyle = layer.stroke;
    ctx.lineWidth = layer.id === 'NW' ? 1.2 : 0.75;
    ctx.beginPath();
    for (let i = 0; i < rects.length; i++) {
      const r = rects[i];
      const p1 = this.project(r[0], r[1], zTop);
      const p2 = this.project(r[2], r[1], zTop);
      const p3 = this.project(r[2], r[3], zTop);
      const p4 = this.project(r[0], r[3], zTop);
      ctx.moveTo(p1[0], p1[1]);
      ctx.lineTo(p2[0], p2[1]);
      ctx.lineTo(p3[0], p3[1]);
      ctx.lineTo(p4[0], p4[1]);
      ctx.closePath();
    }
    ctx.fill();
    if (!skipStroke) ctx.stroke();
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
      const a = this.project(x, gy0, -0.32);
      const b = this.project(x, by2 + 2, -0.32);
      ctx.moveTo(a[0], a[1]);
      ctx.lineTo(b[0], b[1]);
    }
    for (let y = gy0; y <= by2 + step; y += step) {
      const a = this.project(gx0, y, -0.32);
      const b = this.project(bx2 + 2, y, -0.32);
      ctx.moveTo(a[0], a[1]);
      ctx.lineTo(b[0], b[1]);
    }
    ctx.stroke();
  }

  _drawPins(ctx) {
    const zPin = 6.75;
    ctx.font = '600 10px "JetBrains Mono", monospace';
    for (const pin of this.data.pins) {
      const [x1, y1, x2, y2] = pin.bbox;
      const [px, py] = this.project((x1 + x2) / 2, (y1 + y2) / 2, zPin);
      const label = pin.name.toUpperCase();
      const tw = ctx.measureText(label).width;
      const padX = 5;
      const bw = tw + padX * 2;
      const bh = 16;

      let ox = -bw / 2;
      let oy = -bh - 6;
      if (pin.name === 'vinp' || pin.name === 'vinm') { ox = -bw - 7; oy = -bh / 2; }
      if (pin.name === 'out') { ox = 8; oy = -bh / 2; }
      if (pin.name === 'gnd') { oy = 7; }

      ctx.fillStyle = 'rgba(7, 10, 16, 0.92)';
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
