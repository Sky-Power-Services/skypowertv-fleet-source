import { readFile, writeFile, mkdir, stat } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { resolve } from 'node:path';
import * as T from '../vendor/build/three.module.js';
import { readAC3D } from './ga-ac3d.mjs';

const c172Names = new Set(`VHFAntenna Antenna_VOR BeaconOff leftdoor rightdoor windowframeleftext windowframerightext baggagedoorexterior fuselage fuselage_cowling fuselage_cowling_top Exhaust fairing1 fairing2 fairing3 LeftWheel RightWheel NoseWheel LeftWheelStrut RightWheelStrut NoseWheelStrut Propeller Spinner rudder_1 glas leftwindow rightwindow BeaconMount elevatorleft elevatorright elevatortrim hstab vstab.001 wing_0 flaps leftaileron rightaileron wing_1C wing_1Ledge wing_1Redge wing_center wing_leading_edge_center wing_leading_edge_left wing_leading_edge_right wing_left wing_right`.split(' '));
const c172CoarseNames = new Set(`leftdoor rightdoor fuselage fuselage_cowling fuselage_cowling_top fairing1 fairing2 fairing3 LeftWheel RightWheel NoseWheel LeftWheelStrut RightWheelStrut NoseWheelStrut Propeller Spinner rudder_1 glas leftwindow rightwindow elevatorleft elevatorright hstab vstab.001 wing_0 flaps leftaileron rightaileron wing_1C wing_1Ledge wing_1Redge wing_center wing_leading_edge_center wing_leading_edge_left wing_leading_edge_right wing_left wing_right`.split(' '));
const c152Names = new Set(`Fuselage HTail VTail Elevator ElevatorTrim Rudder LDoor-ext RDoor-ext LFlap RFlap LeftAileron RightAileron Left_Strut Right_Strut Left_Wheel Right_Wheel Nose_Wheel Nose_Wheel_Base Nose_Wheel_Strut FairingL FairingN FairingR Lwindow Rwindow RearWindows WindShield RWing RWing.002 wingfix propeller_slow cone_slow`.split(' '));
const exteriorNames = (...groups) => new Set(groups.join(' ').split(' '));
const common = 'aileronD aileronG ailes ailes2 direction fuselage trous vitres roueA roueD roueG';
const profiles = {
  C172: { names: c172Names, coarse: c172CoarseNames, ac: 'c172-common.ac', xml: 'Models_c172p.xml', family: 'c172p',
    label: 'Cessna 172P', nose: -1.11492, main: .55, prop: [-1.96139, .00127, -.0519], propZ: -1.84, radius: .86, blades: ['Propeller'], spinner: 'Spinner' },
  C152: { names: c152Names, coarse: c152Names, ac: 'c152_Models_c152.ac', xml: 'c152_Models_c152.xml', family: 'c152',
    label: 'Cessna 152 II', nose: .83065, main: 2.43, prop: [.207, 0, .069], propZ: .20, radius: 1.03, blades: ['propeller_slow'], spinner: 'cone_slow' },
  P28A: {
    names: exteriorNames(common, 'antennes axeAB axeAH axeDB axeDH axeGB axeGH bol bosse caches caches.001 helice lampeGreen lampeRed porteG projo vitreporteG voletD voletG'),
    ac: 'p28a.ac', xml: 'p28a.xml', family: 'pa28', label: 'Piper PA-28 Cherokee', fixedGear: true,
    size: [10.668, 2.2352, 7.2898], nose: -2.79767, main: -.86056, track: 3.22788,
    prop: [-3.38, 0, -.234], propZ: -3.38, radius: .81, blades: ['helice'], spinner: 'bol',
  },
  PC12: {
    names: exteriorNames(common, 'ailes3 ajout antennes axeA axeD axeG baie bol bosse echappe helice porte porteAD porteAG porteD porteG profondeur vitrebaie voletD voletG'),
    ac: 'pc12.ac', xml: 'pc12.xml', family: 'pc12', label: 'Pilatus PC-12/47', fixedGear: false,
    size: [16.23, 4.26, 14.40], nose: -4.68439, main: -1.22521, track: 4.49438,
    prop: [-6.73, 0, -.4013], propZ: -6.73, radius: 1.32, blades: ['helice'], spinner: 'bol',
  },
  E145: {
    names: exteriorNames(common, 'AOA antennes axeAB axeAH axeDB axeDH axeGB axeGH cargo contourvitres heliceD heliceG moteurs porte porte2 porteAD porteAG porteD porteG profondeurD profondeurG reverseDB reverseDH reverseGB reverseGH slatD1 slatD2 slatG1 slatG2 spoilerD spoilerG voletD1 voletD2 voletG1 voletG2'),
    ac: 'e145.ac', xml: 'e145.xml', family: 'erj145', label: 'Embraer ERJ 145XR', fixedGear: false,
    size: [21, 6.75, 29.87], nose: -12.651989, main: 1.6624, track: 4.10722,
  },
};

const tag = (text, name) => new RegExp(`<${name}>([^<]+)</${name}>`).exec(text)?.[1].trim();
const vector = (text, names) => names.map(n => Number(tag(text, n) || 0));
export function c172Motions(xml, noseOffset, groundOffset, profile = profiles.C172, scale = [1, 1, 1]) {
  const motions = [], byName = new Map();
  const scaled = values => values.map((value, i) => value * scale[i]);
  const point = ([x, y, z]) => scaled([y, z + groundOffset, x - noseOffset]);
  const axis = ([x, y, z]) => scaled([y, z, x]);
  const blocks = [...xml.replace(/<!--[\s\S]*?-->/g, '').matchAll(/<animation>([\s\S]*?)<\/animation>/g)].map(m => m[1]);
  const groups = new Map(blocks.filter(b => !tag(b, 'type') && tag(b, 'name')).map(b =>
    [tag(b, 'name'), [...b.matchAll(/<object-name>([^<]+)<\/object-name>/g)].map(m => m[1])]));
  const expand = (name, depth = 0) => {
    if (depth > 8) throw Error('Cyclic animation group');
    return groups.has(name) ? groups.get(name).flatMap(n => expand(n, depth + 1)) : [name];
  };
  for (const block of blocks) {
    const type = tag(block, 'type'), property = tag(block.replace(/<condition>[\s\S]*?<\/condition>/g, ''), 'property') || '';
    const names = [...block.matchAll(/<object-name>([^<]+)<\/object-name>/g)].flatMap(m => expand(m[1]));
    let channel = /left-aileron/.test(property) ? 'ailerons' : /right-aileron/.test(property) ? 'ailerons'
      : /flap-pos/.test(property) ? 'flaps' : /elevator-pos/.test(property) ? 'elevators'
      : profile.size && /^gear\/gear\[\d\]\/position-norm$/.test(property) ? 'gear'
      : profile.size && /speedbrake-pos/.test(property) ? 'spoilers'
      : /rudder-pos/.test(property) ? 'rudder' : /steer-pos/.test(property) ? 'steering' : null;
    if (!channel || !['rotate', 'translate'].includes(type)) continue;
    // Secondary cable mechanisms are omitted, so only bind included exterior nodes.
    const targets = names.filter(n => profile.names.has(n));
    if (!targets.length) continue;
    const aBlock = /<axis>([\s\S]*?)<\/axis>/.exec(block)?.[1] || '';
    const p1 = vector(aBlock, ['x1-m', 'y1-m', 'z1-m']);
    const hasEndpoints = tag(aBlock, 'x1-m') !== undefined;
    const a = hasEndpoints ? new T.Vector3(...vector(aBlock, ['x2-m', 'y2-m', 'z2-m'])).sub(new T.Vector3(...p1)).toArray()
      : vector(aBlock, ['x', 'y', 'z']);
    const center = /<center>([\s\S]*?)<\/center>/.exec(block)?.[1] || '';
    const pivot = point(hasEndpoints ? p1 : vector(center, ['x-m', 'y-m', 'z-m']));
    const interpolation = [...block.matchAll(/<entry>([\s\S]*?)<\/entry>/g)]
      .flatMap(m => [Number(tag(m[1], 'ind')), Number(tag(m[1], 'dep'))]);
    const factor = Number(tag(block, 'factor') || 1);
    if (names.includes('Nose_Wheel') && /rudder-pos/.test(property)) {
      if (factor === 1) continue; // The source's conditional free-castoring offset is not steering.
      channel = 'steering';
    }
    // Right and left source ailerons use separate input properties.
    const sign = /right-aileron/.test(property) ? -1 : 1;
    const motion = { c: channel, t: type === 'translate' ? 't' : 'r', a: axis(a), p: pivot,
      f: factor * sign, signed: !['gear', 'flaps', 'spoilers'].includes(channel) };
    if (interpolation.length) {
      motion.ip = interpolation;
      if (sign < 0) motion.inputSign = sign;
    }
    const index = motions.push(motion) - 1;
    for (const name of targets) byName.set(name, [...(byName.get(name) || []), index]);
  }
  if (profile.prop) {
    const spin = motions.push({ c: 'propellers', t: 's', a: [0, 0, 1], p: point(profile.prop), d: -1 }) - 1;
    for (const name of [...profile.blades, profile.spinner]) byName.set(name, [spin]);
  }
  if (profile.family === 'erj145') for (const [name, y] of [['heliceD', 2.10926], ['heliceG', -2.10926]]) {
    byName.set(name, [motions.push({ c: 'fans', t: 's', a: [0, 0, 1], p: point([5.79958, y, -.09973]), d: 1 }) - 1]);
  }
  return { motions, byName };
}

function exterior(root, names, list = []) {
  if (names.has(root.name) && root.faces.length) list.push(root);
  for (const child of root.children) exterior(child, names, list);
  return list;
}

// Quantization by grid with degenerate removal retains the full silhouette;
// unlike dropping arbitrary triangles it cannot leave random holes in wings.
export function meshData(node, transform, grid = 0) {
  const positions = [], indices = [], lookup = new Map();
  const remap = node.vertices.map(v => {
    const p = transform(v).map(x => grid ? Math.round(x / grid) * grid : x);
    const key = p.join(',');
    if (!lookup.has(key)) { lookup.set(key, positions.length / 3); positions.push(...p); }
    return lookup.get(key);
  });
  for (const face of node.faces) {
    // AC3D exterior polygons here are convex; triangulate each face as a fan.
    for (let i = 1; i < face.refs.length - 1; i++) {
      const tri = [face.refs[0][0], face.refs[i][0], face.refs[i + 1][0]].map(v => remap[v]);
      if (new Set(tri).size === 3) indices.push(...tri);
    }
  }
  const g = new T.BufferGeometry();
  g.setAttribute('position', new T.Float32BufferAttribute(positions, 3)); g.setIndex(indices); g.computeVertexNormals();
  return g;
}

export async function convertC172(sourceDir, destination, type = 'C172') {
  const profile = profiles[type];
  if (!profile) throw Error('Unsupported conversion profile ' + type);
  const acPath = resolve(sourceDir, profile.ac);
  if ((await stat(acPath)).size > 100_000_000) throw Error('AC3D file exceeds conversion memory budget');
  const ac = readAC3D(await readFile(acPath, 'utf8'));
  const nodes = exterior(ac.root, profile.names), all = nodes.flatMap(n => n.vertices);
  const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
  for (const v of all) for (let k = 0; k < 3; k++) { min[k] = Math.min(min[k], v[k]); max[k] = Math.max(max[k], v[k]); }
  const L = max[0] - min[0], span = max[2] - min[2], lift = -min[1];
  const sourceSize = [span, max[1] - min[1], L];
  const [width, H, length] = profile.size ?? sourceSize;
  const scale = [width, H, length].map((value, i) => value / sourceSize[i]);
  const transform = ([x, y, z]) => [-z * scale[0], (y + lift) * scale[1], (x - min[0]) * scale[2]];
  const xml = await readFile(resolve(sourceDir, profile.xml), 'utf8');
  // The pinned PC-12 animation ends its wheel group with a stray comment closer.
  const rig = c172Motions(type === 'PC12' ? xml.replace('</animation> -->', '</animation>') : xml, min[0], lift, profile, scale);
  const meta = { v: 1, airframe: profile.family + '-ga1', label: profile.label, fixedGear: profile.fixedGear ?? true, ga: Boolean(profile.prop),
    dims: { L: length, span: width, H, noseZ: (profile.nose - min[0]) * scale[2],
      mainZ: (profile.main - min[0]) * scale[2], track: (profile.track ?? 2.2) * scale[0] },
    motions: rig.motions, lights: [] };
  const lampNodes = [];
  function collectLamps(node) {
    const kind = /^(LeftNavLight|RightNavLight|RearNavLight)$/.test(node.name) ? 'nav'
      : /^(Beacon|BeaconLight)$/.test(node.name) ? 'beacon'
      : /^(lightlanding|LandingLight)$/.test(node.name) ? 'landing'
      : /^(lighttaxi|TaxiLight)$/.test(node.name) ? 'taxi' : null;
    if (kind && node.vertices.length) {
      const center = new T.Box3().setFromPoints(node.vertices.map(v => new T.Vector3(...v))).getCenter(new T.Vector3());
      const col = /Left/.test(node.name) ? [1,.06,.03] : /Right/.test(node.name) ? [.05,1,.42] : [1,1,1];
      lampNodes.push({ k: kind, p: transform(center.toArray()), ...(kind === 'nav' ? { col } : {}) });
    }
    node.children.forEach(collectLamps);
  }
  collectLamps(ac.root);
  meta.lights = lampNodes;
  const materials = [
    { name: 'GA white body', pbrMetallicRoughness: { baseColorFactor: [.9, .92, .94, 1], metallicFactor: .05, roughnessFactor: .4 } },
    { name: 'glass_window', pbrMetallicRoughness: { baseColorFactor: [.035, .08, .12, 1], metallicFactor: .25, roughnessFactor: .16 }, doubleSided: true },
    { name: 'wheel_rubber_and_propeller_blade', pbrMetallicRoughness: { baseColorFactor: [.025, .03, .035, 1], metallicFactor: 0, roughnessFactor: .8 } },
    { name: 'GA prop disc', extras: { gaPropDisc: true }, pbrMetallicRoughness: { baseColorFactor: [.18, .2, .22, .18], metallicFactor: 0, roughnessFactor: .7 }, alphaMode: 'BLEND', doubleSided: true },
  ];
  await mkdir(destination, { recursive: true });
  const outputs = [];
  for (const lod of [0, 1]) {
    const json = { asset: { version: '2.0', generator: 'GA exterior converter', copyright: 'FlightGear aircraft contributors; GPL-2.0-only; see CREDITS.md' },
      scene: 0, scenes: [{ nodes: [] }], nodes: [], meshes: [], materials, buffers: [], bufferViews: [], accessors: [], extras: { livesfo: meta } };
    const chunks = []; let bytes = 0, triangles = 0;
    function accessor(array, type, target) {
      const padding = (4 - bytes % 4) % 4; if (padding) { chunks.push(Buffer.alloc(padding)); bytes += padding; }
      const buffer = Buffer.from(array.buffer, array.byteOffset, array.byteLength);
      const view = json.bufferViews.push({ buffer: 0, byteOffset: bytes, byteLength: buffer.length, target }) - 1;
      chunks.push(buffer); bytes += buffer.length;
      const size = type === 'VEC3' ? 3 : 1;
      const entry = { bufferView: view, componentType: array instanceof Float32Array ? 5126 : 5125, count: array.length / size, type };
      if (type === 'VEC3') {
        entry.min = [Infinity, Infinity, Infinity]; entry.max = [-Infinity, -Infinity, -Infinity];
        for (let i = 0; i < array.length; i++) { const k = i % 3; entry.min[k] = Math.min(entry.min[k], array[i]); entry.max[k] = Math.max(entry.max[k], array[i]); }
      }
      return json.accessors.push(entry) - 1;
    }
    for (const node of exterior(ac.root, lod ? profile.coarse ?? profile.names : profile.names)) {
      const g = meshData(node, transform, lod ? (profile.size ? .045 : .09) : 0);
      if (!g.index.count) continue;
      const gaPropBlade = profile.blades?.includes(node.name) ?? false;
      // The rig hides blades by scaling to zero. Collapse them at the spinner,
      // so their posed bounds cannot extend to the ground datum.
      const translation = profile.size && gaPropBlade ? transform([profile.prop[0], profile.prop[2], -profile.prop[1]]) : null;
      if (translation) g.translate(...translation.map(value => -value));
      const material = /glas|window$|WindShield|RearWindows|^vitre/i.test(node.name) ? 1
        : /wheel$|propeller|^roue|^helice/i.test(node.name) ? 2 : 0;
      const primitive = { attributes: { POSITION: accessor(g.attributes.position.array, 'VEC3', 34962), NORMAL: accessor(g.attributes.normal.array, 'VEC3', 34962) },
        indices: accessor(new Uint32Array(g.index.array), 'SCALAR', 34963), material };
      const mesh = json.meshes.push({ name: node.name, primitives: [primitive] }) - 1;
      json.scenes[0].nodes.push(json.nodes.length);
      const m = rig.byName.get(node.name) || [];
      json.nodes.push({ name: node.name, mesh, ...(translation && { translation }), extras: { m, gaPropBlade,
        ...(m.some(i => rig.motions[i].c === 'gear') && /^roue|^axe/.test(node.name) && { internal: true }) } });
      triangles += g.index.count / 3; g.dispose();
    }
    // Original neutral blur disc. It contains no source texture or registration.
    if (profile.prop) {
      const center = transform([profile.propZ, profile.prop[2], -profile.prop[1]]);
      const disc = new T.CircleGeometry(profile.radius, lod ? 16 : 32).scale(...scale);
      if (!profile.size) disc.translate(...center);
      const mesh = json.meshes.push({ name: 'propeller_blur', primitives: [{ attributes: {
        POSITION: accessor(disc.attributes.position.array, 'VEC3', 34962), NORMAL: accessor(disc.attributes.normal.array, 'VEC3', 34962) },
        indices: accessor(new Uint32Array(disc.index.array), 'SCALAR', 34963), material: 3 }] }) - 1;
      json.scenes[0].nodes.push(json.nodes.length); json.nodes.push({ name: 'propeller_blur', mesh,
        ...(profile.size && { translation: center }), extras: { gaPropBlur: true } });
      triangles += disc.index.count / 3; disc.dispose();
    }
    if (triangles > 30_000) throw Error('GA LOD0 exceeds 30k triangles');
    const filename = `ga1-${profile.family}-r3-lod${lod}`;
    const buffer = Buffer.concat(chunks);
    json.buffers.push({ byteLength: buffer.length, uri: filename + '.bin' });
    // Exclusive creation: never overwrite a shared model binary.
    await writeFile(resolve(destination, filename + '.bin'), buffer, { flag: 'wx' });
    const text = JSON.stringify(json);
    await writeFile(resolve(destination, filename + '.gltf'), text, { flag: 'wx' });
    outputs.push({ file: filename + '.gltf', triangles, bytes: buffer.length + Buffer.byteLength(text), sha256: createHash('sha256').update(text).digest('hex') });
  }
  return { dims: meta.dims, outputs };
}

if (process.argv[1]?.endsWith('convert-ga.mjs')) {
  if (process.argv.length < 4 || process.argv.length > 5) throw Error('Usage: node dev/convert-ga.mjs <source-dir> <empty-output-dir> [C172|C152|P28A|PC12|E145]');
  console.log(JSON.stringify(await convertC172(process.argv[2], process.argv[3], process.argv[4]), null, 2));
}
