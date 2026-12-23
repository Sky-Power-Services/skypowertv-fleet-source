import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { copyFile, mkdir, readFile, readdir, stat, writeFile } from 'node:fs/promises';
import { dirname, join, resolve, relative, isAbsolute } from 'node:path';
import { fileURLToPath } from 'node:url';

async function json(file) {
  if ((await stat(file)).size > 32 * 1024 ** 2) throw Error('JSON exceeds 32 MiB');
  return JSON.parse(await readFile(file, 'utf8'));
}
function pathIn(root, path) {
  if (typeof path !== 'string' || !/^[\w./ -]+$/.test(path) || path.split('/').some(p => !p || p === '.' || p === '..'))
    throw Error('Unsafe model path');
  return join(root, path);
}
async function pin(file) {
  const size = (await stat(file)).size;
  if (size > 1024 ** 3) throw Error('Asset exceeds 1 GiB');
  const digest = createHash('sha256');
  for await (const chunk of createReadStream(file)) digest.update(chunk);
  return { size, sha256: digest.digest('hex') };
}
async function* files(root, prefix = '') {
  for (const entry of await readdir(join(root, prefix), { withFileTypes: true })) {
    const path = prefix + entry.name;
    if (entry.isSymbolicLink()) throw Error('Symlink in batch assets');
    if (entry.isDirectory()) yield* files(root, path + '/');
    else if (entry.isFile()) yield path;
  }
}
// Produces an upload overlay, including merged metadata; never changes the source store.
export async function importBatch({ batch, store, manifest, output }) {
  for (const source of [batch, store]) {
    const rel = relative(resolve(source), resolve(output));
    if (!rel || (!isAbsolute(rel) && rel !== '..' && !rel.startsWith('..' + (process.platform === 'win32' ? '\\' : '/'))))
      throw Error('Output must be separate from batch and store');
  }
  const fleet = await json(join(store, 'index.json'));
  if (![1, 2].includes(fleet.version)) throw Error('Unsupported fleet version');
  fleet.version = 2;
  fleet.bases ??= {};
  fleet.types ??= {};
  const credits = await json(join(store, 'credits.json'));
  const inventory = await json(manifest);
  const pins = new Map(inventory.files.map(row => [row.path, row]));
  const rows = (await json(join(batch, 'manifest.json'))).items.filter(row => row.status === 'done');
  const dest = join(output, 'models/fleet');
  await mkdir(dest, { recursive: true });
  async function record(path) {
    const key = 'web-next/models/fleet/' + path;
    pins.set(key, { path: key, ...await pin(pathIn(dest, path)) });
  }
  async function save(path, data) {
    const file = pathIn(dest, path);
    await mkdir(dirname(file), { recursive: true });
    await writeFile(file, JSON.stringify(data, null, 2) + '\n');
    await record(path);
  }
  for (const row of rows) {
    if (!/^fg-[a-zA-Z0-9-]+$/.test(row.id) || !/^GPL-[23]\.0-(only|or-later)$/.test(row.licence))
      throw Error('Invalid batch identity or non-GPL licence');
    if (fleet.assets[row.id] && JSON.stringify(fleet.assets[row.id]) !== JSON.stringify(row.entry))
      throw Error('Conflicting fleet asset: ' + row.id);
    if (row.base && fleet.bases[row.id] && JSON.stringify(fleet.bases[row.id]) !== JSON.stringify(row.base))
      throw Error('Conflicting fleet base: ' + row.id);
    const source = pathIn(batch, 'assets/' + row.id);
    const raw = await json(pathIn(batch, row.credits));
    if (raw.length !== 1 || raw[0].asset !== row.id || raw[0].licence !== row.licence || !raw[0].authors?.length)
      throw Error('Missing or inconsistent GPL attribution');
    for await (const file of files(source)) {
      const path = 'assets/' + row.id + '/' + file, target = pathIn(dest, path);
      await mkdir(dirname(target), { recursive: true });
      const sourcePin = await pin(pathIn(source, file));
      const existing = await pin(target).catch(error => { if (error.code !== 'ENOENT') throw error; });
      if (existing && existing.sha256 !== sourcePin.sha256) throw Error('Conflicting output asset: ' + path);
      if (!existing) await copyFile(pathIn(source, file), target);
      await record(path);
    }
    await save('credits/' + row.id + '.json', raw);
    const credit = raw[0];
    const adapted = { ...credit, upstream: { copyright: credit.authors.join(', '), licences: [credit.licence],
      sources: [{ repo: credit.repo, url: credit.repo, rev: credit.rev, licence: credit.licence,
        evidence: 'Per-livery source inventory: models/fleet/credits/' + row.id + '.json' }] },
      livery: { livery: row.entry.label, licence: credit.licence, from: credit.authors.join(', ') } };
    const previous = credits.findIndex(item => item.asset === row.id);
    if (previous < 0) credits.push(adapted); else credits[previous] = adapted;
    fleet.assets[row.id] = row.entry;
    const type = fleet.types[row.entry.type] ??= { span_m: row.entry.span_m, length_m: row.entry.length_m, liveries: {} };
    type.liveries ??= {};
    if (row.entry.airline) type.liveries[row.entry.airline] ??= row.id;
    else if (row.airframe && row.white) {
      if (row.licence !== 'GPL-2.0-or-later') throw Error('Airframe requires GPL-2.0-or-later');
      type.white = row.id;
      type.family = row.entry.family;
    } else if (row.airframe) type.liveries['fg-default'] = row.id;
    else type.white ??= row.id;
    if (row.base) fleet.bases[row.id] = row.base;
  }
  for (const row of rows) {
    if (!fleet.bases[row.entry.base]) throw Error('Missing shared base: ' + row.entry.base);
    for (const path of [fleet.bases[row.entry.base].file, fleet.bases[row.entry.base].lodFile,
      ...Object.values(row.entry.textures || {}), ...Object.values(row.entry.lodTextures || {})].filter(Boolean)) {
      const local = pathIn(dest, path);
      await stat(local).catch(async error => { if (error.code !== 'ENOENT') throw error; await stat(pathIn(store, path)); });
    }
  }
  await save('index.json', fleet);
  await save('credits.json', credits);
  await writeFile(join(output, 'models-manifest.json'), JSON.stringify({ ...inventory, files: [...pins.values()].sort((a,b) => a.path.localeCompare(b.path)) }, null, 2) + '\n');
  return { imported: rows.length, assets: Object.keys(fleet.assets).length, output };
}
if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [batch, output] = process.argv.slice(2);
  if (!batch || !output) throw Error('Usage: node tools/liveries/import-batch.mjs BATCH_OUT UPLOAD_OUT');
  console.log(JSON.stringify(await importBatch({ batch, output,
    store: fileURLToPath(new URL('../../web-next/models/fleet/', import.meta.url)),
    manifest: fileURLToPath(new URL('../../models-manifest.json', import.meta.url)) })));
  console.log('Upload command: not found in repository; maintainer must supply the existing transport and destination.');
}
