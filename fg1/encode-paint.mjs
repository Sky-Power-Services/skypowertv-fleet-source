// Compress PNG paint atlases to mipmapped KTX2, like the other library liveries.
// Packages (outside the repo): ktx2-encoder@0.6.0 pngjs@7.0.0, found from PAINT_ENCODER_DIR.
// Usage: node dev/encode-paint.mjs <in.png> <out.ktx2> <size> [...]
import { readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const packages = process.env.PAINT_ENCODER_DIR || process.cwd();
const require = createRequire(join(packages, 'package.json'));
const { encodeToKTX2 } = await import(pathToFileURL(join(packages, 'node_modules/ktx2-encoder/dist/node/index.js')));
const { PNG } = require('pngjs');

const args = process.argv.slice(2);
for (let i = 0; i < args.length; i += 3) {
  const input = readFileSync(args[i]), size = Number(args[i + 2]);
  const image = PNG.sync.read(input), step = image.width / size;
  if (image.width !== image.height || !Number.isInteger(step)) throw Error(`${args[i]}: ${image.width}x${image.height} cannot become ${size}`);
  const data = Buffer.alloc(size * size * 4, 255);
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) for (let c = 0; c < 3; c++) {
    let sum = 0;
    for (let j = 0; j < step; j++) for (let k = 0; k < step; k++) sum += image.data[((y * step + j) * image.width + x * step + k) * 4 + c];
    data[(y * size + x) * 4 + c] = Math.round(sum / step / step);
  }
  const bytes = await encodeToKTX2(input, { isUASTC: false, generateMipmap: true, qualityLevel: 200,
    imageDecoder: async () => ({ data, width: size, height: size }) });
  writeFileSync(args[i + 1], bytes);
}
