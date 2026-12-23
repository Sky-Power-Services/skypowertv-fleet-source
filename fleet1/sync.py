# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Mirror GPL assets without network access. uv run tools/fleet/sync.py --source <fleet>.

Hashes are checked before and after copying, in 1 MiB chunks. Generated white
variants deliberately contain no airline paint. Asset JSON is small (<100 MB).
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[2]
OPERATORS = dict(zip(
    'alaska american delta united southwest jetblue air-canada breeze copa spirit allegiant sun-country westjet bahamas avianca'.split(),
    'ASA AAL DAL UAL SWA JBU ACA MXY CMP NKS AAY SCX WJA BHS AVA'.split()))
TYPE_NAMES = {'e75l': 'E75L', 'crj200': 'CRJ2', 'crj900': 'CRJ9', 'b763f': 'B763', 'b762f': 'B762', 'b744f': 'B744', 'b748f': 'B748', 'b77f': 'B77L'}


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def safe_path(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f'Path outside asset root: {relative}')
    return path


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def sync(source, dest):
    served = json.loads((source / 'SERVED.json').read_text(encoding='utf-8'))
    files = {}
    for asset in served['assets'].values():
        for name, sha in asset['files'].items():
            if name in files and files[name] != sha:
                raise ValueError(f'Conflicting hash: {name}')
            files[name] = sha
    total = sum(safe_path(source / 'm', n).stat().st_size for n in files)
    print(f'Inventory: {len(files)} files, {total} bytes; sequential streamed verification', flush=True)
    for i, (name, sha) in enumerate(files.items(), 1):
        src, target = safe_path(source / 'm', name), safe_path(dest, name)
        if src.stat().st_size > 1024**3:
            raise ValueError(f'File exceeds 1 GiB; approval needed: {name}')
        if digest(src) != sha:
            raise ValueError(f'Source SHA-256 mismatch: {name}')
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or digest(target) != sha:
            shutil.copyfile(src, target)
        if digest(target) != sha:
            raise ValueError(f'Copied SHA-256 mismatch: {name}')
        if i % 100 == 0:
            print(f'Verified {i}/{len(files)}', flush=True)
    index = {'version': 1, 'source': 'https://github.com/Sky-Power-Services/skypowertv-fleet-source',
             'assets': {}, 'types': {}, 'airlines': {}, 'operators': {k: None for k in 'NKS JBU SWA AAL DAL UAL AAY FFT SCX MXY WJA ACA CMP BHS EJA'.split()}}
    credits = []
    for key, asset in served['assets'].items():
        variants = []
        for name in asset['files']:
            if name.endswith('.gltf'):
                g = json.loads((dest / name).read_text(encoding='utf-8'))
                tris = sum(g['accessors'][p['indices']]['count'] // 3 for m in g['meshes'] for p in m['primitives'] if 'indices' in p)
                variants.append((tris, name, g))
        _, name, g = max(variants, key=lambda v: (v[0], v[1]))
        meta = g['extras']['livesfo']
        reverse = served.get('reverse', {}).get(key, {})
        family = meta['airframe']
        icao = reverse.get('type') or TYPE_NAMES.get(family, family.split('-')[0].upper())
        icao = {'BCS1': 'A221', 'BCS3': 'A223'}.get(icao, icao)
        airline = reverse.get('airline')
        if not airline:
            airline = OPERATORS.get(meta['livery'])
            if not airline:
                airline = next((v for k, v in OPERATORS.items() if key.endswith('-' + k)), None)
        # The task explicitly requests a generic Frontier fallback, even though
        # this newer mirror contains reverse-painted FFT derivatives.
        if airline == 'FFT':
            airline = None
        record = {'type': icao, 'family': family, 'airline': airline, 'file': name,
                  'selector': asset['selector'], 'span_m': meta['dims']['span'], 'length_m': meta['dims']['L'],
                  'manufacturer': asset['label'].split()[0], 'label': asset['label'], 'sha256': asset['files'][name]}
        index['assets'][key] = record
        index['types'].setdefault(icao, {'family': family, 'span_m': record['span_m'], 'length_m': record['length_m'], 'liveries': {}})
        if airline:
            index['types'][icao]['liveries'].setdefault(airline, key)
            index['airlines'].setdefault(airline, []).append(key)
            if airline in index['operators']:
                index['operators'][airline] = airline
        if 'white' not in index['types'][icao]:
            white_name = 'a/white-' + icao.lower() + '.gltf'
            white = json.loads(json.dumps(g))
            for m in white.get('materials', []):
                pbr = m.get('pbrMetallicRoughness', {})
                if 'baseColorTexture' in pbr:
                    pbr.pop('baseColorTexture')
                    pbr['baseColorFactor'] = [0.94, 0.95, 0.96, 1]
                m.pop('emissiveTexture', None)
            white['extras']['livesfo']['livery'] = 'generic-white'
            write_json(dest / white_name, white)
            white_key = 'white-' + icao.lower()
            index['assets'][white_key] = {**record, 'airline': None, 'file': white_name, 'selector': family + '/generic-white', 'sha256': digest(dest / white_name)}
            index['types'][icao]['white'] = white_key
        upstream = meta.get('credits', {})
        if upstream.get('authored') and not upstream.get('sources'):
            # Preserve the authored declaration; do not invent a FlightGear
            # author for the E195-E2. Licence evidence is the source README.
            upstream = {**upstream, 'licences': ['gpl-2.0'], 'sources': [{
                'id': 'authored', 'repo': 'SFO aircraft library',
                'url': index['source'], 'licence': 'gpl-2.0',
                'evidence': 'fleet-source README.md, Licences: library paint maps, records and scripts under the same GPL terms',
                'source': 'library/sfo-aircraft-library'}]}
        credits.append({'asset': key, 'label': asset['label'], 'upstream': upstream, 'livery': reverse})
    # These ICAO aliases share an actual airframe, not a painted lookalike.
    for alias, target in {'E175': 'E75L', 'E75S': 'E75L', 'BCS1': 'A221', 'BCS3': 'A223'}.items():
        if target in index['types']:
            index['types'][alias] = index['types'][target]
    write_json(dest / 'index.json', index)
    write_json(dest / 'credits.json', credits)
    write_json(dest / 'checksums.json', files)
    for licence in ('COPYING', 'COPYING.GPL-3.0'):
        shutil.copyfile(source / 'source' / licence, dest / licence)
    print(f'Complete: {len(index["assets"])} selectors, {len(index["types"])} ICAO types, {len(credits)} credits', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path('fleet'))
    parser.add_argument('--dest', type=Path, default=ROOT / 'web-next/models/fleet')
    args = parser.parse_args()
    if not args.dest.resolve().is_relative_to(ROOT):
        parser.error('Destination must be inside this worktree')
    sync(args.source, args.dest)
