'use strict';

// Private worker. Receive a bounded PNG/JPEG stream, return an annotated PNG
// or two big-endian dimensions and RGB pixels / printable SIXEL data.
// Never open user-supplied paths or send terminal control sequences.
const fs = require('node:fs');

function decode(bytes) {
  if (!bytes.length || bytes.length > 16 * 1024 * 1024) throw new Error('Invalid image size');
  if (bytes[0] === 0x89 && bytes.toString('ascii', 1, 4) === 'PNG') {
    const width = bytes.readUInt32BE(16);
    const height = bytes.readUInt32BE(20);
    if (!width || !height || width * height > 20e6) throw new Error('Invalid PNG dimensions');
    return require('pngjs').PNG.sync.read(bytes);
  }
  if (bytes[0] === 0xff && bytes[1] === 0xd8) {
    return require('jpeg-js').decode(bytes, {
      maxResolutionInMP: 20,
      maxMemoryUsageInMB: 192,
      useTArray: true,
    });
  }
  throw new Error('Unsupported image format');
}

// Match the numbered outlines in the terminal. Keep the original resolution,
// including alpha outside the rectangles. Notes travel in the editable draft.
function annotate(image, boxes) {
  const { data, width, height } = image;
  if (!Array.isArray(boxes) || !boxes.length || boxes.length > 9) throw new Error('Invalid marks');
  const size = Math.max(1, Math.round(Math.min(width, height) / 360));
  const digits = ['010110010010111','111001111100111','111001111001111',
    '101101111001001','111100111001111','111100111101111',
    '111001010010010','111101111101111','111101111001111'];
  const gold = [255, 198, 95, 255], ink = [19, 20, 24, 255];
  function fill(x, y, w, h, color) {
    for (let row = Math.max(y, 0); row < Math.min(height, y + h); row++) {
      for (let col = Math.max(x, 0); col < Math.min(width, x + w); col++)
        data.set(color, (row * width + col) * 4);
    }
  }
  boxes.forEach((box, i) => {
    if (!Array.isArray(box) || box.length !== 4 || !box.every(Number.isInteger))
      throw new Error('Invalid mark');
    const [x, y, right, bottom] = box;
    if (x < 0 || y < 0 || x >= right || y >= bottom || right > width || bottom > height)
      throw new Error('Mark outside image');
    const w = right - x, h = bottom - y;
    for (const [pad, color] of [[size, ink], [0, gold]]) {
      const line = 2 * (size + pad);
      fill(x-pad, y-pad, w+pad*2, line, color);
      fill(x-pad, bottom-line+pad, w+pad*2, line, color);
      fill(x-pad, y-pad, line, h+pad*2, color);
      fill(right-line+pad, y-pad, line, h+pad*2, color);
    }
    const unit = Math.min(Math.max(2, size * 2), Math.floor(Math.min(width, height) / 12));
    const bx = Math.min(x, width - unit * 5);
    const by = y >= unit * 7 ? y - unit * 7 : Math.min(y, height - unit * 7);
    fill(bx, by, unit * 5, unit * 7, gold);
    for (let k = 0; k < 15; k++) {
      if (digits[i][k] === '1')
        fill(bx+unit*(1+k%3), by+unit*(1+Math.floor(k/3)), unit, unit, ink);
    }
  });
  const result = require('pngjs').PNG.sync.write({width, height, data: Buffer.from(data)});
  if (result.length > 16 * 1024 * 1024) throw new Error('Export too large');
  return result;
}

function scale(image, maxWidth, maxHeight, zoom, panX, panY) {
  const { data, width, height } = image;
  const ratio = Math.min(maxWidth / width, maxHeight / height) * zoom;
  const scaledW = Math.max(1, Math.round(width * ratio));
  const scaledH = Math.max(1, Math.round(height * ratio));
  const w = Math.min(maxWidth, scaledW);
  const h = Math.min(maxHeight, scaledH);
  const offsetX = Math.round((scaledW - w) * panX);
  const offsetY = Math.round((scaledH - h) * panY);
  const out = Buffer.alloc(4 + w * h * 3);
  out.writeUInt16BE(w);
  out.writeUInt16BE(h, 2);
  let pos = 4;

  // Average the entire source area when shrinking, so fine lines and text
  // remain visible. Transparent pixels blend against a neutral background.
  for (let y = 0; y < h; y++) {
    const y0 = Math.floor((y + offsetY) * height / scaledH);
    const y1 = Math.max(y0 + 1, Math.floor((y + offsetY + 1) * height / scaledH));
    for (let x = 0; x < w; x++) {
      const x0 = Math.floor((x + offsetX) * width / scaledW);
      const x1 = Math.max(x0 + 1, Math.floor((x + offsetX + 1) * width / scaledW));
      let red = 0, green = 0, blue = 0;
      for (let row = y0; row < y1; row++) {
        for (let col = x0; col < x1; col++) {
          const p = 4 * (row * width + col);
          const alpha = data[p + 3] / 255;
          const background = (1 - alpha) * 28;
          red += data[p] * alpha + background;
          green += data[p + 1] * alpha + background;
          blue += data[p + 2] * alpha + background;
        }
      }
      const count = (y1 - y0) * (x1 - x0);
      out[pos++] = Math.round(red / count);
      out[pos++] = Math.round(green / count);
      out[pos++] = Math.round(blue / count);
    }
  }
  return out;
}

// Keep small palettes exact. For photos, bound the histogram to 32³ bins,
// preserving the average of the original samples in each occupied bin.
function histogram(rgb, mask = 0xffffff) {
  const bins = new Map();
  const refs = new Uint16Array(rgb.length / 3);
  for (let i = 0; i < rgb.length; i += 3) {
    const r = rgb[i], g = rgb[i + 1], b = rgb[i + 2];
    const key = (r << 16 | g << 8 | b) & mask;
    let bin = bins.get(key);
    if (!bin) {
      if (mask === 0xffffff && bins.size === 256) return histogram(rgb, 0xf8f8f8);
      bin = { id: bins.size, count: 0, sum: [0, 0, 0] };
      bins.set(key, bin);
    }
    bin.count++;
    bin.sum[0] += r;
    bin.sum[1] += g;
    bin.sum[2] += b;
    refs[i / 3] = bin.id;
  }
  return { bins: [...bins.values()], refs };
}

// Measure the total squared error per channel to find the best split.
function colorBox(bins) {
  const sum = [0, 0, 0], squares = [0, 0, 0];
  let count = 0;
  for (const bin of bins) {
    count += bin.count;
    for (let c = 0; c < 3; c++) {
      sum[c] += bin.sum[c];
      squares[c] += bin.sum[c] ** 2 / bin.count;
    }
  }
  const mean = sum.map(value => value / count);
  const errors = squares.map((value, c) => value - sum[c] * mean[c]);
  const score = Math.max(...errors);
  return { bins, mean, score, axis: errors.indexOf(score) };
}

// Split where the total error in one channel is largest. Large flat
// backgrounds need only one register.
function indexed(rgb) {
  const { bins, refs } = histogram(rgb);
  const boxes = [colorBox(bins)];
  while (boxes.length < Math.min(256, bins.length)) {
    let next = 0;
    for (let i = 1; i < boxes.length; i++)
      if (boxes[i].score > boxes[next].score) next = i;
    const { bins: members, mean, axis } = boxes[next];
    const low = [], high = [];
    for (const bin of members) {
      const side = bin.sum[axis] < mean[axis] * bin.count ? low : high;
      side.push(bin);
    }
    boxes[next] = colorBox(low);
    boxes.push(colorBox(high));
  }
  const slots = new Uint8Array(bins.length);
  const palette = new Map();
  for (const { bins: group, mean } of boxes) {
    // Prefer the same register for common colors between frames. Only the
    // index is based on the old cube, never the painted RGB values.
    let slot = mean.reduce((n, channel) => n * 6 + Math.round(channel / 51), 0);
    while (palette.has(slot)) slot = (slot + 1) % 256;
    palette.set(slot, mean.map(channel => Math.round(channel * 100 / 255)));
    for (const bin of group) slots[bin.id] = slot;
  }
  for (let i = 0; i < refs.length; i++) refs[i] = slots[refs[i]];
  return { palette, refs };
}

function sixel(pixels) {
  const w = pixels.readUInt16BE(0), h = pixels.readUInt16BE(2);
  const { palette, refs } = indexed(pixels.subarray(4));
  const result = [];
  for (const [slot, [r, g, b]] of palette)
    result.push('#' + slot + ';2;' + r + ';' + g + ';' + b);

  // A SIXEL character paints six vertical pixels. Reuse one band's masks
  // and omit empty planes and trailing blanks on each carriage return.
  const masks = new Uint8Array(w * 256), ends = new Uint16Array(256);
  for (let y = 0; y < h; y += 6) {
    masks.fill(0);
    ends.fill(0);
    if (y) result.push('-');
    for (let dy = 0; dy < 6 && y + dy < h; dy++) {
      const row = (y + dy) * w;
      for (let x = 0; x < w; x++) {
        const slot = refs[row + x];
        masks[slot * w + x] |= 1 << dy;
        ends[slot] = Math.max(ends[slot], x + 1);
      }
    }
    for (const slot of palette.keys()) {
      if (!ends[slot]) continue;
      let plane = '$#' + slot;
      const end = slot * w + ends[slot];
      for (let i = slot * w; i < end;) {
        const start = i, mask = masks[i++];
        while (i < end && masks[i] === mask) i++;
        const n = i - start, symbol = String.fromCharCode(63 + mask);
        plane += n > 3 ? '!' + n + symbol : symbol.repeat(n);
      }
      result.push(plane);
    }
  }
  const data = result.join('');
  if (data.length > 8 * 1024 * 1024) throw new Error('Image too large');
  return Buffer.concat([pixels.subarray(0, 4), Buffer.from(data, 'ascii')]);
}

try {
  if (process.argv[2] === '--annotate') {
    process.stdout.write(annotate(decode(fs.readFileSync(0)), JSON.parse(process.argv[3])));
    return;
  }
  const [w, h, zoom, x, y] = process.argv.slice(2).map(Number);
  if (
    !Number.isInteger(w) || !Number.isInteger(h) || w < 1 || h < 1 || w > 1200 || h > 900 ||
    !(zoom >= 1 && zoom <= 8 && x >= 0 && x <= 1 && y >= 0 && y <= 1)
  ) throw new Error('Invalid target dimensions');
  const pixels = scale(decode(fs.readFileSync(0)), w, h, zoom, x, y);
  process.stdout.write(process.argv[7] === '--sixel' ? sixel(pixels) : pixels);
} catch {
  process.exitCode = 1;
}
