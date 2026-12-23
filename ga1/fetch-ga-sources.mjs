// Fetch only the pinned, hashed text sources needed by the GA converter.
import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream } from 'node:fs';
import { mkdir, stat, unlink } from 'node:fs/promises';
import { resolve, relative, isAbsolute } from 'node:path';
import { Readable, Transform } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { fileURLToPath } from 'node:url';
import manifest from './ga-sources.json' with { type: 'json' };

const project = fileURLToPath(new URL('../../', import.meta.url));
const destination = resolve(process.argv[2] || '.ga1');
const requested = process.argv.slice(3);
const files = requested.length ? manifest.files.filter(entry => requested.includes(entry.saveAs)) : manifest.files;
if (requested.some(name => !files.some(entry => entry.saveAs === name))) throw Error('Unknown source filename');
const rel = relative(project, destination);
if (rel.startsWith('..') || isAbsolute(rel)) throw Error('Source destination must stay inside this repository');
await mkdir(destination, { recursive: true });
async function hashFile(path) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(path)) hash.update(chunk);
  return hash.digest('hex');
}
for (const entry of files) {
  const path = resolve(destination, entry.saveAs);
  if (await stat(path).then(() => true, () => false)) {
    if (await hashFile(path) !== entry.sha256) throw Error('Existing source differs: ' + entry.saveAs);
    console.log('Verified existing ' + entry.saveAs);
    continue;
  }
  const response = await fetch(entry.url);
  if (!response.ok) throw Error('Source HTTP ' + response.status);
  const hash = createHash('sha256'); let bytes = 0;
  const check = new Transform({ transform(chunk, encoding, done) {
    bytes += chunk.length;
    if (bytes > 10_000_000) { done(Error('Source exceeds 10 MB limit')); return; }
    hash.update(chunk); done(null, chunk);
  } });
  // Exclusive creation never changes an existing file, hard linked or otherwise.
  await pipeline(Readable.fromWeb(response.body), check, createWriteStream(path, { flags: 'wx' }));
  if (hash.digest('hex') !== entry.sha256) {
    // This invocation created the file; do not leave corrupt source as evidence.
    await unlink(path); throw Error('Source SHA256 mismatch: ' + entry.saveAs);
  }
  console.log('Fetched and verified ' + entry.saveAs);
}
