import { readFile, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';

const root = new URL('../models/fleet/', import.meta.url);
export const GA_SOURCES = [
  { type: 'C172', family: 'c172p', repo: 'c172p-team/c172p', rev: '66ae50bd092ab2487caea3f53fbee7640920cdb9',
    version: '2020.5.1-git', label: 'Cessna 172P',
    authors: 'David Megginson; onox; ludomotico; Gilberto Agostinho; Fernando Barbosa; Wayne Bragg; Daniel Dubreuil; Jonathan Redpath; Tuomas Kuosmanen; Anders Gidenstam; Waldo Kitty; Jonathan Schellhase; Juan Vera del Campo; algefaen; Horacio; D-ECHO; Jarl Arntzen; Benedikt Hallinger; Sascha Reißner; Josh Davidson' },
  { type: 'C152', family: 'c152', repo: 'FGMEMBERS/c152', rev: 'b8286b92050c4b77050ea262f6d2dedcc587b219',
    version: '2017.1', label: 'Cessna 152 II', authors: 'Adrián Fernández (awall086); Gilberto Agostinho; Wayne Bragg' },
  { type: 'P28A', family: 'pa28', manufacturer: 'Piper', repo: 'FGMEMBERS/Piper-PA-28',
    rev: 'a00d816bb694720cb8d19b77659c66c0aae07d56', version: '0.1', label: 'Piper PA-28 Cherokee',
    authors: 'Emmanuel Baranger (3D/FDM); 5H1N0B1 (systems)',
    dimensions: 'https://data.ntsb.gov/Docket/Document/docBLOB?FileExtension=.PDF&ID=40356308' },
  { type: 'PC12', family: 'pc12', manufacturer: 'Pilatus', repo: 'FGMEMBERS/PC-12',
    rev: 'f53d372adc5d1d78e4f13a41586f4955588e4a02', version: '0.1', label: 'Pilatus PC-12/47',
    authors: 'Emmanuel Baranger (3D/FDM)',
    dimensions: 'https://github.com/FGMEMBERS/PC-12/blob/f53d372adc5d1d78e4f13a41586f4955588e4a02/README.txt' },
  { type: 'E145', family: 'erj145', manufacturer: 'Embraer', repo: 'FlightGear FGAddon',
    url: 'https://svn.code.sf.net/p/flightgear/fgaddon/branches/release-2024.1/Aircraft/Embraer-ERJ-145/?p=12678',
    rev: '12678', version: '0.6', label: 'Embraer ERJ 145XR',
    authors: 'Emmanuel Baranger (3D/FDM/systems); Buckaroo (FDM); Jonathan Redpath (updates)',
    dimensions: 'https://www.embraer.com/media/2q1d040a/erj-emb-145_apm_140.pdf#page=18' },
];

export async function registerGA(types = GA_SOURCES.map(source => source.type)) {
  if (types.some(type => !GA_SOURCES.some(source => source.type === type))) throw Error('Unknown GA type');
  const index = JSON.parse(await readFile(new URL('index.json', root), 'utf8'));
  const credits = JSON.parse(await readFile(new URL('credits.json', root), 'utf8'));
  for (const source of GA_SOURCES.filter(source => types.includes(source.type))) {
    const key = 'white-' + source.family + '-ga1', file = `ga1/ga1-${source.family}-r3-lod0.gltf`;
    const text = await readFile(new URL(file, root), 'utf8');
    const gltf = JSON.parse(text), dims = gltf.extras.livesfo.dims;
    index.assets[key] = { type: source.type, family: source.family, airline: null, file,
      selector: source.family + '/generic-white', span_m: dims.span, length_m: dims.L,
      manufacturer: source.manufacturer ?? 'Cessna', label: source.label, sha256: createHash('sha256').update(text).digest('hex'),
      ...(source.dimensions && { dimensionSource: source.dimensions }),
      lodFile: `ga1/ga1-${source.family}-r3-lod1.gltf` };
    const prior = index.types[source.type];
    index.types[source.type] = { ...prior, white: key, span_m: dims.span, length_m: dims.L, liveries: prior?.liveries ?? {} };
    // Do not leave a legacy family alias ahead of this exact type.
    if (index.typeAliases) delete index.typeAliases[source.type];
    const credit = { asset: key, label: source.label, upstream: { id: source.family + '-ga1', licences: ['gpl-2.0-only'],
      authored: false, copyright: source.authors, sources: [{ id: source.family, repo: source.repo,
        url: source.url ?? 'https://github.com/' + source.repo, rev: source.rev, version: source.version, licence: 'gpl-2.0-only',
        authors: source.authors, evidence: 'Upstream licence text contains GPL version 2.',
        ...(source.dimensions && { licenceBasis: 'aircraft collection COPYING' }),
        notices: ['COPYING', 'CREDITS.md'], source: source.url ?? `https://github.com/${source.repo}/tree/${source.rev}` }] },
      livery: { note: 'Neutral unmarked white materials; no upstream texture or registration artwork included.' } };
    const old = credits.findIndex(c => c.asset === key);
    if (old >= 0) credits[old] = credit; else credits.push(credit);
  }
  await writeFile(new URL('index.json', root), JSON.stringify(index, null, 2) + '\n');
  await writeFile(new URL('credits.json', root), JSON.stringify(credits, null, 1) + '\n');
}
if (process.argv[1]?.endsWith('register-ga.mjs')) await registerGA(process.argv.length > 2 ? process.argv.slice(2) : undefined);
