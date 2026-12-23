// Use the same Basis Universal transcoder as the player to recover source paint.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';

const basisDir = new URL('../vendor/examples/jsm/libs/basis/', import.meta.url);
const wrapper = { exports: {} };
const source = readFileSync(new URL('basis_transcoder.js', basisDir), 'utf8');
new Function('module', 'exports', 'require', '__dirname', source)(wrapper, wrapper.exports, createRequire(import.meta.url), '');
const basis = await wrapper.exports({ wasmBinary: readFileSync(new URL('basis_transcoder.wasm', basisDir)) });
basis.initializeBasis();

const file = new basis.KTX2File(new Uint8Array(readFileSync(process.argv[2])));
try {
  if (!file.isValid() || !file.startTranscoding()) throw Error('Invalid Basis texture');
  const rgba32 = 13;
  const result = new Uint8Array(file.getImageTranscodedSizeInBytes(0, 0, 0, rgba32));
  if (!file.transcodeImage(result, 0, 0, 0, rgba32, 0, -1, -1)) throw Error('Basis transcoding failed');
  process.stdout.write(result);
} finally {
  file.close();
  file.delete();
}
