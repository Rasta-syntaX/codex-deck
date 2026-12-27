// Export Deck's 28-unit toolbar mark for the desktop shells. Run with node scripts/build-icons.cjs.
const fs = require("node:fs");
const path = require("node:path");
const { PNG } = require("pngjs");

const directory = path.resolve(__dirname, "../desktop/assets");
const mint = [0xa9, 0xdf, 0xbc];
const panels = [
  // x, y, width, height, corner radius, opacity
  [1, 1, 15, 15, 3, 1],
  [19, 1, 8, 15, 2, 0.62],
  [1, 19, 15, 8, 2, 0.62],
  [19, 19, 8, 8, 2, 0.35],
];

function roundedRect(left, top, right, bottom, radius) {
  return (x, y) => {
    const dx = Math.max(left + radius - x, 0, x - right + radius);
    const dy = Math.max(top + radius - y, 0, y - bottom + radius);
    return Math.max(0, Math.min(1, radius + 0.5 - Math.sqrt(dx * dx + dy * dy)));
  };
}

function icon(size, mac = false) {
  // The Dock leaves a margin around the icon. Snap small panels to device pixels.
  const inset = mac ? Math.round(size * 0.1) : 0;
  const edge = size - 2 * inset;
  const position = n => Math.round(inset + (n + 4) * edge / 36);
  const tile = roundedRect(inset, inset, size - inset, size - inset, edge * 0.225);
  const shapes = panels.map(([x, y, w, h, r, opacity]) => [
    roundedRect(position(x), position(y), position(x + w), position(y + h), r * edge / 36),
    opacity,
  ]);
  const image = new PNG({ width: size, height: size });
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const offset = (y * size + x) * 4;
      const alpha = tile(x + 0.5, y + 0.5);
      let amount = 0;
      for (const [mask, opacity] of shapes) amount += mask(x + 0.5, y + 0.5) * opacity;
      const light = 19 * (1 - (x + y) / (size * 2));
      const graphite = [14 + light, 16 + light, 18 + light];
      for (let c = 0; c < 3; c++) {
        image.data[offset + c] = alpha ? Math.round(graphite[c] * (1 - amount) + mint[c] * amount) : 0;
      }
      image.data[offset + 3] = Math.round(alpha * 255);
    }
  }
  return PNG.sync.write(image);
}

function windows(sizes) {
  const directory = Buffer.alloc(6 + 16 * sizes.length);
  directory.writeUInt16LE(1, 2);
  directory.writeUInt16LE(sizes.length, 4);
  let offset = directory.length;
  const images = sizes.map((size, i) => {
    const data = icon(size);
    const entry = 6 + i * 16;
    directory[entry] = directory[entry + 1] = size === 256 ? 0 : size;
    directory.writeUInt16LE(1, entry + 4);
    directory.writeUInt16LE(32, entry + 6);
    directory.writeUInt32LE(data.length, entry + 8);
    directory.writeUInt32LE(offset, entry + 12);
    offset += data.length;
    return data;
  });
  return Buffer.concat([directory, ...images]);
}

function chunk(type, data) {
  const header = Buffer.alloc(8);
  header.write(type, 0, "ascii");
  header.writeUInt32BE(data.length + 8, 4);
  return Buffer.concat([header, data]);
}

const macSizes = {
  icp4: 16, icp5: 32, ic07: 128, ic08: 256, ic09: 512,
  ic11: 32, ic12: 64, ic13: 256, ic14: 512, ic10: 1024,
};
const entries = Object.entries(macSizes).map(([type, size]) => chunk(type, icon(size, true)));
fs.mkdirSync(directory, { recursive: true });
fs.writeFileSync(path.join(directory, "deck.png"), icon(256));
fs.writeFileSync(path.join(directory, "deck.ico"), windows([16, 20, 24, 28, 32, 40, 48, 56, 64, 96, 128, 256]));
fs.writeFileSync(path.join(directory, "deck.icns"), chunk("icns", Buffer.concat(entries)));
