// Trace, don't freehand (0012 §8a): turn a reference picture into a pixel grid the `bitmap`
// component consumes. Node only (uses node:zlib); PNG, 8-bit, non-interlaced, any colour type.

import { inflateSync } from "node:zlib";

export function decodePng(buf) {
  const sig = [137, 80, 78, 71, 13, 10, 26, 10];
  if (!sig.every((b, i) => buf[i] === b)) throw new Error("not a PNG file");
  let pos = 8, width = 0, height = 0, depth = 0, color = 0, interlace = 0, palette = null, trns = null;
  const idat = [];
  while (pos < buf.length) {
    const len = buf.readUInt32BE(pos);
    const type = buf.toString("ascii", pos + 4, pos + 8);
    const data = buf.subarray(pos + 8, pos + 8 + len);
    if (type === "IHDR") { width = data.readUInt32BE(0); height = data.readUInt32BE(4); depth = data[8]; color = data[9]; interlace = data[12]; }
    else if (type === "PLTE") palette = data;
    else if (type === "tRNS") trns = data;
    else if (type === "IDAT") idat.push(data);
    else if (type === "IEND") break;
    pos += 12 + len;
  }
  if (depth !== 8 || interlace) throw new Error("only 8-bit non-interlaced PNG is supported; re-save the image");
  const channels = { 0: 1, 2: 3, 3: 1, 4: 2, 6: 4 }[color];
  if (!channels) throw new Error(`unsupported PNG colour type ${color}`);
  const raw = inflateSync(Buffer.concat(idat));
  const stride = width * channels;
  const px = Buffer.alloc(height * stride);
  for (let y = 0; y < height; y++) {
    const f = raw[y * (stride + 1)];
    const line = raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1));
    for (let x = 0; x < stride; x++) {
      const a = x >= channels ? px[y * stride + x - channels] : 0;
      const b = y ? px[(y - 1) * stride + x] : 0;
      const c = x >= channels && y ? px[(y - 1) * stride + x - channels] : 0;
      let v = line[x];
      if (f === 1) v += a; else if (f === 2) v += b; else if (f === 3) v += (a + b) >> 1;
      else if (f === 4) { const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c); v += pa <= pb && pa <= pc ? a : pb <= pc ? b : c; }
      px[y * stride + x] = v & 255;
    }
  }
  // RGBA accessor
  const at = (x, y) => {
    const i = y * stride + x * channels;
    if (color === 6) return [px[i], px[i + 1], px[i + 2], px[i + 3]];
    if (color === 2) return [px[i], px[i + 1], px[i + 2], 255];
    if (color === 0) return [px[i], px[i], px[i], 255];
    if (color === 4) return [px[i], px[i], px[i], px[i + 1]];
    const k = px[i];
    return [palette[k * 3], palette[k * 3 + 1], palette[k * 3 + 2], trns && k < trns.length ? trns[k] : 255];
  };
  return { width, height, at };
}

// Rows of "X" (ink) and "." (empty), `size` cells wide. Ink = opaque and darker than `threshold`
// when the picture has no transparency, or simply opaque when it does.
export function traceBitmap(buf, { size = 32, threshold = 128, invert = false } = {}) {
  const img = decodePng(buf);
  const cols = Math.max(4, Math.min(128, size));
  const cell = img.width / cols;
  const rows = Math.max(1, Math.round(img.height / cell));
  let hasAlpha = false;
  for (let y = 0; y < img.height && !hasAlpha; y += Math.max(1, Math.floor(img.height / 32))) for (let x = 0; x < img.width; x += Math.max(1, Math.floor(img.width / 32))) if (img.at(x, y)[3] < 250) { hasAlpha = true; break; }
  const out = [];
  for (let r = 0; r < rows; r++) {
    let line = "";
    for (let c = 0; c < cols; c++) {
      let ink = 0, n = 0;
      for (let y = Math.floor(r * cell); y < Math.min(img.height, Math.floor((r + 1) * cell)); y++) for (let x = Math.floor(c * cell); x < Math.min(img.width, Math.floor((c + 1) * cell)); x++) {
        const [R, G, B, A] = img.at(x, y);
        const dark = (R * 0.299 + G * 0.587 + B * 0.114) < threshold;
        ink += hasAlpha ? (A > 128 ? 1 : 0) : (dark !== invert ? 1 : 0);
        n++;
      }
      line += n && ink / n >= 0.5 ? "X" : ".";
    }
    out.push(line);
  }
  return out;
}
