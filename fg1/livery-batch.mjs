import { hash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, realpath, rename, rm, stat, writeFile } from 'node:fs/promises';
import { createServer } from 'node:net';
import { availableParallelism, constants, freemem, getPriority, setPriority } from 'node:os';
import { dirname, isAbsolute, join, posix, relative, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { isMainThread, parentPort, Worker, workerData } from 'node:worker_threads';
import { parseArgs } from 'node:util';
import { normalizeModelXml } from './fg-xml.mjs';
// Operator code tables only label the result; they do not change a model. Fill them to label new liveries.
const flightPrefixes = {}, operatorNames = {};

// Optional conversion packages and versions are listed in convert-fg.mjs.
const sources = {
  fgdata: { repo: 'https://gitlab.com/flightgear/fgdata', rev: '6da063069809cb53f2674fa309fbf38e8aeeea54' },
  fgaddon: { repo: 'https://svn.code.sf.net/p/flightgear/fgaddon', rev: '21990' },
};
const api = 'https://gitlab.com/api/v4/projects/flightgear%2Ffgdata/repository/';
const fgEvidence = ['README.md', 'LICENSE.md'];
const banned = /\b(?:CC[\s-]*BY[\s-]*(?:SA|NC|ND)|share[ -]?alike|all rights reserved|Live[ -]?Fly|MSFS|Microsoft Flight Simulator)\b|creativecommons\.org\/licenses\/by-(?:sa|nc|nd)/i;
const notice = /^(?:copying|licen[sc]es?|copyright|authors?|credits?|read[-_ ]?me|notice)(?:$|[._ -])|\.licen[sc]e$/i;
const skip = reason => Object.assign(Error(reason), { skip: true });
const tags = (xml, tag) => [...xml.matchAll(new RegExp('<' + tag + '(?:\\s[^>]*)?>([^<]*)</' + tag + '>', 'gi'))]
  .map(m => m[1].trim().replaceAll('&amp;', '&')).filter(Boolean);

export function licenceFor(own, inherited = null) {
  if (!own.length) return inherited;
  const grants = new Set(own.map(text => {
    if (banned.test(text)) return null;
    const id = /^(?:SPDX-License-Identifier:\s*)?GPL-([23]\.0-(?:only|or-later))$/i.exec(text.trim());
    if (id) return 'GPL-' + id[1].toLowerCase();
    const gpl = /^\s*(?:#+\s*)?GNU GENERAL PUBLIC LICENSE\s*(?:=+\s*)?_?Version ([23]),/i.exec(text);
    if (gpl) return 'GPL-' + gpl[1] + '.0-only';
    const grant = /^(?:GNU General Public License(?:\s*\(GPL\))?|GPL)[\s-]*(?:version\s*|v)?([23])(?:\.0)?(?:\s*(\+|or later))?$/i.exec(text.trim());
    return grant ? 'GPL-' + grant[1] + '.0-' + (grant[2] ? 'or-later' : 'only') : null;
  }));
  if (grants.size === 1 && grants.has(inherited?.replace('-only', '-or-later'))) return inherited;
  return grants.size === 1 ? [...grants][0] : null;
}

const typeAliases = Object.fromEntries(`
MD-11:MD11 MD-81:MD81 MD-82:MD82 MD-83:MD83 MD-87:MD87 MD-88:MD88 Douglas-Dc3:DC3 DHC-8-100:DH8A DHC-8-200:DH8B DHC-8-300:DH8C DHC-8-400:DH8D
707:B703 DC-10:DC10 dhc6:DHC6 R44:R44 Partenavia-P68:P68 ec135:EC35 ec130:EC30 AI/757:B752
BAe-146-100:B461 BAe-146-200:B462 BAe-146-300:B463 fokker50:F50 CRJ700:CRJ7 CRJ900:CRJ9 CRJ1000:CRJX
J3Cub:J3 DR400:DR40 C130:C130 UH-1:UH1 Concorde:CONC Tu-134:T134 PC-9M:PC9
f16:F16 Mirage-2000:MIR2 MiG-21:MG21 F-15:F15 F-4:F4
223:BCS3 339:A339 359:A359 717:B712 727-230:B722 733:B733 734:B734 735:B735 736:B736 738:B738 739:B739
744:B744 74F:B744 74N:B748 74Y:B744 767:B763 76Y:B763 77F:B77L 77L:B77L 77W:B77W 788:B788 789:B789
737-100:B731 737-200:B732 737-300:B733 737-800:B738 747-200:B742 747-400:B744 747-8i:B748
757-200:B752 757-300:B753 767-300:B763 777-200:B772 777-200ER:B772 777-200LR:B77L 777-200F:B77L 777-300:B773
A320-200-CFM:A320 A320-200-IAE:A320 A320neo-CFM:A20N A320neo-PW:A20N 737-600:B736 737-700:B737 737-900:B739
777-300ER:B77W 787-8:B788 AB6:A306 A300-600:A306 A340-600:A346 A380:A388 AT4:AT45 AT7:AT72
ATR-72-500:AT75 BAE146-300:B463 Bae146-200:B462 BAe-125:H25B Bombardier-Challenger:CL60
Beechcraft-King-Air:BE20 beech-200:BE20 beech99:BE99 Cessna-421-Golden-Eagle:C421 Cessna337:C337
Cessna208Caravan:C208 Cessna-208-Caravan:C208 Cessna-208B:C208 Citation-Bravo:C550 CitationX:C750
Cessna-180:C180 Cessna-195:C195 Cessna-210:C210 c172:C172 c177:C177 c182:C182 c182rg:C82R
c310:C310 c310u3a:C310 Piper-PA-28:PA28 pa-28:PA28 Piper-PA-23:PA23 Piper-PA-32:PA32
Cub:J3 DH3:DH8C DH4:DH8D DH7:DHC7 DHT:DHC6 Diamond-Da42:DA42 CR2:CRJ2 CR7:CRJ7 CR9:CRJ9
E70:E170 E90:E190 E95:E195 ERJ145:E145 Embraer-Legacy:E35L Fokker-100:F100 Fokker-50:F50
Fokker-70:F70 SF3:SF34 Saab-2000:SB20 M11:MD11 MD90:MD90 b1900d:B190 JS41:JS41
`.trim().split(/\s+/).map(pair => pair.toLowerCase().split(':')));
const typeKey = name => name.toLowerCase().replace(/[-_ ]/g, '');
const normalizedTypes = new Map(Object.entries(typeAliases).map(([key, value]) => [typeKey(key), value.toUpperCase()]));
const fleetTypes = new Set('A310 A318 A319 A320 A321 A332 A333 A342 A343 A345 A346 A359 A35K A388 B772 B77L B77W B788 B789 B78X B738 B739 C172 C177 C182 C208 C310 C337 C421 CL60 DA42 DR40 JS41 PA28'.split(' '));
export function typeFor(family, set = family, explicit = '') {
  for (const raw of [explicit, set, family]) {
    if (typeAliases[(raw || '').toLowerCase()]) return typeAliases[raw.toLowerCase()].toUpperCase();
    const name = posix.basename(raw || '').replace(/(?:-set)?\.xml$/i, '');
    if (/[-_ ]family$/i.test(name)) continue; // a family folder alone is ambiguous (CRJ700-family = CRJ7/9/X)
    const variant = name.match(/^(?:MD[-_ ]?(81|82|83|87|88)|DHC[-_ ]?8[-_ ]?([1234])00|(?:BAe[-_ ]?146|BAe146)[-_ ]?([123])00|CRJ[-_ ]?(700|900|1000))(?:LR|ER)?(?:[-_ ]|$)/i);
    if (variant) return variant[1] ? 'MD' + variant[1] : variant[2] ? 'DH8' + 'ABCD'[Number(variant[2]) - 1] :
      variant[3] ? 'B46' + variant[3] : {700: 'CRJ7', 900: 'CRJ9', 1000: 'CRJX'}[variant[4]];
    if (fleetTypes.has(name.toUpperCase())) return name.toUpperCase();
    if (normalizedTypes.has(typeKey(name))) return normalizedTypes.get(typeKey(name));
  }
  return null;
}

// Variant directory hints take precedence over a broad family alias.
export function typeForOrigin(origin, set = '') {
  const parts = origin.split('/');
  const familyIndex = parts.indexOf('Aircraft') + 1;
  const family = parts[familyIndex] || '';
  for (const part of parts.slice(familyIndex + 1, -1).reverse()) {
    const hint = part.replace(/^liveries[-_]?/i, '');
    const type = typeFor('', hint);
    if (type) return type;
  }
  return typeFor(family, set || family);
}

// Only positively identified non-designated experimental types belong here.
const noDesignator = new Set(['convairxfy1pogo', 'bv170']);
export function typeSkipReason(origin) {
  const parts = origin.split('/');
  return noDesignator.has(typeKey(parts[parts.indexOf('Aircraft') + 1] || ''))
    ? 'no ICAO designator' : 'unknown or ambiguous aircraft type';
}

const normalize = name => name.normalize('NFKD').toLowerCase().replace(/[^a-z0-9]/g, '');
const operators = new Map();
for (const [code, name] of Object.entries(operatorNames)) {
  for (const key of [normalize(name), normalize(name.replace(/ (?:airlines?|air lines|airways)$/i, ''))]) {
    operators.set(key, operators.has(key) && operators.get(key) !== code ? null : code);
  }
}
for (const [name, code] of Object.entries({
  aegean: 'AEE', asiana: 'AAR', avianca: 'AVA', cebu: 'CEB', chinaeastern: 'CES', chinasouthern: 'CSN',
  scandinavianairlines: 'SAS', sunair: 'SUS', philippineairlines: 'PAL', philippines: 'PAL', southafrican: 'SAA',
  easyjet: 'EZY', jetstar: 'JST', olympic: 'OAL', etihad: 'ETD', swiss: 'SWR', turkish: 'THY',
  egyptair: 'MSR', gulfair: 'GFA', mea: 'MEA', airberlin: 'BER', dragonair: 'HDA', pegasus: 'PGT',
  aircorsica: 'CCM', airmalta: 'AMC', adria: 'ADR', aircalin: 'ACI', fedex: 'FDX', fedexfeeder: 'FDX',
})) operators.set(name, code);

export function operatorFor(name, metadata = '') {
  const explicit = ['operator-icao', 'airline-icao', 'icao-airline', 'aircraft-operator'].flatMap(tag => tags(metadata, tag));
  if (explicit.length) return explicit.every(code => code.toUpperCase() === explicit[0].toUpperCase()) &&
    /^[a-z]{3}$/i.test(explicit[0]) ? explicit[0].toUpperCase() : null;
  const paint = /<livery(?:\s[^>]*)?>([\s\S]*?)<\/livery>/i.exec(metadata)?.[1] ?? '';
  const names = tags(paint, 'name');
  const matches = new Set();
  for (const label of names.length ? names : [name]) {
    const words = label.toLowerCase().match(/[a-z0-9]+/g) || [];
    for (const word of words) {
      const code = word.toUpperCase();
      if (Object.hasOwn(operatorNames, code)) matches.add(code);
      for (const [icao, iata] of Object.entries(flightPrefixes))
        if (code === iata) matches.add(icao);
    }
    const exact = operators.get(normalize(label));
    if (exact) matches.add(exact);
    for (let start = 0; start < words.length; start++) {
      for (let end = start + 1; end <= words.length; end++) {
        const known = operators.get(words.slice(start, end).join(''));
        if (known) matches.add(known);
      }
    }
  }
  if (matches.size === 1) return [...matches][0];
  return null;
}

// Only explicit private/default/registration identities become type paints.
// Unrecognized airline names remain ambiguous and must not become fallback paints.
export function isTypePaint(name, metadata = '') {
  if (/<(?:operator-icao|airline-icao|icao-airline|aircraft-operator|airline|operator)(?:\s|>)/i.test(metadata)) return false;
  const paint = /<livery(?:\s[^>]*)?>([\s\S]*?)<\/livery>/i.exec(metadata)?.[1] ?? '';
  const labels = tags(paint, 'name');
  return (labels.length ? labels : [name]).every(label =>
    /^(?:private|generic|default|blank|white|unmarked|factory|GA)(?:[ _-].*)?$/i.test(label) ||
    /^(?:N[0-9]{1,5}[A-Z]{0,2}|[A-Z]{1,2}-[A-Z]{3,5})(?:[ _].*)?$/i.test(label));
}

async function fetchBytes(url, limit = 16 * 1024 ** 2) {
  for (let attempt = 0; ; attempt++) {
    let response;
    try {
      response = await fetch(url, { redirect: 'error', signal: AbortSignal.timeout(45000) });
    } catch (error) {
      // 12-20: one svn.code.sf.net connect timeout killed the whole run after 2 min; retry network errors too.
      if (attempt >= 5) throw error;
      await delay(Math.min(60000, 2000 * 2 ** attempt));
      continue;
    }
    if (attempt < 3 && (response.status === 429 || response.status >= 500)) {
      await response.body.cancel();
      await delay(Math.min(60000, 1000 * (Number(response.headers.get('retry-after')) || 2 ** attempt)));
      continue;
    }
    if (!response.ok || Number(response.headers.get('content-length')) > limit) {
      await response.body.cancel();
      throw Error('Source read failed (' + response.status + '): ' + url);
    }
    const chunks = [];
    let size = 0;
    for await (const chunk of response.body) {
      if ((size += chunk.length) > limit) throw Error('Source exceeds byte limit: ' + url);
      chunks.push(chunk);
    }
    return { bytes: Buffer.concat(chunks, size), next: response.headers.get('x-next-page') };
  }
}

export function catalog(source) {
  const { repo, rev } = sources[source], fg = source === 'fgdata';
  const svn = repo + '/!svn/rvr/' + rev + '/trunk/';
  const urlPath = path => path.split('/').map(encodeURIComponent).join('/');
  const read = async file => (await fetchBytes(fg
    ? api + 'files/' + encodeURIComponent(file) + '/raw?ref=' + rev
    : svn + urlPath(file))).bytes;
  async function list(dir, recursive = false) {
    const files = [];
    if (fg) {
      for (let page = '1'; page;) {
        const query = new URLSearchParams({ path: dir, ref: rev, recursive, per_page: '100', page });
        const result = await fetchBytes(api + 'tree?' + query);
        for (const row of JSON.parse(result.bytes)) files.push(row.path + (row.type === 'tree' ? '/' : ''));
        page = result.next;
      }
    } else {
      const xml = (await fetchBytes(svn + urlPath(dir) + '/')).bytes.toString();
      if (!xml.includes('Revision ' + rev + ':')) throw Error('Unexpected FGAddon directory revision');
      for (const [, link] of xml.matchAll(/<li><a href="([^"]+)"/g)) {
        if (link !== '../') files.push(dir + '/' + decodeURIComponent(link));
      }
    }
    return files.sort();
  }
  return { read, list };
}

async function discover(source, airframe) {
  const { list, read } = catalog(source), fg = source === 'fgdata', groups = [];
  if (fg) {
    const [readme, licence] = await Promise.all(fgEvidence.map(read));
    if (!readme.includes('licensed under the GNU GPL') || licenceFor([licence.toString()]) !== 'GPL-2.0-only')
      throw Error('Unexpected FGData licence');
  }
  for (const dir of await list(fg ? 'AI/Aircraft' : 'Aircraft')) {
    if (!dir.endsWith('/')) continue;
    const root = dir.slice(0, -1), family = posix.basename(root);
    if (airframe && family.toLowerCase() !== airframe.toLowerCase()) continue;
    const files = await list(root, fg), items = [];
    if (fg) {
      for (const model of files.filter(file => posix.dirname(file) === root && /\.xml$/i.test(file))) {
        const stem = posix.basename(model, '.xml');
        const variant = /^(757-\d00|[A-Z0-9]{3,4})-/i.exec(stem)?.[1];
        const prefix = stem.startsWith(family + '-') ? family : variant || stem.split('-')[0];
        const name = stem.slice(prefix.length + 1);
        if (name && !/^(main|default|set|fallback)(-|$)/i.test(name))
          items.push({ model, name, type: typeFor(family, prefix) });
      }
    } else {
      const models = files.find(file => /^models\/$/i.test(file.slice(dir.length)));
      const modelFiles = models ? await list(models.slice(0, -1)) : [];
      const sets = files.filter(file => /-set\.xml$/i.test(file));
      const setModels = new Map();
      async function exteriorSet(type) {
        if (!type) return null;
        const candidates = sets.filter(file => typeFor(family, posix.basename(file, '-set.xml')) === type);
        const paths = new Map();
        for (const file of candidates) {
          if (!setModels.has(file)) {
            const xml = normalizeModelXml((await read(file)).toString());
            const models = [...xml.matchAll(/<model(?:\s[^>]*)?>([\s\S]*?)<\/model>/gi)]
              .flatMap(match => tags(match[1], 'path')).filter(path => /\.(?:xml|ac)$/i.test(path));
            setModels.set(file, models.length === 1 ? models[0] : null);
          }
          const model = setModels.get(file);
          if (!model) return null;
          paths.set(model, file);
        }
        return paths.size === 1 ? [...paths.values()][0] : null;
      }
      async function paints(paintDir, suffix, depth = 0) {
        const variants = sets.filter(file => posix.basename(file, '-set.xml').endsWith(suffix === '-F' ? 'F' : suffix));
        const matching = variants.filter(file => modelFiles.includes(models + posix.basename(file, '-set.xml') + '.xml'));
        const set = variants.length === 1 ? variants[0] : matching.length === 1 ? matching[0] : null;
        for (const livery of await list(paintDir.slice(0, -1))) {
          files.push(livery);
          if (livery.endsWith('/') && depth < 3) {
            const leaf = posix.basename(livery);
            const variant = { CFM: '-200-CFM', IAE: '-200-IAE', 'CFM-NEO': 'neo-CFM', 'PW-NEO': 'neo-PW' }[leaf];
            await paints(livery, variant ?? (suffix || '-' + leaf), depth + 1);
          }
          if (/\.xml$/i.test(livery)) {
            const type = typeForOrigin(livery, set ? posix.basename(set, '-set.xml') : '');
            items.push({ set: set || await exteriorSet(type), livery, name: posix.basename(livery, '.xml'), type });
          }
        }
      }
      for (const paintDir of [...files, ...modelFiles].filter(file => file.endsWith('/') &&
          /^liveries(?:[-_].*)?$/i.test(posix.basename(file)))) await paints(paintDir, posix.basename(paintDir).slice(8));
      files.push(...modelFiles);
    }
    if (items.length) groups.push({ source, root, notices: files.filter(file => !file.endsWith('/') &&
      notice.test(posix.basename(file)) && !/\.(?:pdf|html|xml|rtf)$/i.test(file)), items });
  }
  return groups;
}

async function json(file) {
  if ((await stat(file)).size > 32 * 1024 ** 2) throw Error('JSON exceeds byte limit: ' + file);
  return JSON.parse(await readFile(file, 'utf8'));
}

export async function convertGroup({ source, root, notices, items }, out, fleet, report, readSource) {
  const fg = source === 'fgdata', read = readSource ?? catalog(source).read, reference = new Map();
  const texts = new Map(), cacheLimit = 16 * 1024 ** 2;
  let activeLicence;
  let cached = 0;
  async function load(file) {
    if (!file.startsWith(root + '/')) throw skip('source reference outside airframe');
    const bytes = texts.get(file) ?? await read(file);
    const modelText = /\.(?:ac|xml)$/i.test(file);
    if (modelText && activeLicence) {
      const content = bytes.toString();
      if (banned.test(content) ||
          licenceFor(tags(content, 'license').concat(tags(content, 'licence')), activeLicence) !== activeLicence)
        throw skip('excluded source or licence in ' + file);
    }
    if (!texts.has(file) && (modelText || notice.test(posix.basename(file))) && cached + bytes.length <= cacheLimit) {
      cached += bytes.length;
      texts.set(file, bytes);
    }
    return bytes;
  }
  const references = (type, licence) => {
    const key = type + ':' + licence;
    if (!reference.has(key)) reference.set(key, {});
    return reference.get(key);
  };
  const completed = new Map();
  for (const item of items) {
    try {
      const result = await json(join(out, 'assets', item.id, 'result.json'));
      if (result.id !== item.id || result.status !== 'done') throw Error('Invalid completion receipt: ' + item.id);
      completed.set(item.id, result);
      if (result.base) references(result.entry.type, result.licence)[result.layout] = {
        id: result.id, textures: result.textureSources,
      };
    } catch (error) { if (error.code !== 'ENOENT') throw error; }
  }
  for (const item of items) {
    const { id, type, livery, set, name } = item, origin = livery || item.model;
    const row = { id, source, origin, type };
    let stage;
    activeLicence = null;
    try {
      if (completed.has(id)) {
        report({ ...completed.get(id), resumed: true });
        continue;
      }
      if (!type) throw skip(typeSkipReason(origin));
      const metadata = normalizeModelXml((await load(origin)).toString());
      if (banned.test(metadata)) throw skip('excluded source or licence');
      const operator = row.operator = operatorFor(name, metadata);
      if (!operator && !isTypePaint(name, metadata)) throw skip('unknown operator');
      if (operator && fleet.includes(type + ':' + operator)) throw skip('already in fleet index');
      const evidence = new Set(fg ? fgEvidence : []);
      let setXml = '', model = item.model, config = set;
      while (config && !model) {
        if (evidence.has(config) || evidence.size >= 8) throw skip('recursive aircraft set');
        evidence.add(config);
        const xml = normalizeModelXml((await load(config)).toString());
        setXml += xml;
        model = [...xml.matchAll(/<model(?:\s[^>]*)?>([\s\S]*?)<\/model>/gi)].flatMap(match => tags(match[1], 'path'))
          .find(path => /\.(?:xml|ac)$/i.test(path));
        if (model && !/^(?:Aircraft|AI)\//.test(model)) model = posix.join(posix.dirname(config), model);
        const include = /<PropertyList\s[^>]*\binclude="([^"]+)"/i.exec(xml)?.[1];
        config = include && posix.join(posix.dirname(config), include);
      }
      if (!model) throw skip('missing exterior model');
      const claims = tags(metadata, 'license').concat(tags(metadata, 'licence'));
      let inherited = fg ? 'GPL-2.0-only' : null;
      const authors = tags(metadata, 'author').concat(tags(metadata, 'livery-author'));
      for (const [, file, author] of metadata.matchAll(/^\s*#+\s+([^\s]+\.xml)\s+-\s+([^#\r\n]+)/gim)) {
        if (file === posix.basename(origin)) authors.push(author.trim());
      }
      async function auditNotices(paths) {
        for (const file of notices.filter(file => !evidence.has(file) && paths.some(p =>
          /\.licen[sc]e$/i.test(file) ? p === file.replace(/\.licen[sc]e$/i, '') : p.startsWith(posix.dirname(file) + '/')))) {
          const content = (await load(file)).toString();
          evidence.add(file);
          if (banned.test(content)) throw skip('excluded source or licence in ' + file);
          if (/^(?:copying|licen[sc]e)(?:$|[._ -])|\.licen[sc]e$/i.test(posix.basename(file))) {
            const grant = licenceFor([content]);
            if (!grant || (inherited && grant !== inherited)) throw skip('unknown or conflicting licence in ' + file);
            inherited = grant;
          }
          if (/^(?:authors?|credits?)(?:$|[._ -])/i.test(posix.basename(file))) {
            for (const line of content.split(/\r?\n/)) {
              const [name, role] = line.split(/\s+-\s+/, 2);
              if (role && /liver(y|ies)|texture|paint/i.test(role)) authors.push(name.trim());
            }
          }
        }
      }
      if (banned.test(setXml)) throw skip('excluded source or licence');
      await auditNotices([origin, model]);
      const licence = row.licence = licenceFor(claims, inherited);
      if (item.airframe && !['GPL-2.0-or-later', 'GPL-2.0-only'].includes(licence)) throw skip('airframes require GPL-2.0');
      if (!inherited || licence !== inherited) throw skip('unknown or conflicting licence');
      activeLicence = licence;
      const shared = references(type, licence);
      const { convert } = await import('./convert-fg.mjs');
      stage = await mkdtemp(join(out, '.stage-'));
      const credit = await convert(load, stage, { ...sources[source], model, type, livery, licence, asset: id,
        bindLivery: !fg, airframe: item.airframe, white: item.white, ignorePath: fg ? undefined : /(?:^|\/)(?:Effects|Ground|FlightDeck|Human|Floats|Marker|Airport|Pushback|Tug|GPU|Stairs)(?:\/|[-.])/i,
        label: type + ' ' + name, evidence, shared, audit: async (paths, textures) => {
          await auditNotices([...paths]);
          evidence.forEach(file => paths.add(file));
          if (inherited !== licence) throw skip('conflicting texture licence');
          if (fg) {
            const paint = tags(metadata, 'texture-path')[0];
            const prefix = paint && posix.join(posix.dirname(model), paint) + '/';
            const used = textures.filter(file => prefix && file.startsWith(prefix));
            if (!used.length) throw skip('no exterior paint override');
            for (const file of used) {
              const query = new URLSearchParams({ path: file, ref_name: sources.fgdata.rev, per_page: '100' });
              for (const commit of JSON.parse((await fetchBytes(api + 'commits?' + query)).bytes)) {
                if (commit.author_name && !/clean history/i.test(commit.title)) authors.push(commit.author_name);
              }
            }
            authors.push('FlightGear contributors');
          }
          if (!authors.length) throw skip('no livery attribution');
          return [...authors, ...tags(setXml, 'author')];
        } });
      const { layout, textures, materials, dims } = credit.shared, base = shared[layout];
      const prefix = 'assets/' + id + '/';
      const swaps = size => Object.fromEntries(materials.flatMap((slot, index) =>
        slot < 0 || !base || base.textures[slot] === textures[slot] ? [] : [['paint-' + index, prefix + 'paint' + slot + '.' + size + '.ktx2']]));
      const result = { ...row, ...(item.airframe && { airframe: true, white: item.white }), status: 'done', layout, credits: prefix + 'credits.json',
        storageBytes: credit.outputs.reduce((sum, file) => sum + file.bytes, 0),
        textureBytes: credit.outputs.filter(file => file.file.endsWith('.ktx2')).reduce((sum, file) => sum + file.bytes, 0),
        entry: { type, ...(!operator && { typePaint: true }), family: item.airframe && item.white ? id : type.toLowerCase(), airline: operator, label: credit.label,
          span_m: dims.span, length_m: dims.L, base: base?.id || id, textures: swaps(1024), lodTextures: swaps(512) } };
      if (!base) {
        result.base = { file: prefix + id + '-lod0.gltf', lodFile: prefix + id + '-lod1.gltf' };
        result.textureSources = textures;
      }
      const converted = join(stage, licence, id);
      // Publishing the receipt with the assets makes a crash before the manifest write resumable.
      await writeFile(join(converted, 'result.json'), JSON.stringify(result));
      await rename(converted, join(out, 'assets', id));
      if (!base) shared[layout] = { id, textures };
      report(result);
    } catch (error) {
      report({ ...row, status: error.skip ? 'skipped' : 'failed', reason: error.message });
    } finally {
      if (stage && dirname(await realpath(stage)) === out) await rm(stage, { recursive: true });
    }
  }
}

async function main() {
  const { values } = parseArgs({ options: {
    out: { type: 'string' }, jobs: { type: 'string' }, sample: { type: 'string' },
    source: { type: 'string' }, airframe: { type: 'string' }, 'fleet-index': { type: 'string' },
  } });
  const maxJobs = Math.max(1, Math.floor(availableParallelism() / 2));
  const jobs = Number(values.jobs ?? Math.min(maxJobs, Math.max(1, Math.floor(freemem() / 512e6))));
  const limit = values.sample === undefined ? Infinity : Number(values.sample);
  if (!values.out || (values.source && !Object.hasOwn(sources, values.source)) ||
      !Number.isSafeInteger(jobs) || jobs < 1 || (values.sample !== undefined && (!Number.isSafeInteger(limit) || limit < 1)))
    throw Error('Usage: node dev/livery-batch.mjs --out DIR [--jobs N] [--sample N] [--source fgdata|fgaddon] [--airframe NAME] [--fleet-index FILE]');
  const repo = await realpath(fileURLToPath(new URL('../../', import.meta.url)));
  async function outputPath(path) {
    let actual;
    try { actual = await realpath(path); }
    catch (error) {
      if (error.code !== 'ENOENT' || dirname(path) === path) throw error;
      actual = join(await outputPath(dirname(path)), posix.basename(path.replaceAll('\\', '/')));
    }
    const fromRepo = relative(repo, actual);
    if (!fromRepo || (!isAbsolute(fromRepo) && fromRepo !== '..' && !/^\.\.[\\/]/.test(fromRepo)))
      throw Error('Output must be outside the repository');
    return actual;
  }
  const out = await outputPath(resolve(values.out));
  const priority = constants.priority.PRIORITY_BELOW_NORMAL;
  if (getPriority() < priority) setPriority(priority);
  const lock = createServer();
  const lockId = 'fg-livery-' + hash('sha256', out.toLowerCase()).slice(0, 24);
  await new Promise((ok, fail) => lock.once('error', fail).listen(
    process.platform === 'win32' ? '\\\\.\\pipe\\' + lockId : '\0' + lockId, ok));
  let ticker;
  try {
    await mkdir(join(out, 'assets'), { recursive: true });
    if (await realpath(join(out, 'assets')) !== join(out, 'assets')) throw Error('Expected assets directly under OUT');
    const index = await json(values['fleet-index'] ?? new URL('../models/fleet/index.json', import.meta.url));
    const fleet = [...new Set(Object.entries(index.assets).map(([key, value]) =>
      value.type + ':' + (value.airline || index.liveryIdentities?.[key] || '')))];
    const start = Date.now(), results = new Map(), previous = new Map();
    const manifestPath = join(out, 'manifest.json');
    try { for (const row of (await json(manifestPath)).items) previous.set(row.id, row); }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
    let total;
    function heartbeat() {
      const counts = { done: 0, failed: 0, skipped: 0, resumed: 0 };
      for (const row of results.values()) { counts[row.status]++; if (row.resumed) counts.resumed++; }
      const rate = (results.size - counts.resumed) / Math.max(0.001, (Date.now() - start) / 1000);
      const eta = total === results.size ? '0s' : total === undefined || !rate ? 'unknown' : Math.ceil((total - results.size) / rate) + 's';
      const line = `${new Date().toISOString()} done=${counts.done} failed=${counts.failed} skipped=${counts.skipped} resumed=${counts.resumed} rate=${rate.toFixed(2)}/s eta=${eta} rss=${process.memoryUsage.rss()}B`;
      console.log(line);
      return writeFile(join(out, 'heartbeat.log'), line + '\n', { flag: 'a' });
    }
    ticker = setInterval(() => heartbeat().catch(error => { console.error(error.message); process.exitCode = 1; }), 10000);
    const groups = [];
    for (const source of values.source ? [values.source] : Object.keys(sources)) groups.push(...await discover(source, values.airframe));
    const military = /^(?:F16|MIR2|MG21|F15|F4)$/;
    groups.sort((a, b) => Number(a.items.some(item => military.test(item.type))) -
      Number(b.items.some(item => military.test(item.type))));
    let remaining = limit;
    for (const group of groups) {
      const candidates = limit !== Infinity && group.source === 'fgdata' ? group.items.filter(item => {
        const operator = operatorFor(item.name);
        return item.type && (operator ? !fleet.includes(item.type + ':' + operator) : isTypePaint(item.name));
      }) : group.items;
      group.items = candidates.slice(0, remaining);
      remaining -= group.items.length;
      for (const item of group.items) item.id = 'fg-' + hash('sha256', group.source + ':' + (item.livery || item.model)).slice(0, 24);
    }
    total = groups.reduce((sum, group) => sum + group.items.length, 0);
    if (!total) throw Error('No livery descriptors matched the selected catalog');
    const queue = groups.filter(group => group.items.length);
    const workers = Array.from({ length: Math.min(jobs, queue.length) }, async () => {
      for (let group; (group = queue.shift());) {
        await new Promise(ok => {
          const worker = new Worker(new URL(import.meta.url), { workerData: { group, out, fleet } });
          let reason = 'worker terminated before reporting';
          worker.on('message', row => results.set(row.id, row));
          worker.once('error', error => { reason = error.message; });
          worker.once('exit', () => {
            for (const item of group.items) if (!results.has(item.id)) results.set(item.id, {
              id: item.id, origin: item.livery || item.model, source: group.source, status: 'failed', reason,
            });
            ok();
          });
        });
      }
    });
    await Promise.all(workers);
    for (const [id, row] of results) previous.set(id, row);
    const items = [...previous.values()].sort((a, b) => a.id.localeCompare(b.id));
    const v2 = { version: 2, bases: {}, assets: {} };
    for (const row of items.filter(row => row.status === 'done')) {
      if (row.base) v2.bases[row.id] = row.base;
      v2.assets[row.id] = row.entry;
    }
    for (const [path, data] of [[manifestPath, { version: 1, sources, items }], [join(out, 'index.json'), v2]]) {
      await writeFile(path + '.next', JSON.stringify(data, null, 2) + '\n');
      await rename(path + '.next', path);
    }
    await heartbeat();
    if ([...results.values()].some(row => row.status === 'failed')) process.exitCode = 1;
  } finally {
    clearInterval(ticker);
    lock.close();
  }
}

if (!isMainThread && workerData?.group)
  await convertGroup(workerData.group, workerData.out, workerData.fleet, row => parentPort.postMessage(row));
else if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) await main();
