import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { MeshoptDecoder } from '../../web-next/vendor/examples/jsm/libs/meshopt_decoder.module.js';

await MeshoptDecoder.ready;

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const fleetDir = path.join(root, 'web-next/models/fleet');
const outDir = path.join(root, 'tmp-livery1/uv-cache');
fs.mkdirSync(outDir, { recursive: true });

const index = JSON.parse(fs.readFileSync(path.join(fleetDir, 'index.json'), 'utf8'));

export const DONOR_SPECS = {
  CRJ2: { donor: 'crj200-united', paintImages: [0, 4], cabin3d: true },
  CRJ9: { donor: 'crj900-air-canada-express', paintImages: [1, 6, 8], cabin3d: true },
  E75L: { donor: 'e75l-delta', paintImages: [1], cabin3d: true },
  A320: { donor: 'a320-american', paintImages: [3], cabin3d: true },
  A321: { donor: 'a321-american', paintImages: [3], cabin3d: true },
  A20N: { donor: 'a20n-avianca', paintImages: [3, 5], cabin3d: true },
  A21N: { donor: 'a21n-american', paintImages: [3, 5], cabin3d: true },
  A332: { donor: 'a332-hawaiian', paintImages: [2], cabin3d: false },
  A333: { donor: 'a333-fiji-airways', paintImages: [2], cabin3d: false },
  A359: { donor: 'a359-sas-rb', paintImages: [1], cabin3d: true },
  A35K: { donor: 'a35k-philippine-airlines', paintImages: [1], cabin3d: true },
  B737: { donor: 'b737-southwest', paintImages: [2], cabin3d: true },
  B738: { donor: 'b738-alaska', paintImages: [2], cabin3d: true },
  B38M: { donor: 'b38m-alaska', paintImages: [0, 10], cabin3d: false },
  B744: { donor: 'b744f-airzeta', paintImages: [2, 9], cabin3d: true, freighter: true },
  B752: { donor: 'b752-delta', paintImages: [3], cabin3d: true },
  B763: { donor: 'b763f-fedex', paintImages: [2], cabin3d: true, freighter: true },
  B77L: { donor: 'b77f-china-airlines-cargo', paintImages: [0, 5, 6, 8, 10, 11], cabin3d: true, freighter: true },
  B77W: { donor: 'b77w-british-airways', paintImages: [0, 4, 5, 6, 7, 9, 12], cabin3d: true },
  B789: { donor: 'b789-current-virgin-atlantic', paintImages: [0, 1], cabin3d: true },
  B78X: { donor: 'b78x-klm', paintImages: [0], cabin3d: true },
};

const COMP_TYPES = {
  5120: [Int8Array, 'getInt8', 127],
  5121: [Uint8Array, 'getUint8', 255],
  5122: [Int16Array, 'getInt16', 32767],
  5123: [Uint16Array, 'getUint16', 65535],
  5125: [Uint32Array, 'getUint32', 4294967295],
  5126: [Float32Array, 'getFloat32', 1],
};

function matMul(A, B) {
  const C = new Float64Array(16);
  for (let r = 0; r < 4; r++)
    for (let c = 0; c < 4; c++) {
      let s = 0;
      for (let k = 0; k < 4; k++) s += A[k * 4 + r] * B[c * 4 + k];
      C[c * 4 + r] = s;
    }
  return C;
}

function nodeLocalMatrix(node) {
  if (node.matrix) return Float64Array.from(node.matrix);
  const [tx, ty, tz] = node.translation || [0, 0, 0];
  const [qx, qy, qz, qw] = node.rotation || [0, 0, 0, 1];
  const [sx, sy, sz] = node.scale || [1, 1, 1];
  const x2 = qx + qx, y2 = qy + qy, z2 = qz + qz;
  const xx = qx * x2, xy = qx * y2, xz = qx * z2;
  const yy = qy * y2, yz = qy * z2, zz = qz * z2;
  const wx = qw * x2, wy = qw * y2, wz = qw * z2;
  return Float64Array.from([
    (1 - (yy + zz)) * sx, (xy + wz) * sx, (xz - wy) * sx, 0,
    (xy - wz) * sy, (1 - (xx + zz)) * sy, (yz + wx) * sy, 0,
    (xz + wy) * sz, (yz - wx) * sz, (1 - (xx + yy)) * sz, 0,
    tx, ty, tz, 1,
  ]);
}

function extractGltfTriangles(relFile, targetImgSet) {
  const full = path.join(fleetDir, relFile);
  const g = JSON.parse(fs.readFileSync(full, 'utf8'));
  const buffers = (g.buffers || []).map(b => b.uri ? fs.readFileSync(path.resolve(path.dirname(full), b.uri)) : null);
  const decodedViews = new Map();

  function readAccessor(idx) {
    const a = g.accessors[idx];
    const bv = g.bufferViews[a.bufferView];
    const ext = bv.extensions?.EXT_meshopt_compression;
    let raw = decodedViews.get(a.bufferView);
    if (!raw) {
      if (ext) {
        raw = new Uint8Array(ext.count * ext.byteStride);
        const src = buffers[ext.buffer].subarray(ext.byteOffset || 0, (ext.byteOffset || 0) + ext.byteLength);
        MeshoptDecoder.decodeGltfBuffer(raw, ext.count, ext.byteStride, src, ext.mode, ext.filter || 'NONE');
      } else {
        raw = buffers[bv.buffer].subarray(bv.byteOffset || 0, (bv.byteOffset || 0) + bv.byteLength);
      }
      decodedViews.set(a.bufferView, raw);
    }
    const [Arr, getter, normDiv] = COMP_TYPES[a.componentType];
    const comps = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4 }[a.type];
    const stride = bv.byteStride || ext?.byteStride || comps * Arr.BYTES_PER_ELEMENT;
    const dv = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
    const out = new Float64Array(a.count * comps);
    for (let v = 0; v < a.count; v++) {
      for (let c = 0; c < comps; c++) {
        let val = dv[getter]((a.byteOffset || 0) + v * stride + c * Arr.BYTES_PER_ELEMENT, true);
        if (a.normalized) val = Math.max(-1, val / normDiv);
        out[v * comps + c] = val;
      }
    }
    return out;
  }

  const allHullPts = [];
  const perImgTris = new Map();
  for (const idx of targetImgSet) perImgTris.set(idx, []);

  function visit(nodeIdx, parentMat) {
    const node = g.nodes[nodeIdx];
    const world = matMul(parentMat, nodeLocalMatrix(node));
    if (node.mesh !== undefined) {
      const mesh = g.meshes[node.mesh];
      for (const prim of mesh.primitives) {
        if (prim.mode !== undefined && prim.mode !== 4) continue;
        const pos = readAccessor(prim.attributes.POSITION);
        const wpos = new Float64Array(pos.length);
        for (let i = 0; i < pos.length; i += 3) {
          const x = pos[i], y = pos[i + 1], z = pos[i + 2];
          wpos[i]     = world[0]*x + world[4]*y + world[8]*z + world[12];
          wpos[i + 1] = world[1]*x + world[5]*y + world[9]*z + world[13];
          wpos[i + 2] = world[2]*x + world[6]*y + world[10]*z + world[14];
          allHullPts.push(wpos[i], wpos[i + 1], wpos[i + 2]);
        }
        if (prim.material === undefined || prim.attributes.TEXCOORD_0 === undefined) continue;
        const mat = g.materials[prim.material];
        const bct = mat?.pbrMetallicRoughness?.baseColorTexture;
        if (!bct) continue;
        const tex = g.textures[bct.index];
        const imgIdx = tex.extensions?.KHR_texture_basisu?.source ?? tex.source;
        if (!targetImgSet.has(imgIdx)) continue;

        const tf = bct.extensions?.KHR_texture_transform || {};
        const off = tf.offset || [0, 0], sc = tf.scale || [1, 1];
        const uv = readAccessor(prim.attributes.TEXCOORD_0);
        const idx = prim.indices !== undefined ? readAccessor(prim.indices) : null;
        const list = perImgTris.get(imgIdx);
        const cnt = idx ? idx.length : pos.length / 3;
        for (let t = 0; t < cnt; t += 3) {
          const a = idx ? idx[t] : t;
          const b = idx ? idx[t + 1] : t + 1;
          const c = idx ? idx[t + 2] : t + 2;
          const x0 = wpos[a*3], y0 = wpos[a*3+1], z0 = wpos[a*3+2];
          const x1 = wpos[b*3], y1 = wpos[b*3+1], z1 = wpos[b*3+2];
          const x2 = wpos[c*3], y2 = wpos[c*3+1], z2 = wpos[c*3+2];
          const ux = x1 - x0, uy = y1 - y0, uz = z1 - z0;
          const vx = x2 - x0, vy = y2 - y0, vz = z2 - z0;
          let nx = uy*vz - uz*vy, ny = uz*vx - ux*vz, nz = ux*vy - uy*vx;
          const nl = Math.hypot(nx, ny, nz) || 1;
          nx /= nl; ny /= nl; nz /= nl;
          list.push(
            x0, y0, z0, x1, y1, z1, x2, y2, z2,
            nx, ny, nz,
            off[0] + uv[a*2]*sc[0], off[1] + uv[a*2+1]*sc[1],
            off[0] + uv[b*2]*sc[0], off[1] + uv[b*2+1]*sc[1],
            off[0] + uv[c*2]*sc[0], off[1] + uv[c*2+1]*sc[1]
          );
        }
      }
    }
    for (const ch of node.children || []) visit(ch, world);
  }
  const I = Float64Array.from([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]);
  for (const r of g.scenes[g.scene || 0].nodes) visit(r, I);
  return { g, allHullPts, perImgTris };
}

for (const [typeCode, spec] of Object.entries(DONOR_SPECS)) {
  const rec = index.assets[spec.donor];
  const imgSet = new Set(spec.paintImages);
  const hero = extractGltfTriangles(rec.file, imgSet);
  const lod = extractGltfTriangles(rec.lodFile, imgSet);
  const dims = hero.g.extras.livesfo.dims;
  const L = dims.L, span = dims.span, H = dims.H;

  // Measure fuselage radius & keel/crown cleanly:
  // 1) hullR from forward fuselage (0.12..0.25L) where no wings/engines exist
  let hullR = 0;
  const pts = hero.allHullPts;
  for (let i = 0; i < pts.length; i += 3) {
    const x = pts[i], y = pts[i + 1], z = pts[i + 2];
    if (z >= L * 0.12 && z <= L * 0.25 && y > 0.5 && Math.abs(x) < span * 0.16) {
      if (Math.abs(x) > hullR) hullR = Math.abs(x);
    }
  }
  // 2) keelY and mainCrownY across mid/aft barrel (0.42..0.68L, behind B744 hump and ahead of fin)
  let keelY = Infinity, mainCrownY = -Infinity;
  for (let i = 0; i < pts.length; i += 3) {
    const x = pts[i], y = pts[i + 1], z = pts[i + 2];
    if (z >= L * 0.15 && z <= L * 0.65 && Math.abs(x) < hullR * 0.75 && y > 0.6) {
      if (y < keelY) keelY = y;
    }
    const zMinCrown = typeCode === 'B744' ? L * 0.48 : L * 0.15;
    if (z >= zMinCrown && z <= L * 0.66 && Math.abs(x) < hullR * 0.75 && y < H * 0.68) {
      if (y > mainCrownY) mainCrownY = y;
    }
  }
  const crownY = mainCrownY;
  const finRootY = mainCrownY + 0.12;
  let finTipY = finRootY + 1;
  for (let i = 0; i < pts.length; i += 3) {
    const x = pts[i], y = pts[i + 1], z = pts[i + 2];
    if (z > L * 0.65 && Math.abs(x) < 1.2 && y > finTipY) finTipY = y;
  }

  // Sample 16 span stations along fin to get leading & trailing Z
  const S = 16;
  const finLeZ = new Array(S).fill(Infinity);
  const finTeZ = new Array(S).fill(-Infinity);
  for (let i = 0; i < pts.length; i += 3) {
    const x = pts[i], y = pts[i + 1], z = pts[i + 2];
    if (z > L * 0.62 && Math.abs(x) < 0.95 && y >= finRootY && y <= finTipY) {
      const b = Math.min(S - 1, Math.max(0, Math.floor(((y - finRootY) / (finTipY - finRootY)) * S)));
      if (z < finLeZ[b]) finLeZ[b] = z;
      if (z > finTeZ[b]) finTeZ[b] = z;
    }
  }
  // Fill any empty bins by linear interpolation
  for (let b = 0; b < S; b++) {
    if (!Number.isFinite(finLeZ[b])) finLeZ[b] = b > 0 ? finLeZ[b - 1] : L * 0.78;
    if (!Number.isFinite(finTeZ[b]) || finTeZ[b] < 0) finTeZ[b] = b > 0 ? finTeZ[b - 1] : L * 0.96;
  }

  // Merge hero + lod triangles per image (since both hero and lod share the exact same UV layout!)
  const imagesOut = {};
  for (const imgIdx of spec.paintImages) {
    const hTris = hero.perImgTris.get(imgIdx) || [];
    const lTris = lod.perImgTris.get(imgIdx) || [];
    // Store Float32 binary for super-fast numpy load
    const combined = Float32Array.from([...hTris, ...lTris]);
    const binName = `${typeCode}.img${imgIdx}.f32`;
    fs.writeFileSync(path.join(outDir, binName), Buffer.from(combined.buffer));
    imagesOut[imgIdx] = {
      name: hero.g.images[imgIdx]?.name || `img${imgIdx}`,
      triCount: combined.length / 18,
      binFile: binName,
    };
  }

  const meta = {
    typeCode,
    donor: spec.donor,
    family: rec.family,
    manufacturer: rec.manufacturer,
    label: rec.label,
    span_m: rec.span_m,
    length_m: rec.length_m,
    L, span, H,
    hullR: Number(hullR.toFixed(3)),
    keelY: Number(keelY.toFixed(3)),
    crownY: Number(crownY.toFixed(3)),
    mainCrownY: Number(mainCrownY.toFixed(3)),
    finRootY: Number(finRootY.toFixed(3)),
    finTipY: Number(finTipY.toFixed(3)),
    finLeZ: finLeZ.map(v => Number(v.toFixed(3))),
    finTeZ: finTeZ.map(v => Number(v.toFixed(3))),
    cabin3d: spec.cabin3d,
    freighter: Boolean(spec.freighter),
    paintImages: spec.paintImages,
    images: imagesOut,
  };
  fs.writeFileSync(path.join(outDir, `${typeCode}.json`), JSON.stringify(meta, null, 2));
  console.log(`${typeCode.padEnd(5)} donor=${spec.donor.padEnd(28)} L=${L.toFixed(1)} hullR=${hullR.toFixed(2)} Y=[${keelY.toFixed(2)}..${mainCrownY.toFixed(2)}] fin=[${finRootY.toFixed(2)}..${finTipY.toFixed(2)}] imgs=${spec.paintImages.map(i => `${i}(${imagesOut[i].triCount}t)`).join(',')}`);
}
