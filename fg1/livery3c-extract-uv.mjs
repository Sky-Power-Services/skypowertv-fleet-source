import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { MeshoptDecoder } from '../vendor/examples/jsm/libs/meshopt_decoder.module.js';

await MeshoptDecoder.ready;

const webNextDir = fileURLToPath(new URL('..', import.meta.url));
const fleetDir = path.join(webNextDir, 'models', 'fleet');

const COMP_INFO = {
  5120: { size: 1, max: 127 },
  5121: { size: 1, max: 255 },
  5122: { size: 2, max: 32767 },
  5123: { size: 2, max: 65535 },
  5125: { size: 4, max: 4294967295 },
  5126: { size: 4, max: 1 },
};
const TYPE_COUNT = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT4: 16 };

function mat4Identity() {
  return [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1];
}
function mat4Mul(a, b) {
  const out = new Array(16).fill(0);
  for (let col = 0; col < 4; col++) {
    for (let row = 0; row < 4; row++) {
      let s = 0;
      for (let k = 0; k < 4; k++) s += a[k * 4 + row] * b[col * 4 + k];
      out[col * 4 + row] = s;
    }
  }
  return out;
}
function mat4FromTRS(t = [0,0,0], r = [0,0,0,1], s = [1,1,1]) {
  const [x, y, z, w] = r;
  const x2 = x + x, y2 = y + y, z2 = z + z;
  const xx = x * x2, xy = x * y2, xz = x * z2;
  const yy = y * y2, yz = y * z2, zz = z * z2;
  const wx = w * x2, wy = w * y2, wz = w * z2;
  const [sx, sy, sz] = s;
  return [
    (1 - (yy + zz)) * sx, (xy + wz) * sx, (xz - wy) * sx, 0,
    (xy - wz) * sy, (1 - (xx + zz)) * sy, (yz + wx) * sy, 0,
    (xz + wy) * sz, (yz - wx) * sz, (1 - (xx + yy)) * sz, 0,
    t[0], t[1], t[2], 1,
  ];
}
function transformPoint(m, p) {
  const x = p[0], y = p[1], z = p[2];
  return [
    m[0]*x + m[4]*y + m[8]*z + m[12],
    m[1]*x + m[5]*y + m[9]*z + m[13],
    m[2]*x + m[6]*y + m[10]*z + m[14],
  ];
}

function decodeBufferView(gltf, buffers, bvIdx) {
  const bv = gltf.bufferViews[bvIdx];
  const ext = bv.extensions?.EXT_meshopt_compression;
  if (ext) {
    const srcBuf = buffers[ext.buffer];
    const src = new Uint8Array(srcBuf.buffer, srcBuf.byteOffset + (ext.byteOffset || 0), ext.byteLength);
    const dst = new Uint8Array(ext.count * ext.byteStride);
    MeshoptDecoder.decodeGltfBuffer(dst, ext.count, ext.byteStride, src, ext.mode, ext.filter || 'NONE');
    return dst;
  }
  const srcBuf = buffers[bv.buffer];
  return new Uint8Array(srcBuf.buffer, srcBuf.byteOffset + (bv.byteOffset || 0), bv.byteLength);
}

function readAccessor(gltf, decodedBVs, accIdx) {
  const acc = gltf.accessors[accIdx];
  const bv = gltf.bufferViews[acc.bufferView];
  const raw = decodedBVs[acc.bufferView];
  const info = COMP_INFO[acc.componentType];
  const nComp = TYPE_COUNT[acc.type];
  const stride = bv.byteStride || (info.size * nComp);
  const baseOff = acc.byteOffset || 0;
  const dv = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
  const out = new Float32Array(acc.count * nComp);
  for (let i = 0; i < acc.count; i++) {
    const off = baseOff + i * stride;
    for (let c = 0; c < nComp; c++) {
      const o = off + c * info.size;
      let v;
      switch (acc.componentType) {
        case 5120: v = dv.getInt8(o); break;
        case 5121: v = dv.getUint8(o); break;
        case 5122: v = dv.getInt16(o, true); break;
        case 5123: v = dv.getUint16(o, true); break;
        case 5125: v = dv.getUint32(o, true); break;
        case 5126: v = dv.getFloat32(o, true); break;
      }
      if (acc.normalized && acc.componentType !== 5126) v = Math.max(-1, v / info.max);
      out[i * nComp + c] = v;
    }
  }
  return out;
}

function getTexTransform(mat) {
  const xf = mat?.pbrMetallicRoughness?.baseColorTexture?.extensions?.KHR_texture_transform;
  return {
    offset: xf?.offset || [0, 0],
    scale: xf?.scale || [1, 1],
    rotation: xf?.rotation || 0,
  };
}
function applyTexTransform(u, v, xf) {
  const s = Math.sin(xf.rotation), c = Math.cos(xf.rotation);
  // Match GLTFLoader's Texture.matrix, including non-uniform scale.
  return [(u * c + v * s) * xf.scale[0] + xf.offset[0],
    (-u * s + v * c) * xf.scale[1] + xf.offset[1]];
}

export function extractGltfGeometry(relGltfPath) {
  const fullGltf = path.resolve(fleetDir, relGltfPath);
  const gltf = JSON.parse(fs.readFileSync(fullGltf, 'utf8'));
  const dir = path.dirname(fullGltf);
  const buffers = (gltf.buffers || []).map(({ uri }) => {
    if (uri?.startsWith('data:application/octet-stream;base64,')) return Buffer.from(uri.split(',')[1], 'base64');
    return uri ? fs.readFileSync(path.resolve(dir, uri)) : null;
  });
  const decodedBVs = (gltf.bufferViews || []).map((_, i) => decodeBufferView(gltf, buffers, i));

  const nodes = gltf.nodes || [];
  const worldMats = new Array(nodes.length);
  function visit(ni, parentMat) {
    const n = nodes[ni];
    const local = n.matrix ? n.matrix : mat4FromTRS(n.translation, n.rotation, n.scale);
    const wm = mat4Mul(parentMat, local);
    worldMats[ni] = wm;
    for (const ci of n.children || []) visit(ci, wm);
  }
  const scene = gltf.scenes[gltf.scene || 0];
  for (const rootNi of scene.nodes || []) visit(rootNi, mat4Identity());

  const matInfo = (gltf.materials || []).map((m, mi) => {
    const bct = m.pbrMetallicRoughness?.baseColorTexture;
    const tex = bct ? gltf.textures[bct.index] : null;
    const imgIdx = tex ? (tex.source ?? tex.extensions?.KHR_texture_basisu?.source ?? null) : null;
    return {
      index: mi,
      name: m.name || `mat_${mi}`,
      imgIdx,
      imgUri: imgIdx != null ? gltf.images[imgIdx]?.uri : null,
      texCoord: bct?.extensions?.KHR_texture_transform?.texCoord ?? bct?.texCoord ?? 0,
      texTransform: getTexTransform(m),
    };
  });

  const primitives = [];
  for (let ni = 0; ni < nodes.length; ni++) {
    const n = nodes[ni];
    if (n.mesh === undefined || !worldMats[ni]) continue;
    const mesh = gltf.meshes[n.mesh];
    const wm = worldMats[ni];
    for (let pi = 0; pi < mesh.primitives.length; pi++) {
      const prim = mesh.primitives[pi];
      if (prim.attributes.POSITION === undefined) continue;
      const posArr = readAccessor(gltf, decodedBVs, prim.attributes.POSITION);
      const idxArr = prim.indices !== undefined ? readAccessor(gltf, decodedBVs, prim.indices) : null;
      const mi = prim.material ?? -1;
      const uvAccessor = prim.attributes[`TEXCOORD_${matInfo[mi]?.texCoord ?? 0}`];
      const uvArr = uvAccessor === undefined ? null : readAccessor(gltf, decodedBVs, uvAccessor);
      const xf = mi >= 0 ? matInfo[mi].texTransform : { offset: [0,0], scale: [1,1], rotation: 0 };

      const vCount = posArr.length / 3;
      const wp = new Float32Array(vCount * 3);
      for (let i = 0; i < vCount; i++) {
        const p = transformPoint(wm, [posArr[i*3], posArr[i*3+1], posArr[i*3+2]]);
        wp[i*3] = p[0]; wp[i*3+1] = p[1]; wp[i*3+2] = p[2];
      }
      let uvOut = null;
      if (uvArr) {
        uvOut = new Float32Array(vCount * 2);
        for (let i = 0; i < vCount; i++) {
          const [u, v] = applyTexTransform(uvArr[i*2], uvArr[i*2+1], xf);
          uvOut[i*2] = u; uvOut[i*2+1] = v;
        }
      }
      const triCount = idxArr ? idxArr.length / 3 : vCount / 3;
      const tris = [];
      for (let t = 0; t < triCount; t++) {
        const i0 = idxArr ? idxArr[t*3] : t*3;
        const i1 = idxArr ? idxArr[t*3+1] : t*3+1;
        const i2 = idxArr ? idxArr[t*3+2] : t*3+2;
        tris.push([
          [wp[i0*3], wp[i0*3+1], wp[i0*3+2]],
          [wp[i1*3], wp[i1*3+1], wp[i1*3+2]],
          [wp[i2*3], wp[i2*3+1], wp[i2*3+2]],
          uvOut ? [uvOut[i0*2], uvOut[i0*2+1]] : null,
          uvOut ? [uvOut[i1*2], uvOut[i1*2+1]] : null,
          uvOut ? [uvOut[i2*2], uvOut[i2*2+1]] : null,
        ]);
      }
      primitives.push({
        nodeName: n.name || `node_${ni}`,
        matIdx: mi,
        matName: mi >= 0 ? matInfo[mi].name : 'none',
        imgIdx: mi >= 0 ? matInfo[mi].imgIdx : null,
        imgUri: mi >= 0 ? matInfo[mi].imgUri : null,
        tris,
      });
    }
  }
  return { dims: gltf.extras?.livesfo?.dims || null, materials: matInfo, primitives };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  let outDir = '';
  const items = [];
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--out') outDir = args[++i];
    else items.push(args[i]);
  }
  if (!outDir || !items.length) {
    console.error('Usage: node livery3c-extract-uv.mjs --out <dir> <id>=<relGltf> ...');
    process.exit(1);
  }
  fs.mkdirSync(outDir, { recursive: true });
  for (const spec of items) {
    const [id, rel] = spec.split('=');
    const data = extractGltfGeometry(rel);
    fs.writeFileSync(path.join(outDir, `${id}.json`), JSON.stringify(data));
    console.log(`Extracted ${id} from ${rel} (${data.primitives.length} primitives)`);
  }
}
