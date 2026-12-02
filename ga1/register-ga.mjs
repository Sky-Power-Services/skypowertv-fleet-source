import { readFile, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';

const root = new URL('../models/fleet/', import.meta.url);
export const GA_SOURCES = [
  { type: 'C172', family: 'c172p', repo: 'c172p-team/c172p', rev: '66ae50bd092ab2487caea3f53fbee7640920cdb9',
    version: '2020.5.1-git', label: 'Cessna 172P',
    authors: 'David Megginson; onox; ludomotico; Gilberto Agostinho; Fernando Barbosa; Wayne Bragg; Daniel Dubreuil; Jonathan Redpath; Tuomas Kuosmanen; Anders Gidenstam; Waldo Kitty; Jonathan Schellhase; Juan Vera del Campo; algefaen; Horacio; D-ECHO; Jarl Arntzen; Benedikt Hallinger; Sascha Reißner; Josh Davidson' },
  { type: 'C152', family: 'c152', repo: 'FGMEMBERS/c152', rev: 'b8286b92050c4b77050ea262f6d2dedcc587b219',
    version: '2017.1', label: 'Cessna 152 II', authors: 'Adrián Fernández (awall086); Gilberto Agostinho; Wayne Bragg' },
];

export async function registerGA() {
  const index = JSON.parse(await readFile(new URL('index.json', root), 'utf8'));
  const credits = JSON.parse(await readFile(new URL('credits.json', root), 'utf8'));
  for (const source of GA_SOURCES) {
    const key = 'white-' + source.family + '-ga1', file = `ga1/ga1-${source.family}-r3-lod0.gltf`;
    const text = await readFile(new URL(file, root), 'utf8');
    const gltf = JSON.parse(text), dims = gltf.extras.livesfo.dims;
    index.assets[key] = { type: source.type, family: source.family, airline: null, file,
      selector: source.family + '/generic-white', span_m: dims.span, length_m: dims.L,
      manufacturer: 'Cessna', label: source.label, sha256: createHash('sha256').update(text).digest('hex'),
      lodFile: `ga1/ga1-${source.family}-r3-lod1.gltf` };
    index.types[source.type] = { ...(index.types[source.type] || {}), white: key, span_m: dims.span, length_m: dims.L, liveries: {} };
    // Do not leave a legacy family alias ahead of this exact type.
    if (index.typeAliases) delete index.typeAliases[source.type];
    const credit = { asset: key, label: source.label, upstream: { id: source.family + '-ga1', licences: ['gpl-2.0-only'],
      authored: false, copyright: source.authors, sources: [{ id: source.family, repo: source.repo,
        url: 'https://github.com/' + source.repo, rev: source.rev, version: source.version, licence: 'gpl-2.0-only',
        authors: source.authors, evidence: 'Repository LICENSE contains GPL version 2; no later-version grant established.',
        notices: ['COPYING', 'CREDITS.md'], source: `https://github.com/${source.repo}/tree/${source.rev}` }] },
      livery: { note: 'Neutral unmarked white materials; no upstream texture or registration artwork included.' } };
    const old = credits.findIndex(c => c.asset === key);
    if (old >= 0) credits[old] = credit; else credits.push(credit);
  }
  await writeFile(new URL('index.json', root), JSON.stringify(index, null, 2) + '\n');
  await writeFile(new URL('credits.json', root), JSON.stringify(credits, null, 2) + '\n');
}
if (process.argv[1]?.endsWith('register-ga.mjs')) await registerGA();
