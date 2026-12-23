// Optional tooling, from web-next: npm install --no-save --package-lock=false
// @xmldom/xmldom@0.9.12 meshoptimizer@0.25.0 ktx2-encoder@0.6.0 pngjs@7.0.0
import { PNG } from 'pngjs';
import { createHash } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { MeshoptSimplifier as simplify } from 'meshoptimizer';
import { encodeToKTX2 } from 'ktx2-encoder';
import * as T from '../vendor/build/three.module.js';
import { exterior } from './fg-model.mjs';

// Legacy SGI RLE RGB(A) stores planes separately, bottom row first.
function decode(input) {
  const sgi = input.readUInt16BE(0) === 474;
  const width = sgi ? input.readUInt16BE(6) : input.readUInt32BE(16);
  const height = sgi ? input.readUInt16BE(8) : input.readUInt32BE(20);
  if (!width || !height || width * height > 16777216) throw Error('Bad texture dimensions');
  if (!sgi) return PNG.sync.read(input);
  const channels = input.readUInt16BE(10);
  if (input[2] !== 1 || input[3] !== 1 || ![3, 4].includes(channels)) throw Error('Unsupported SGI');
  const data = Buffer.alloc(width * height * 4, 255);
  for (let row = 0; row < height * channels; row++) {
    let at = input.readUInt32BE(512 + row * 4), x = 0;
    const start = (height - 1 - row % height) * width * 4 + Math.floor(row / height);
    while (x < width) {
      const code = input.readUInt8(at++), count = code & 127;
      if (!count || x + count > width) throw Error('Bad SGI run');
      for (let i = 0; i < count; i++) data[start + 4 * x++] = input.readUInt8(at + (code & 128 ? i : 0));
      at += code & 128 ? count : 1;
    }
  }
  return { data, width, height };
}

async function encode(input, size) {
  const image = decode(input), scale = Math.max(1, image.width / size, image.height / size);
  const aligned = n => Math.max(4, 4 * Math.round(n / scale / 4));
  const width = aligned(image.width), height = aligned(image.height);
  const data = Buffer.alloc(width * height * 4, 255);
  const sx = image.width / width, sy = image.height / height;
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
    for (let c = 0; c < 3; c++) {
      let sum = 0, count = 0;
      for (let j = Math.floor(y * sy); j < (y + 1) * sy; j++) {
        for (let i = Math.floor(x * sx); i < (x + 1) * sx; i++) {
          sum += image.data[(j * image.width + i) * 4 + c];
          count++;
        }
      }
      data[(y * width + x) * 4 + c] = Math.round(sum / count);
    }
  }
  return encodeToKTX2(input, { isUASTC: false, generateMipmap: true, qualityLevel: 200,
    imageDecoder: async () => ({ data, width, height }) });
}

function geometry(parts, spec) {
  const groups = new Map(), bounds = new T.Box3();
  let total = 0;
  for (const { name, texture, vertices, faces, materials } of parts) {
    for (const { material, refs } of faces) {
      const prop = spec.airframe && /prop|spinner|rotor|blade/i.test(name);
      const { rgb, opacity } = materials[material], color = spec.white ? [1, 1, 1, opacity] : [...rgb, opacity], key = JSON.stringify([texture, color, prop && name]);
      if (!groups.has(key)) groups.set(key, { texture: spec.white ? null : texture, prop, name, color, pos: [], uv: [], indices: [], ids: new Map() });
      const g = groups.get(key);
      const face = refs.map(([index, u, v]) => {
        const p = vertices[index], id = [...p, u, v].join(',');
        if (!g.ids.has(id)) {
          if (![...p, u, v].every(Number.isFinite)) throw Error('Invalid geometry');
          bounds.expandByPoint(new T.Vector3(...p));
          g.ids.set(id, g.pos.length / 3);
          g.pos.push(...p);
          g.uv.push(u, 1 - v);
        }
        return g.ids.get(id);
      });
      for (let i = 2; i < face.length; i++) {
        g.indices.push(face[0], face[i - 1], face[i]);
        total++;
      }
    }
  }
  const { x: span, y: H, z: L } = bounds.getSize(new T.Vector3());
  if (!(L && span && H && total)) throw Error('Empty exterior');
  for (const g of groups.values()) {
    for (let i = 0; i < g.pos.length; i += 3) {
      g.pos[i + 1] -= bounds.min.y;
      g.pos[i + 2] -= bounds.min.z;
    }
    g.ids.clear();
  }
  const dims = { span, H, L }, front = new T.Box3(), main = new T.Box3();
  for (const { pos } of groups.values()) {
    for (let i = 0; i < pos.length; i += 3) {
      if (pos[i + 1] > 0.08) continue;
      const point = new T.Vector3().fromArray(pos, i);
      (Math.abs(point.x) < span * 0.04 ? front : main).expandByPoint(point);
    }
  }
  if (!front.isEmpty() && !main.isEmpty()) {
    dims.noseZ = front.getCenter(new T.Vector3()).z;
    dims.mainZ = main.getCenter(new T.Vector3()).z;
    dims.track = main.max.x - main.min.x;
  }
  return { groups: [...groups.values()], dims, total };
}

function lodMesh(group, ratio) {
  const pos = Float32Array.from(group.pos), uv = Float32Array.from(group.uv);
  let indices = Uint32Array.from(group.indices);
  if (ratio < 1 && indices.length > 12) {
    const target = Math.max(3, Math.floor(indices.length * ratio / 3) * 3);
    [indices] = simplify.simplifyWithAttributes(indices, pos, 3, uv, 2, [0.2, 0.2], null, target, 0.05);
  }
  const [remap, count] = simplify.compactMesh(indices);
  const mesh = new T.BufferGeometry();
  for (const [name, values, stride] of [['position', pos, 3], ['uv', uv, 2]]) {
    const packed = new Float32Array(stride * count);
    remap.forEach((to, from) => {
      if (to < count) packed.set(values.subarray(from * stride, (from + 1) * stride), to * stride);
    });
    mesh.setAttribute(name, new T.BufferAttribute(packed, stride));
  }
  mesh.setIndex(new T.BufferAttribute(indices, 1));
  mesh.computeVertexNormals();
  return mesh;
}

export async function convert(read, out, spec) {
  const { asset, repo, rev, licence, label } = spec;
  if (!asset || !/^[a-z0-9][a-z0-9-]*$/.test(asset) || !repo || !rev || /unknown/i.test(repo + rev) ||
      !/^GPL-[23]\.0-(only|or-later)$/.test(licence)) throw Error('Invalid asset or provenance');
  const sources = new Set(spec.evidence);
  const load = file => { sources.add(file); return read(file); };
  const { parts, authors } = await exterior(load, spec);
  const { groups, dims, total } = geometry(parts, spec);
  if (spec.airframe) for (const path of new Set(parts.map(p => p.texture).filter(Boolean))) decode(await load(path));
  const textures = [...new Set(groups.map(g => g.texture).filter(Boolean))];
  textures.forEach(path => sources.add(path));
  if (spec.audit) authors.push(...await spec.audit(sources, textures));
  authors.push(...(spec.authors ?? []));
  if (!authors.length || authors.some(a => !a?.trim() || /unknown/i.test(a))) throw Error('Missing attribution');
  let layout, reference;
  if (spec.shared) {
    const digest = createHash('sha256').update(JSON.stringify(dims));
    for (const group of groups) {
      digest.update(JSON.stringify([textures.indexOf(group.texture), group.color]));
      for (const values of [group.pos, group.uv, group.indices]) digest.update(JSON.stringify(values)).update('\n');
    }
    layout = digest.digest('hex');
    reference = spec.shared[layout];
  }
  const meta = { v: 1, airframe: spec.type, label, dims, motions: [], lights: [] };
  const dir = join(out, licence, asset), outputs = [];
  await mkdir(join(out, licence), { recursive: true });
  await mkdir(dir);
  async function save(file, data) {
    await writeFile(join(dir, file), data, { flag: 'wx' });
    outputs.push({ file, bytes: Buffer.byteLength(data) });
  }
  await simplify.ready;
  for (const lod of reference ? [] : [0, 1]) {
    const name = asset + '-lod' + lod, size = lod ? 512 : 1024, limit = spec.airframe ? (lod ? 15000 : 60000) : (lod ? 5000 : 30000);
    const primitives = [], chunks = [], extension = 'KHR_texture_basisu';
    const json = {
      asset: { version: '2.0', copyright: authors.join(', ') + ' ' + licence + ' (see credits.json)' },
      extras: { livesfo: meta }, scene: 0, scenes: [{ nodes: [0] }], nodes: [{ mesh: 0, name: asset }],
      meshes: [{ primitives }], materials: [], accessors: [], bufferViews: [],
    };
    if (textures.length) {
      json.extensionsUsed = json.extensionsRequired = [extension];
      json.images = textures.map((_, i) => ({ uri: './paint' + i + '.' + size + '.ktx2' }));
      json.textures = textures.map((_, source) => ({ extensions: { [extension]: { source } } }));
    }
    let bytes = 0, triangles = 0;
    function accessor({ array, count, itemSize }, min, max) {
      const target = itemSize === 1 ? 34963 : 34962;
      const bufferView = json.bufferViews.push({ buffer: 0, byteOffset: bytes, byteLength: array.byteLength, target }) - 1;
      chunks.push(Buffer.from(array.buffer, array.byteOffset, array.byteLength));
      bytes += array.byteLength;
      return json.accessors.push({ bufferView, componentType: itemSize === 1 ? 5125 : 5126,
        type: itemSize === 1 ? 'SCALAR' : 'VEC' + itemSize, count, min, max }) - 1;
    }
    const ratio = spec.airframe ? Math.min(1, (lod ? 14000 : 57000) / total, lod ? 0.25 : 1) : lod ? Math.min(0.65, 4000 / total) : Math.min(1, 27000 / total);
    for (const group of groups) {
      const mesh = lodMesh(group, group.prop ? 1 : ratio);
      mesh.computeBoundingBox();
      const { min, max } = mesh.boundingBox, { position, normal, uv } = mesh.attributes;
      const attributes = { POSITION: accessor(position, min.toArray(), max.toArray()), NORMAL: accessor(normal) };
      const pbr = { metallicFactor: 0, roughnessFactor: 0.55, baseColorFactor: group.color };
      if (group.texture) {
        attributes.TEXCOORD_0 = accessor(uv);
        pbr.baseColorTexture = { index: textures.indexOf(group.texture) };
      }
      const alphaMode = group.color[3] < 1 ? 'BLEND' : 'OPAQUE';
      const name = spec.shared ? 'paint-' + json.materials.length : undefined;
      const material = json.materials.push({ name, doubleSided: true, alphaMode, pbrMetallicRoughness: pbr }) - 1;
      const primitive = { material, attributes, indices: accessor(mesh.index) };
      if (group.prop) {
        const index = json.meshes.push({ primitives: [primitive] }) - 1;
        json.scenes[0].nodes.push(json.nodes.length);
        json.nodes.push({ mesh: index, name: group.name, extras: { propeller: true } });
      } else primitives.push(primitive);
      triangles += mesh.index.count / 3;
      mesh.dispose();
    }
    if (!triangles || triangles > limit) throw Error('LOD budget missed: ' + triangles);
    json.buffers = [{ uri: name + '.bin', byteLength: bytes }];
    await save(name + '.bin', Buffer.concat(chunks));
    await save(name + '.gltf', JSON.stringify(json));
    outputs.at(-1).triangles = triangles;
  }
  for (const [i, path] of textures.entries()) {
    if (reference?.textures[i] === path) continue;
    const input = await load(path);
    for (const size of [1024, 512]) await save('paint' + i + '.' + size + '.ktx2', await encode(input, size));
  }
  const row = { asset, label, repo, rev, licence, authors: [...new Set(authors)], sources: [...sources], outputs };
  if (layout) {
    const materials = groups.map(g => textures.indexOf(g.texture));
    row.shared = { layout, textures, materials, dims };
  }
  await writeFile(join(dir, 'credits.json'), JSON.stringify([row], null, 2) + '\n', { flag: 'wx' });
  return row;
}
