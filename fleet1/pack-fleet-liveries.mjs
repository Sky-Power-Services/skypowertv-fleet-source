import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import zlib from 'node:zlib';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const fleetDir = path.join(root, 'web-next/models/fleet');
const outDir = path.join(fleetDir, 'liveries');
const rawDir = path.join(root, 'tmp-livery1/baked-raw');

// Build sRGB <-> linear lookup tables matching tools/liveries/vector-bake.py
const srgbToLin = new Float64Array(256);
for (let v = 0; v < 256; v++) {
  const s = v / 255;
  srgbToLin[v] = s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
}
function linToSrgbByte(x) {
  const c = Math.max(0, Math.min(1, x));
  const s = c <= 0.0031308 ? c * 12.92 : 1.055 * (c ** (1 / 2.4)) - 0.055;
  return Math.round(s * 255);
}

// Minimal pure-Node PNG RGBA/RGB reader (reads standard 8-bit non-interlaced PNGs emitted by Pillow)
function readPngRgba(filePath) {
  const buf = fs.readFileSync(filePath);
  let off = 8;
  let width = 0, height = 0, colorType = 0;
  const idatParts = [];
  while (off < buf.length) {
    const len = buf.readUInt32BE(off);
    const type = buf.toString('ascii', off + 4, off + 8);
    const data = buf.subarray(off + 8, off + 8 + len);
    off += 12 + len;
    if (type === 'IHDR') {
      width = data.readUInt32BE(0);
      height = data.readUInt32BE(4);
      const bitDepth = data[8];
      colorType = data[9];
      if (bitDepth !== 8 || (colorType !== 2 && colorType !== 6)) {
        throw Error(`Unsupported PNG format bitDepth=${bitDepth} colorType=${colorType}`);
      }
    } else if (type === 'IDAT') {
      idatParts.push(data);
    } else if (type === 'IEND') {
      break;
    }
  }
  const raw = zlib.inflateSync(Buffer.concat(idatParts));
  const bpp = colorType === 6 ? 4 : 3;
  const stride = width * bpp;
  const recon = new Uint8Array(height * stride);
  let srcOff = 0;
  for (let y = 0; y < height; y++) {
    const filter = raw[srcOff++];
    const rowOff = y * stride;
    const prevOff = (y - 1) * stride;
    for (let x = 0; x < stride; x++) {
      const byte = raw[srcOff++];
      const a = x >= bpp ? recon[rowOff + x - bpp] : 0;
      const b = y > 0 ? recon[prevOff + x] : 0;
      const c = (x >= bpp && y > 0) ? recon[prevOff + x - bpp] : 0;
      let val = byte;
      if (filter === 1) val = (byte + a) & 0xff;
      else if (filter === 2) val = (byte + b) & 0xff;
      else if (filter === 3) val = (byte + ((a + b) >> 1)) & 0xff;
      else if (filter === 4) {
        const p = a + b - c;
        const pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
        const pr = (pa <= pb && pa <= pc) ? a : (pb <= pc ? b : c);
        val = (byte + pr) & 0xff;
      }
      recon[rowOff + x] = val;
    }
  }
  const rgba = new Uint8Array(width * height * 4);
  if (bpp === 4) {
    rgba.set(recon);
  } else {
    for (let i = 0, j = 0; i < recon.length; i += 3, j += 4) {
      rgba[j] = recon[i];
      rgba[j + 1] = recon[i + 1];
      rgba[j + 2] = recon[i + 2];
      rgba[j + 3] = 255;
    }
  }
  return { width, height, rgba };
}

function buildMipChain(baseWidth, baseHeight, baseRgba) {
  const levels = [];
  let w = baseWidth, h = baseHeight, cur = baseRgba;
  while (true) {
    const compressed = zlib.zstdCompressSync(cur, {
      params: { [zlib.constants.ZSTD_c_compressionLevel]: 14 },
    });
    levels.push({ width: w, height: h, compressed, uncompressedBytes: cur.byteLength });
    if (w === 1 && h === 1) break;
    const nw = Math.max(1, w >> 1), nh = Math.max(1, h >> 1);
    const next = new Uint8Array(nw * nh * 4);
    for (let y = 0; y < nh; y++) {
      const y0 = Math.min(h - 1, y * 2), y1 = Math.min(h - 1, y * 2 + 1);
      for (let x = 0; x < nw; x++) {
        const x0 = Math.min(w - 1, x * 2), x1 = Math.min(w - 1, x * 2 + 1);
        const i00 = (y0 * w + x0) * 4;
        const i10 = (y0 * w + x1) * 4;
        const i01 = (y1 * w + x0) * 4;
        const i11 = (y1 * w + x1) * 4;
        const outIdx = (y * nw + x) * 4;
        for (let c = 0; c < 3; c++) {
          const avgLin = 0.25 * (srgbToLin[cur[i00 + c]] + srgbToLin[cur[i10 + c]] + srgbToLin[cur[i01 + c]] + srgbToLin[cur[i11 + c]]);
          next[outIdx + c] = linToSrgbByte(avgLin);
        }
        next[outIdx + 3] = 255;
      }
    }
    w = nw; h = nh; cur = next;
  }
  return levels;
}

function writeKtx2(outPath, levels) {
  const sizeW = levels[0].width;
  const sizeH = levels[0].height;
  // Basic DFD for VK_FORMAT_R8G8B8A8_SRGB (43), matching tools/liveries/vector-bake.py
  const dfd = Buffer.alloc(92);
  dfd.writeUInt32LE(92, 0);
  dfd.writeUInt16LE(0, 4);   // vendorId
  dfd.writeUInt16LE(0, 6);   // descriptorType
  dfd.writeUInt16LE(2, 8);   // versionNumber
  dfd.writeUInt16LE(88, 10); // descriptorBlockSize
  dfd[12] = 1; // colorModel RGBSDA
  dfd[13] = 1; // colorPrimaries BT709
  dfd[14] = 2; // transferFunction SRGB
  dfd[15] = 0; // flags
  dfd[16] = 0; dfd[17] = 0; dfd[18] = 0; dfd[19] = 0; // texelBlockDimension0..3 (1x1x1x1)
  dfd[20] = 4; // bytesPlane0
  const channels = [0, 1, 2, 31];
  for (let i = 0; i < 4; i++) {
    const base = 28 + i * 16;
    dfd.writeUInt16LE(8 * i, base + 0); // bitOffset
    dfd[base + 2] = 7;                  // bitLength (8 bits - 1)
    dfd[base + 3] = channels[i];        // channelType (31 = linear alpha)
    dfd.writeUInt32LE(0, base + 8);     // sampleLower
    dfd.writeUInt32LE(255, base + 12);  // sampleUpper
  }

  const orientation = Buffer.from('KTXorientation\0rd\0', 'ascii');
  const kvdPad = (4 - ((4 + orientation.length) % 4)) % 4;
  const kvd = Buffer.alloc(4 + orientation.length + kvdPad);
  kvd.writeUInt32LE(orientation.length, 0);
  orientation.copy(kvd, 4);

  const dfdOffset = 80 + levels.length * 24;
  const kvdOffset = dfdOffset + dfd.length;
  let dataOffset = kvdOffset + kvd.length;

  // KTX2 stores smaller mips first in payload, while level index [0] is largest mip
  const levelIndexBuf = Buffer.alloc(levels.length * 24);
  const payloadParts = [];
  for (let li = levels.length - 1; li >= 0; li--) {
    const lv = levels[li];
    const idxPos = li * 24;
    levelIndexBuf.writeBigUInt64LE(BigInt(dataOffset), idxPos);
    levelIndexBuf.writeBigUInt64LE(BigInt(lv.compressed.length), idxPos + 8);
    levelIndexBuf.writeBigUInt64LE(BigInt(lv.uncompressedBytes), idxPos + 16);
    dataOffset += lv.compressed.length;
    payloadParts.push(lv.compressed);
  }

  const magic = Buffer.from([0xab, 0x4b, 0x54, 0x58, 0x20, 0x32, 0x30, 0xbb, 0x0d, 0x0a, 0x1a, 0x0a]);
  const header = Buffer.alloc(68);
  header.writeUInt32LE(43, 0);            // vkFormat = VK_FORMAT_R8G8B8A8_SRGB
  header.writeUInt32LE(1, 4);             // typeSize = 1
  header.writeUInt32LE(sizeW, 8);         // pixelWidth
  header.writeUInt32LE(sizeH, 12);        // pixelHeight
  header.writeUInt32LE(0, 16);            // pixelDepth
  header.writeUInt32LE(0, 20);            // layerCount
  header.writeUInt32LE(1, 24);            // faceCount
  header.writeUInt32LE(levels.length, 28);// levelCount
  header.writeUInt32LE(2, 32);            // supercompressionScheme = ZSTD (2)
  header.writeUInt32LE(dfdOffset, 36);
  header.writeUInt32LE(dfd.length, 40);
  header.writeUInt32LE(kvdOffset, 44);
  header.writeUInt32LE(kvd.length, 48);
  header.writeBigUInt64LE(0n, 52);        // sgdByteOffset
  header.writeBigUInt64LE(0n, 60);        // sgdByteLength

  const full = Buffer.concat([magic, header, levelIndexBuf, dfd, kvd, ...payloadParts]);
  fs.writeFileSync(outPath, full);
  return {
    transferBytes: full.length,
    residentBytes: levels.reduce((s, l) => s + l.uncompressedBytes, 0),
    width: sizeW,
    height: sizeH,
    levels: levels.length,
  };
}

function rewriteRelUri(donorFileFull, uri) {
  if (!uri || uri.startsWith('data:')) return uri;
  const targetFull = path.resolve(path.dirname(donorFileFull), uri);
  return path.relative(outDir, targetFull).replaceAll('\\', '/');
}

function cloneDonorGltf(donorRelFile, outGltfPath, liveryId, operatorIcao, imgOverrides) {
  const donorFull = path.join(fleetDir, donorRelFile);
  const g = JSON.parse(fs.readFileSync(donorFull, 'utf8'));

  for (const b of g.buffers || []) {
    if (b.uri) b.uri = rewriteRelUri(donorFull, b.uri);
  }
  g.images.forEach((im, idx) => {
    if (imgOverrides[idx]) {
      im.uri = './' + imgOverrides[idx];
      im.mimeType = 'image/ktx2';
      im.name = `${liveryId}-img${idx}`;
    } else if (im.uri) {
      im.uri = rewriteRelUri(donorFull, im.uri);
    }
  });
  // Ensure any material referencing an overridden image does NOT get stripped on paint=false
  // and keeps paint=1 tag so fallback logic still works if ever invoked with paint=true.
  for (const m of g.materials || []) {
    const bct = m.pbrMetallicRoughness?.baseColorTexture;
    if (!bct) continue;
    const tex = g.textures[bct.index];
    const srcIdx = tex?.extensions?.KHR_texture_basisu?.source ?? tex?.source;
    if (imgOverrides[srcIdx]) {
      m.extras = { ...(m.extras || {}), paint: 1 };
    }
  }
  if (g.nodes?.[0]?.name) {
    const af = g.extras?.livesfo?.airframe || g.nodes[0].name.split('/')[0];
    g.nodes[0].name = `${af}/${liveryId}`;
  }
  if (g.extras?.livesfo) {
    const af = g.extras.livesfo.airframe;
    g.extras.livesfo.livery = liveryId;
    g.extras.livesfo.selector = `${af}/${liveryId}`;
    g.extras.livesfo.airline = operatorIcao;
  }
  const serialized = JSON.stringify(g);
  fs.writeFileSync(outGltfPath, serialized);
  const sha256 = crypto.createHash('sha256').update(serialized).digest('hex');
  return { sha256, bytes: Buffer.byteLength(serialized) };
}

fs.mkdirSync(outDir, { recursive: true });
const index = JSON.parse(fs.readFileSync(path.join(fleetDir, 'index.json'), 'utf8'));
const metaFiles = fs.readdirSync(rawDir).filter(f => f.endsWith('.meta.json')).sort();

const summary = [];
for (const mf of metaFiles) {
  const m = JSON.parse(fs.readFileSync(path.join(rawDir, mf), 'utf8'));
  const lid = m.id;
  const donorRec = index.assets[m.donor];
  if (!donorRec) throw Error(`Missing donor ${m.donor}`);

  const heroOverrides = {};
  const lodOverrides = {};
  const ktxStats = {};

  for (const [imgIdx, info] of Object.entries(m.images)) {
    const png = readPngRgba(path.join(rawDir, info.raw));
    const levels = buildMipChain(png.width, png.height, png.rgba);
    if (info.tier === 'primary') {
      const heroName = `${lid}${info.suffix}.1024.ktx2`;
      const lodName = `${lid}${info.suffix}.512.ktx2`;
      ktxStats[heroName] = writeKtx2(path.join(outDir, heroName), levels);       // 1024..1 (11 mips)
      ktxStats[lodName] = writeKtx2(path.join(outDir, lodName), levels.slice(1)); // 512..1 (10 mips, <=512 phone budget!)
      heroOverrides[imgIdx] = heroName;
      lodOverrides[imgIdx] = lodName;
    } else {
      const secName = `${lid}.img${imgIdx}.256.ktx2`;
      ktxStats[secName] = writeKtx2(path.join(outDir, secName), levels);          // 256..1 (9 mips, <=512 phone budget!)
      heroOverrides[imgIdx] = secName;
      lodOverrides[imgIdx] = secName;
    }
  }

  const heroGltfName = `${lid}.gltf`;
  const lodGltfName = `${lid}.lod.gltf`;
  const heroRes = cloneDonorGltf(donorRec.file, path.join(outDir, heroGltfName), lid, m.operator, heroOverrides);
  cloneDonorGltf(donorRec.lodFile, path.join(outDir, lodGltfName), lid, m.operator, lodOverrides);

  summary.push({
    id: lid,
    operator: m.operator,
    type: m.type,
    donor: m.donor,
    file: `liveries/${heroGltfName}`,
    lodFile: `liveries/${lodGltfName}`,
    sha256: heroRes.sha256,
    ktxStats,
  });
  const totalTransfer = Object.values(ktxStats).reduce((s, v) => s + v.transferBytes, 0);
  console.log(`Packed ${lid.padEnd(15)} (${m.operator} ${m.type.padEnd(4)}) -> ${(totalTransfer / 1024).toFixed(1)} KB KTX2`);
}

fs.writeFileSync(path.join(rawDir, 'packed-summary.json'), JSON.stringify(summary, null, 2) + '\n');
console.log(`Packed ${summary.length} liveries into ${outDir}`);
