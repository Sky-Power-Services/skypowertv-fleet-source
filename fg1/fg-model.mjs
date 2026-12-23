import { posix as path } from 'node:path';
import { normalizeModelXml } from './fg-xml.mjs';
import { DOMParser } from '@xmldom/xmldom';
import * as T from '../vendor/build/three.module.js';
import { readAC3D } from './ga-ac3d.mjs';

const children = (node, tag) => Array.from(node?.childNodes ?? []).filter(c => c.nodeName === tag);
const field = (node, tag) => children(node, tag)[0]?.textContent.trim();
const interior = /cockpit|interior|instruments?|panel|cabin|seat|pilot|passenger|avionics|propblur|(?:^|\/)lights\//i;
import { airframeExcluded } from './airframe-filter.mjs';
function relative(file, value) {
  const name = value.replaceAll('\\', '/');
  const aircraft = /^(Aircraft\/[^/]+)\//.exec(file)?.[1];
  const dir = /^(Aircraft|AI)\//.test(name) ? '.' : aircraft && /^Models\//.test(name) ? aircraft : path.dirname(file);
  const result = path.join(dir, name);
  if (/^(?:\.\.(?:\/|$)|\/)|:/.test(result) || name.startsWith('/')) throw Error('Unsafe reference: ' + name);
  return result;
}

// Move AC coordinates to FlightGear metres (aft, right, up) before composing nested offsets.
function offsets(node) {
  const o = children(node, 'offsets')[0], number = key => Number(field(o, key) || 0);
  const degrees = key => T.MathUtils.degToRad(number(key + '-deg'));
  const rotation = new T.Euler(degrees('roll'), degrees('pitch'), degrees('heading'), 'ZYX');
  return new T.Matrix4().makeRotationFromEuler(rotation).setPosition(number('x-m'), number('y-m'), number('z-m'));
}

// read takes a slash-separated, source-root-relative path and returns a Buffer.
// slots maps FlightGear texture indices to the original AC texture basenames.
export async function exterior(read, { model, livery, slots, bindLivery, ignorePath, airframe, exclude = [], include }) {
  const parts = [], authors = new Set(), active = new Set(), overrides = new Map();
  const xml = async file => {
    return new DOMParser().parseFromString(normalizeModelXml((await read(file)).toString()), 'application/xml').documentElement;
  };
  if (livery) {
    const textures = Array.from((await xml(relative('.', livery))).getElementsByTagName('texture'));
    if (!textures.length) throw Error('Missing livery texture');
    textures.forEach((tag, i) => {
      const index = Number(tag.getAttribute('n') ?? i);
      const slot = tag.getAttribute('name') || slots?.[index] ||
        (bindLivery ? '@' + index : !slots && textures.length === 1 ? '*' : null);
      if (!slot || overrides.has(slot)) throw Error('Specify unique texture slots');
      const value = tag.textContent.trim();
      if (!value) throw Error('Empty texture override');
      const aircraft = /^(Aircraft\/[^/]+\/)/.exec(model)?.[1] ?? '';
      const base = /^Models\//.test(value) ? aircraft + '_' : /^Liveries(?:[-_][^/]*)?\//.test(value) ? model : livery;
      overrides.set(slot, relative(base, value));
    });
  }
  const used = new Set(), painted = new Set();
  let references = 0;
  async function visit(file, matrix, dir, bindings = new Map()) {
    if (active.size >= 24 || active.has(file)) throw Error('Recursive model: ' + file);
    if (++references > 256) throw Error('Too many model references');
    active.add(file);
    if (/\.ac$/i.test(file)) {
      const { materials, root } = readAC3D((await read(file)).toString());
      function walk(node, inherited) {
        if ((airframe && airframeExcluded(node.name)) || interior.test(node.name) || exclude.includes(node.name)) return;
        const binding = bindings.get(node.name) ?? inherited;
        if (node.faces.length && (!include || include.includes(node.name))) {
          let texture;
          if (node.texture) {
            const name = path.basename(node.texture.replaceAll('\\', '/'));
            const slot = overrides.has(name) ? name : binding ?? (bindings.size ? null : '*');
            if (overrides.has(slot)) {
              if (slot === '*' && painted.size && !painted.has(name)) throw Error('Specify texture slots');
              texture = overrides.get(slot);
              painted.add(name);
              used.add(slot);
            } else texture = dir ? path.join(dir, name) : relative(file, node.texture);
          }
          const vertices = node.vertices.map(([x, y, z]) => {
            const p = new T.Vector3(x, -z, y).applyMatrix4(matrix);
            return [p.y, p.z, p.x];
          });
          parts.push({ name: node.name, faces: node.faces, vertices, texture, materials });
        }
        node.children.forEach(child => walk(child, binding));
      }
      walk(root);
    } else if (/\.xml$/i.test(file)) {
      const expand = async (node, parent, inherited, targets) => {
        const author = field(node, 'author');
        if (author) authors.add(author);
        const next = parent.clone().multiply(offsets(node));
        const folder = field(node, 'texture-path');
        const paint = inherited ?? (folder && relative(file, folder));
        const source = field(node, 'path'), base = node.getAttribute('include');
        const scoped = new Map(targets);
        if (bindLivery) for (const animation of children(node, 'animation')) {
          if (field(animation, 'property-base')?.replace(/^\//, '') !== 'sim/model/livery') continue;
          const prop = /^texture(?:\[(\d+)\])?$/.exec(field(animation, 'texture-prop') ?? '');
          if (prop) for (const target of children(animation, 'object-name')) {
            scoped.set(target.textContent.trim(), '@' + (prop[1] || 0));
          }
        }
        for (const name of [base, source]) {
          if (name && !(airframe && airframeExcluded(name)) && !interior.test(name) && !exclude.includes(name) && !ignorePath?.test(name))
            await visit(relative(file, name), next, paint, scoped);
        }
        for (const child of children(node, 'model')) {
          if (!(airframe && airframeExcluded(field(child, 'name') || '')) && !interior.test(field(child, 'name') || '')) await expand(child, next, paint, scoped);
        }
      };
      await expand(await xml(file), matrix, dir, bindings);
    } else throw Error('Unsupported part: ' + file);
    active.delete(file);
  }
  await visit(relative('.', model), new T.Matrix4());
  if (!parts.length || used.size !== overrides.size) throw Error('Missing exterior or unmatched livery');
  return { parts, authors: [...authors] };
}
