/**
 * Zero-dependency RFC 6455 WebSocket server + RFB 3.8 client-to-server input gate.
 *
 * Used by the DSH Host plugin for:
 * 1) JSON event streams (/ws/virtuoso-events)
 * 2) Binary VNC/RFB proxying (/ws/virtuoso-vnc) where Host-side RFB parsing
 *    hard-drops pointer, keyboard, and clipboard input whenever control_mode != 'human'.
 */

import { createHash } from 'node:crypto';
import { EventEmitter } from 'node:events';

const WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';
const MAX_FRAME_BYTES = 16 * 1024 * 1024;

export class SimpleWebSocket extends EventEmitter {
  constructor(socket, head) {
    super();
    this.socket = socket;
    this.closed = false;
    this._buf = Buffer.alloc(0);
    this._fragOpcode = 0;
    this._fragChunks = [];

    socket.setNoDelay(true);
    socket.on('data', (chunk) => this._onData(chunk));
    socket.on('error', (err) => {
      if (this.listenerCount('error') > 0) {
        this.emit('error', err);
      }
      this._finishClose(1006, '');
    });
    socket.on('end', () => this._finishClose(1006, ''));
    socket.on('close', () => this._finishClose(1006, ''));

    if (head && head.length > 0) {
      this._onData(head);
    }
  }

  sendText(text) {
    this._sendFrame(0x1, Buffer.from(String(text), 'utf8'));
  }

  sendBinary(buf) {
    this._sendFrame(0x2, Buffer.isBuffer(buf) ? buf : Buffer.from(buf));
  }

  ping() {
    this._sendFrame(0x9, Buffer.alloc(0));
  }

  close(code = 1000, reason = '') {
    if (this.closed) return;
    const reasonBuf = Buffer.from(String(reason), 'utf8').subarray(0, 123);
    const payload = Buffer.alloc(2 + reasonBuf.length);
    payload.writeUInt16BE(code, 0);
    reasonBuf.copy(payload, 2);
    this._sendFrame(0x8, payload);
    this._finishClose(code, reason);
    try {
      this.socket.end();
    } catch {
      // ignore
    }
  }

  _sendFrame(opcode, payload) {
    if (
      this.closed ||
      !this.socket ||
      this.socket.destroyed ||
      !this.socket.writable ||
      this.socket.writableEnded
    ) {
      this._finishClose(1006, '');
      return;
    }
    const len = payload.length;
    let header;
    if (len < 126) {
      header = Buffer.alloc(2);
      header[0] = 0x80 | opcode;
      header[1] = len;
    } else if (len < 65536) {
      header = Buffer.alloc(4);
      header[0] = 0x80 | opcode;
      header[1] = 126;
      header.writeUInt16BE(len, 2);
    } else {
      header = Buffer.alloc(10);
      header[0] = 0x80 | opcode;
      header[1] = 127;
      header.writeBigUInt64BE(BigInt(len), 2);
    }
    try {
      this.socket.write(Buffer.concat([header, payload]), (err) => {
        if (err) this._finishClose(1006, '');
      });
    } catch {
      this._finishClose(1006, '');
    }
  }

  _finishClose(code, reason) {
    if (this.closed) return;
    this.closed = true;
    try {
      if (this.socket && !this.socket.destroyed && !this.socket.writable) {
        this.socket.destroy();
      }
    } catch {
      // ignore
    }
    this.emit('close', code, reason);
  }

  _onData(chunk) {
    if (this.closed) return;
    this._buf = this._buf.length === 0 ? chunk : Buffer.concat([this._buf, chunk]);

    while (this._buf.length >= 2) {
      const b0 = this._buf[0];
      const b1 = this._buf[1];
      const fin = (b0 & 0x80) !== 0;
      const opcode = b0 & 0x0f;
      const masked = (b1 & 0x80) !== 0;
      let len = b1 & 0x7f;
      let offset = 2;

      if (len === 126) {
        if (this._buf.length < 4) return;
        len = this._buf.readUInt16BE(2);
        offset = 4;
      } else if (len === 127) {
        if (this._buf.length < 10) return;
        const bigLen = this._buf.readBigUInt64BE(2);
        if (bigLen > BigInt(MAX_FRAME_BYTES)) {
          this.close(1009, 'frame too large');
          return;
        }
        len = Number(bigLen);
        offset = 10;
      }

      if (len > MAX_FRAME_BYTES) {
        this.close(1009, 'frame too large');
        return;
      }
      if (!masked) {
        // RFC 6455 requires all client-to-server frames to be masked.
        this.close(1002, 'unmasked client frame');
        return;
      }
      const need = offset + 4 + len;
      if (this._buf.length < need) return;

      const maskKey = this._buf.subarray(offset, offset + 4);
      const raw = this._buf.subarray(offset + 4, need);
      this._buf = this._buf.subarray(need);

      const payload = Buffer.allocUnsafe(len);
      for (let i = 0; i < len; i += 1) {
        payload[i] = raw[i] ^ maskKey[i & 3];
      }

      if (opcode === 0x8) {
        const code = payload.length >= 2 ? payload.readUInt16BE(0) : 1000;
        const reason = payload.length > 2 ? payload.subarray(2).toString('utf8') : '';
        this.close(code, reason);
        return;
      }
      if (opcode === 0x9) {
        this._sendFrame(0x0a, payload);
        continue;
      }
      if (opcode === 0x0a) {
        this.emit('pong', payload);
        continue;
      }

      if (opcode !== 0) {
        if (fin) {
          this.emit('message', payload, opcode === 0x2);
        } else {
          this._fragOpcode = opcode;
          this._fragChunks = [payload];
        }
      } else if (this._fragOpcode) {
        this._fragChunks.push(payload);
        if (fin) {
          const full = Buffer.concat(this._fragChunks);
          const isBin = this._fragOpcode === 0x2;
          this._fragOpcode = 0;
          this._fragChunks = [];
          this.emit('message', full, isBin);
        }
      }
    }
  }
}

export function acceptWebSocket(req, socket, head, { protocols = [] } = {}) {
  // Always guard raw TCP sockets against async EPIPE/ECONNRESET during upgrade.
  const onUpgradeErr = () => {
    try {
      socket.destroy();
    } catch {
      // ignore
    }
  };
  socket.on('error', onUpgradeErr);

  if (socket.destroyed || !socket.writable) {
    return null;
  }

  const key = req.headers['sec-websocket-key'];
  if (!key || typeof key !== 'string') {
    try {
      socket.write('HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n', onUpgradeErr);
      socket.destroy();
    } catch {
      // ignore
    }
    return null;
  }
  const accept = createHash('sha1').update(key + WS_GUID).digest('base64');
  const requested = String(req.headers['sec-websocket-protocol'] || '')
    .split(',')
    .map((p) => p.trim())
    .filter(Boolean);
  const chosen = protocols.find((p) => requested.includes(p));

  const lines = [
    'HTTP/1.1 101 Switching Protocols',
    'Upgrade: websocket',
    'Connection: Upgrade',
    `Sec-WebSocket-Accept: ${accept}`,
  ];
  if (chosen) {
    lines.push(`Sec-WebSocket-Protocol: ${chosen}`);
  }
  lines.push('', '');
  try {
    socket.write(lines.join('\r\n'), (err) => {
      if (err) onUpgradeErr();
    });
  } catch {
    onUpgradeErr();
    return null;
  }
  const ws = new SimpleWebSocket(socket, head);
  socket.off('error', onUpgradeErr);
  return ws;
}

// Strictly read-only navigation & selection keysym whitelist allowed during Read-Only Browse mode.
// Cadence Virtuoso itself ALSO enforces ?mode "r" on the preview window (defense in depth).
const READONLY_SAFE_KEYSYMS = new Set([
  0xff1b, // Escape (deselect / cancel)
  0xffe1, // Shift_L (additive select)
  0xffe2, // Shift_R
  0xffe3, // Control_L (toggle select / scroll zoom)
  0xffe4, // Control_R
  0x0066, // f (Fit view)
  0x0046, // F
  0x007a, // z (Zoom box)
  0x005a, // Z
  0x002b, // + (Zoom in)
  0x002d, // - (Zoom out)
  0xff51, // Left arrow (pan)
  0xff52, // Up arrow
  0xff53, // Right arrow
  0xff54, // Down arrow
]);

/**
 * RFB 3.8 Client-to-Server message parser & security gate.
 *
 * - Full Human Edit mode (allowInput() === true): forwards all pointer, keyboard, and clipboard messages.
 * - Read-Only Browse mode (allowPointerReadOnly() === true): forwards PointerEvent (zoom/pan/click-select)
 *   and strictly read-only navigation/modifier keysyms while blocking all write keys and clipboard.
 * - Locked Watch mode (both false): drops all input messages before reaching VNC.
 */
export class RfbInputGate {
  constructor({ allowInput, allowPointerReadOnly, onForward, onDrop, onProtocolError }) {
    this.allowInput = allowInput;
    this.allowPointerReadOnly = allowPointerReadOnly || (() => false);
    this.onForward = onForward;
    this.onDrop = onDrop || (() => {});
    this.onProtocolError = onProtocolError || (() => {});
    this.phase = 'version'; // version (12B) -> security (1B) -> clientInit (1B) -> messages
    this.buf = Buffer.alloc(0);
    this.droppedCount = 0;
  }

  _isReadOnlyFrameAllowed(parsed, frame) {
    if (!this.allowPointerReadOnly()) return false;
    if (parsed.type === 5) return true; // PointerEvent (zoom / pan / click-select)
    if (parsed.type === 4 && frame.length >= 8) {
      const keySym = frame.readUInt32BE(4);
      return READONLY_SAFE_KEYSYMS.has(keySym);
    }
    if (parsed.type === 255 && frame.length >= 12 && frame[1] === 0) {
      const keySym = frame.readUInt32BE(4);
      return READONLY_SAFE_KEYSYMS.has(keySym);
    }
    return false;
  }

  push(chunk) {
    const incoming = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    this.buf = this.buf.length === 0 ? incoming : Buffer.concat([this.buf, incoming]);

    while (this.buf.length > 0) {
      if (this.phase === 'version') {
        if (this.buf.length < 12) return;
        const msg = this.buf.subarray(0, 12);
        this.buf = this.buf.subarray(12);
        this.phase = 'security';
        this.onForward(msg);
        continue;
      }
      if (this.phase === 'security') {
        // SecurityType None (1) selection byte from client.
        const msg = this.buf.subarray(0, 1);
        this.buf = this.buf.subarray(1);
        this.phase = 'clientInit';
        this.onForward(msg);
        continue;
      }
      if (this.phase === 'clientInit') {
        const msg = this.buf.subarray(0, 1);
        this.buf = this.buf.subarray(1);
        this.phase = 'messages';
        this.onForward(msg);
        continue;
      }

      const parsed = this._nextMessageLength();
      if (parsed === null) return; // need more bytes
      if (parsed === -1) {
        this.onProtocolError(new Error(`Unsupported RFB client message type ${this.buf[0]}`));
        this.buf = Buffer.alloc(0);
        return;
      }
      if (this.buf.length < parsed.len) return;

      const frame = this.buf.subarray(0, parsed.len);
      this.buf = this.buf.subarray(parsed.len);

      if (parsed.isInput && !this.allowInput() && !this._isReadOnlyFrameAllowed(parsed, frame)) {
        this.droppedCount += 1;
        this.onDrop(parsed.type);
        continue;
      }
      this.onForward(frame);
    }
  }

  _nextMessageLength() {
    const type = this.buf[0];
    switch (type) {
      case 0: // SetPixelFormat
        return { type, len: 20, isInput: false };
      case 2: { // SetEncodings
        if (this.buf.length < 4) return null;
        const count = this.buf.readUInt16BE(2);
        return { type, len: 4 + count * 4, isInput: false };
      }
      case 3: // FramebufferUpdateRequest
        return { type, len: 10, isInput: false };
      case 4: // KeyEvent
        return { type, len: 8, isInput: true };
      case 5: // PointerEvent
        return { type, len: 6, isInput: true };
      case 6: { // ClientCutText (also handles ExtendedClipboard when len has high bit)
        if (this.buf.length < 8) return null;
        const rawLen = this.buf.readInt32BE(4);
        const payloadLen = rawLen < 0 ? Math.abs(rawLen) : rawLen;
        if (payloadLen > MAX_FRAME_BYTES) return -1;
        return { type, len: 8 + payloadLen, isInput: true };
      }
      case 150: // EnableContinuousUpdates
        return { type, len: 10, isInput: false };
      case 248: { // ClientFence
        if (this.buf.length < 9) return null;
        const length = this.buf[8];
        return { type, len: 9 + length, isInput: false };
      }
      case 251: { // SetDesktopSize
        if (this.buf.length < 8) return null;
        const numScreens = this.buf[6];
        return { type, len: 8 + numScreens * 16, isInput: false };
      }
      case 255: { // QEMU Client Message (sub-type 0 = ExtendedKeyEvent, 12B)
        if (this.buf.length < 2) return null;
        const sub = this.buf[1];
        if (sub === 0) return { type, len: 12, isInput: true };
        return -1;
      }
      default:
        return -1;
    }
  }
}
