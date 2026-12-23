// AC3Db reader shared by the GA and FlightGear exterior converters.
// Reject unsupported input rather than silently dropping transforms or surfaces.
import * as T from '../vendor/build/three.module.js';

export function readAC3D(text) {
  const lines = text.split(/\r?\n/);
  let at = 0;
  if (lines[at++] !== 'AC3Db') throw Error('Expected AC3Db');
  const materials = [];
  while (lines[at]?.startsWith('MATERIAL ')) {
    const line = lines[at++];
    const rgb = /\brgb\s+(\S+)\s+(\S+)\s+(\S+)/.exec(line)?.slice(1).map(Number);
    const opacity = 1 - Number(/\btrans\s+(\S+)/.exec(line)?.[1] ?? 0);
    if (!rgb || ![...rgb, opacity].every(v => v >= 0 && v <= 1)) throw Error('Invalid material');
    materials.push({ name: /"([^"]*)"/.exec(line)[1], rgb, opacity });
  }
  function object(parent = new T.Matrix4()) {
    while (at < lines.length && !lines[at].trim()) at++;
    if (!lines[at++]?.startsWith('OBJECT ')) throw Error('Expected OBJECT');
    const node = { name: '', vertices: [], faces: [], children: [], texture: null };
    const local = new T.Matrix4();
    let kids, repeat = [1, 1], offset = [0, 0];
    while (at < lines.length) {
      const line = lines[at++].trim();
      const [key, ...values] = line.split(/\s+/);
      if (key === 'name') node.name = JSON.parse(line.slice(5));
      else if (key === 'texture') node.texture = JSON.parse(line.slice(8));
      else if (key === 'data') {
        let remaining = Number(values[0]);
        while (remaining > 0) remaining -= Buffer.byteLength(lines[at++], 'utf8') + 1;
        if (remaining < -1) throw Error('Unsupported multiline AC3D data');
      }
      else if (key === 'loc') local.setPosition(...values.map(Number));
      else if (key === 'rot') {
        const v = values.map(Number), p = new T.Vector3().setFromMatrixPosition(local);
        local.set(v[0], v[1], v[2], 0, v[3], v[4], v[5], 0, v[6], v[7], v[8], 0, 0, 0, 0, 1);
        local.setPosition(p);
      } else if (key === 'numvert') {
        for (let i = 0; i < Number(values[0]); i++) node.vertices.push(lines[at++].trim().split(/\s+/).map(Number));
      } else if (key === 'numsurf') {
        for (let i = 0; i < Number(values[0]); i++) {
          const flags = Number(lines[at++].trim().split(/\s+/)[1]);
          if (!Number.isInteger(flags) || (flags & 15) > 2) throw Error('Unknown surface type');
          const material = Number(lines[at++].trim().split(/\s+/)[1]);
          const count = Number(lines[at++].trim().split(/\s+/)[1]), refs = [];
          if (!Number.isInteger(count) || count < 0 || at + count > lines.length) throw Error('Invalid refs');
          for (let j = 0; j < count; j++) refs.push(lines[at++].trim().split(/\s+/).map(Number));
          // Wire/loop aids have no shaded surface in the exterior glTF.
          if ((flags & 15) === 0) node.faces.push({ material, refs });
        }
      } else if (key === 'kids') { kids = Number(values[0]); break; }
      else if (key === 'texrep') repeat = values.map(Number);
      else if (key === 'texoff') offset = values.map(Number);
      else if (!['', 'crease'].includes(key)) throw Error('Unsupported AC3D field ' + key);
    }
    if (kids === undefined) throw Error('Missing children count');
    for (const { refs } of node.faces) for (const ref of refs) {
      ref[1] = ref[1] * repeat[0] + offset[0];
      ref[2] = ref[2] * repeat[1] + offset[1];
    }
    node.matrix = parent.clone().multiply(local);
    node.vertices = node.vertices.map(v => new T.Vector3(...v).applyMatrix4(node.matrix).toArray());
    for (let i = 0; i < kids; i++) node.children.push(object(node.matrix));
    return node;
  }
  return { materials, root: object() };
}
