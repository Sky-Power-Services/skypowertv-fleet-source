import { createHash, hash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { readFile, stat, writeFile } from 'node:fs/promises';
import { dirname, posix, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

function fleetPath(uri, dir = '.') {
  if (typeof uri !== 'string' || !/^[\w./ -]+$/.test(uri) || posix.isAbsolute(uri)) throw Error('Unsupported fleet URI');
  const path = posix.join(dir, uri);
  if (path === '..' || path.startsWith('../')) throw Error('Fleet URI escapes the model directory');
  return path;
}

async function readJson(path) {
  if ((await stat(path)).size > 100 * 1024 ** 2) throw Error('Descriptor exceeds 100 MiB');
  return JSON.parse(await readFile(path, 'utf8'));
}

function textureRefs(object) {
  return Object.entries(object || {}).flatMap(([key, value]) => value && typeof value === 'object'
    ? key.endsWith('Texture') && Number.isInteger(value.index) ? [value.index] : textureRefs(value)
    : []);
}

async function describe(root, file, bufferHashes) {
  const document = await readJson(resolve(root, fleetPath(file)));
  const files = new Set([file]);
  const external = uri => {
    const path = fleetPath(uri, posix.dirname(file));
    files.add(path);
    return path;
  };
  for (const buffer of document.buffers || []) {
    if (buffer.uri?.startsWith('data:')) continue;
    const path = external(buffer.uri);
    if (!bufferHashes.has(path)) {
      const full = resolve(root, path);
      if ((await stat(full)).size > 1024 ** 3) throw Error(`Buffer exceeds 1 GiB: ${path}`);
      const digest = createHash('sha256');
      for await (const chunk of createReadStream(full)) digest.update(chunk);
      bufferHashes.set(path, digest.digest('hex'));
    }
    buffer.uri = bufferHashes.get(path);
  }
  const images = document.images || [], textures = document.textures || [], materials = document.materials || [];
  for (const image of images) if (image.uri && !image.uri.startsWith('data:')) image.uri = external(image.uri);
  const source = index => textures[index]?.extensions?.KHR_texture_basisu?.source ?? textures[index]?.source;
  const locked = new Set(), paint = new Map();
  const used = new Set(document.meshes?.flatMap(mesh => mesh.primitives.map(p => p.material)));
  const names = materials.map(material => material.name);
  for (const [index, material] of materials.entries()) {
    const { pbrMetallicRoughness: pbr, ...other } = material;
    const { baseColorTexture, ...remaining } = pbr || {};
    for (const ref of textureRefs({ ...other, ...remaining })) locked.add(source(ref));
    if (!baseColorTexture) continue;
    const image = source(baseColorTexture.index), name = material.name;
    if (!used.has(index) || !name || names.indexOf(name) !== names.lastIndexOf(name)) locked.add(image);
    else if (images[image]?.uri?.endsWith('.ktx2')) {
      if (!paint.has(image)) paint.set(image, []);
      paint.get(image).push(name);
    }
  }
  const maps = new Map();
  for (const [image, targets] of paint) {
    if (locked.has(image)) continue;
    for (const name of targets) maps.set(name, images[image].uri);
    images[image].uri = '';
  }
  return { file, files, maps, signature: hash('sha256', JSON.stringify(document)) };
}

export async function convertFamily({ indexPath, sourceDir = dirname(indexPath), output, family = 'b738', count }) {
  if (resolve(indexPath) === resolve(output)) throw Error('Write the v2 index to a separate file');
  if (count !== undefined && (!Number.isInteger(count) || count < 2)) throw Error('Count must be at least two');
  const index = await readJson(indexPath);
  if (index.version !== 1) throw Error('Expected a v1 fleet index');
  const groups = new Map(), bufferHashes = new Map(), skipped = [];
  for (const [key, asset] of Object.entries(index.assets)) {
    if (asset.family !== family) continue;
    try {
      const hero = await describe(sourceDir, asset.file, bufferHashes);
      const lod = asset.lodFile && await describe(sourceDir, asset.lodFile, bufferHashes);
      const signature = `${hero.signature}:${lod?.signature || ''}`;
      if (!groups.has(signature)) groups.set(signature, []);
      groups.get(signature).push({ key, asset, hero, lod });
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
      skipped.push(key);
    }
  }
  const compatible = [...groups.values()].sort((a, b) => b.length - a.length)[0] || [];
  const selected = compatible.slice(0, count ?? compatible.length);
  if (selected.length < (count ?? 2)) {
    throw Error(`${family}: ${compatible.length} compatible assets, ${skipped.length} missing descriptors or buffers`);
  }
  const [base] = selected;
  const before = new Set(), after = new Set([...base.hero.files, ...(base.lod?.files || [])]);
  function swaps(model, reference) {
    const changed = [...model.maps].filter(([name, path]) => reference.maps.get(name) !== path);
    for (const [, path] of changed) after.add(path);
    return Object.fromEntries(changed);
  }
  index.version = 2;
  index.bases = { [family]: { file: base.hero.file, ...(base.lod && { lodFile: base.lod.file }) } };
  for (const { key, asset, hero, lod } of selected) {
    for (const path of [...hero.files, ...(lod?.files || [])]) before.add(path);
    const { file, lodFile, sha256, ...metadata } = asset;
    index.assets[key] = { ...metadata, base: family, textures: swaps(hero, base.hero),
      ...(lod && { lodTextures: swaps(lod, base.lod) }) };
  }
  async function bytes(paths) {
    let size = 0;
    for (const path of paths) size += (await stat(resolve(sourceDir, path))).size;
    return size;
  }
  const json = JSON.stringify(index, null, 2) + '\n';
  const beforeBytes = await bytes(before), afterBytes = await bytes(after);
  await writeFile(output, json, { flag: 'wx' });
  return { family, converted: selected.map(({ key }) => key), missing: skipped, beforeBytes, afterBytes,
    savedBytes: beforeBytes - afterBytes, indexBeforeBytes: (await stat(indexPath)).size, indexAfterBytes: Buffer.byteLength(json) };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [family = 'b738', count] = process.argv.slice(2);
  const sourceDir = fileURLToPath(new URL('../../web-next/models/fleet/', import.meta.url));
  try {
    const report = await convertFamily({ family, count: count === undefined ? undefined : Number(count), sourceDir,
      indexPath: resolve(sourceDir, 'index.json'), output: resolve(sourceDir, 'index.v2.json') });
    console.log(JSON.stringify(report, null, 2));
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
