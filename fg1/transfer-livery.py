"""Move a livery from a gallery airframe onto one of the player's own airframes.

For every texel of the donor's paint atlas we know the point on the airframe it
colours. That point is matched to the same place on the gallery airframe
(fuselage by station and radius, fin by height and chord, cowls by their box)
and takes the colour of the nearest surface that faces the same way, so a title
can neither cross to the other side nor read backwards.

Usage: python transfer-livery.py jobs.json out-dir (shipped jobs: livery-transfers.json)
A job names the gallery livery (key), the player's painted donor, the donor's
hull materials, and optionally its cowls, winglet tips and half-size maps;
'glass' removes drawn cockpit panes and 'plainCowl' paints the cowls in one colour.
Texture packing needs PAINT_ENCODER_DIR (see encode-paint.mjs).
"""
import json
import os
import subprocess
import sys
from importlib import util
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.spatial import cKDTree

WEB = Path(__file__).resolve().parents[1]
FLEET = WEB / 'models' / 'fleet'
CACHE = WEB.parent / 'tmp' / 'xfer'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
spec = util.spec_from_file_location('livery3c', WEB / 'dev' / 'livery3c-generator.py')
livery3c = util.module_from_spec(spec)
spec.loader.exec_module(livery3c)


def geometry(path):
    CACHE.mkdir(parents=True, exist_ok=True)
    out = CACHE / (Path(path).parent.name + '-' + Path(path).stem + '.geo.json')
    if not out.exists():
        rel = os.path.relpath(path, FLEET).replace('\\', '/')
        subprocess.run(['node', str(WEB / 'dev' / 'livery3c-extract-uv.mjs'), '--out', str(CACHE),
                        out.stem + '=' + rel], check=True, cwd=WEB, stdout=subprocess.DEVNULL, creationflags=NO_WINDOW)
    return json.loads(out.read_text())


def triangles(geo, names):
    tris = [t for p in geo['primitives'] if names is None or p['matName'] in names for t in p['tris'] if t[3]]
    return np.array([t[:3] for t in tris], float), np.array([t[3:] for t in tris], float)


def atlas(pos, uv, size):
    """Surface point and normal for each texel; also the share seen from both sides."""
    P = np.full((size, size, 3), np.nan, np.float32)
    N = np.zeros((size, size, 3), np.float32)
    best = np.zeros((size, size), np.float32)
    left, right = np.zeros((size, size), bool), np.zeros((size, size), bool)
    normal = np.cross(pos[:, 1] - pos[:, 0], pos[:, 2] - pos[:, 0])
    area = np.linalg.norm(normal, axis=1)
    normal /= np.maximum(area, 1e-12)[:, None]
    uv = (uv - np.floor(uv.mean(axis=1) + 1e-6)[:, None]) * size
    for xyz, n, (p, q, r), a in zip(pos, normal, uv, area):
        lo = np.maximum(0, np.floor(np.minimum(np.minimum(p, q), r) - .5)).astype(int)
        hi = np.minimum(size, np.ceil(np.maximum(np.maximum(p, q), r) + .5)).astype(int)
        u, v = q - p, r - p
        det = u[0] * v[1] - u[1] * v[0]
        if (lo >= hi).any() or abs(det) < 1e-6 or a < 1e-9:
            continue
        xs, ys = np.arange(lo[0], hi[0])[None] + .5 - p[0], np.arange(lo[1], hi[1])[:, None] + .5 - p[1]
        s, t = (xs * v[1] - ys * v[0]) / det, (ys * u[0] - xs * u[1]) / det
        box = np.s_[lo[1]:hi[1], lo[0]:hi[0]]
        inside = (s >= -1e-3) & (t >= -1e-3) & (s + t <= 1.001)
        point = xyz[0] + s[..., None] * (xyz[1] - xyz[0]) + t[..., None] * (xyz[2] - xyz[0])
        left[box] |= inside & (point[..., 0] < -.6)
        right[box] |= inside & (point[..., 0] > .6)
        # Where faces share a texel, the larger, better seen one (a hull side) keeps its paint:
        # some hulls carry tiny belly faces stretched over a tenth of the atlas.
        weight = a * (.01 if abs(n[1]) > .75 else 1)
        win = inside & (best[box] < weight)
        P[box][win], N[box][win] = point[win], n
        best[box][win] = weight
    seen = np.isfinite(P[..., 0])
    return P, N, seen, (left & right).sum() / max(1, seen.sum())


class Frame:
    """Fuselage radius and centre, nose, tail, fin edges and cowl box of an airframe."""

    def __init__(self, p, cowl=None, quad=False):
        x, y, z = p.T
        self.z0, z1 = z.min(), z.max()
        L = z1 - self.z0
        cut = (z > self.z0 + .13 * L) & (z < self.z0 + .24 * L) & (abs(x) < .06 * L)
        self.r = np.percentile(abs(x[cut]), 99.5)
        self.top, self.low = np.percentile(y[cut], [99.7, .3])
        self.yc = (self.top + self.low) / 2
        body = (abs(x) < 1.05 * self.r) & (y < self.top + .1 * self.r)
        self.len = np.percentile(z[body], 99.98) - self.z0
        fin = self.fin(p)
        self.tip = np.percentile(y[fin], 99.8)
        self.h = np.linspace(0, 1, 13)
        f = (y[fin] - self.top) / (self.tip - self.top)
        edge = [np.percentile(z[fin][abs(f - h) < .05], [.5, 99.5]) if (abs(f - h) < .05).sum() > 20 else (np.nan, np.nan) for h in self.h]
        self.edge = np.array(edge)
        for i in 0, 1:
            ok = np.isfinite(self.edge[:, i])
            self.edge[:, i] = np.interp(self.h, self.h[ok], self.edge[ok, i])
        self.cowl = None
        p = p if cowl is None else cowl
        near = p[(abs(p[:, 0]) > 1.35 * self.r) & (abs(p[:, 0]) < 4.6 * self.r) & (p[:, 1] < self.yc) & (abs(p[:, 2] - self.z0) > .25 * self.len)]
        if len(near) > 50 and not quad:
            front = np.percentile(near[:, 2], .1)
            lip = near[near[:, 2] < front + .5 * self.r]
            lo, hi = np.percentile(abs(lip[:, 0]), [1, 99]), np.percentile(lip[:, 1], [1, 99])
            width = max(lo[1] - lo[0], hi[1] - hi[0])
            self.cowl = np.array([[lo[0], hi[0], front], [lo[1], hi[1], front + 1.5 * width]])

    def fin(self, p):
        return (abs(p[:, 0]) < .45 * self.r) & (p[:, 1] > self.top + .12 * self.r) & (p[:, 2] > self.z0 + .7 * (self.len if hasattr(self, 'len') else 1))

    def outer(self, p):
        """Points on the cowls."""
        (x0, y0, z0), (x1, y1, z1) = self.cowl
        x, pad = abs(p[:, 0]), .12 * (x1 - x0)
        return (x > x0 - pad) & (x < x1 + pad) & (p[:, 1] > y0 - pad) & (p[:, 1] < y1 + pad) & (p[:, 2] > z0 - pad) & (p[:, 2] < z1)


def panels(p, colour, frame, step=.06):
    """Unrolled left and right hull sides on a station/height grid, with the source texels under each cell."""
    zs = np.arange(frame.z0 + .1 * frame.len, frame.z0 + .88 * frame.len, step)
    ys = np.arange(frame.yc - .55 * frame.r, frame.top - .25 * frame.r, step)
    for side in -1, 1:
        pick = np.flatnonzero((p[:, 0] * side > .6 * frame.r) & (p[:, 0] * side < 1.08 * frame.r) & (p[:, 1] > ys[0]) & (p[:, 1] < ys[-1]))
        zz, yy = np.meshgrid(zs, ys)
        _, i = cKDTree(p[pick][:, 1:]).query(np.c_[yy.ravel(), zz.ravel()], workers=6)
        yield pick, colour[pick][i].reshape(*zz.shape, 3), zs, ys


def clear_windows(p, colour, frame, erase):
    """Find the painted cabin windows; the airframe has real ones, so fill them from the paint beside them."""
    sides = [(pick, img, zs, ys, ndimage.median_filter(img, (1, 25, 1))) for pick, img, zs, ys in panels(p, colour, frame)]
    score = 0
    for _, img, _, ys, closed in sides:
        diff = abs(closed - img).mean(2)
        blocks = diff[:, :diff.shape[1] // 40 * 40].reshape(len(ys), -1, 40).mean(2)
        score = score + np.median(blocks, axis=1)
    ys = sides[0][3]
    score = ndimage.uniform_filter1d(score, 5)
    line = ys[int(np.argmax(score))]
    if score.max() < 1.5:
        return None, colour
    if erase:
        colour = colour.copy()
        for pick, img, zs, ys, closed in sides:
            # A title that runs through the window row also has detail just above or below it: leave it alone.
            row = abs(closed - img).mean(2)
            beside = (abs(ys - line) > .42) & (abs(ys - line) < .8)
            title = ndimage.uniform_filter1d(row[beside].max(0), 9) > 22
            title = ndimage.binary_dilation(title, iterations=8)
            closed = np.where(title[None, :, None], img, closed)
            q = p[pick]
            near = (abs(q[:, 1] - line) < .33) & (q[:, 2] > zs[0]) & (q[:, 2] < zs[-1])
            iy = np.clip(((q[near, 1] - ys[0]) / .06).round().astype(int), 0, len(ys) - 1)
            iz = np.clip(((q[near, 2] - zs[0]) / .06).round().astype(int), 0, len(zs) - 1)
            colour[pick[near]] = closed[iy, iz]
    return line, colour


def feature(p, n, frame):
    """Position in fuselage radii from the nose, plus facing."""
    f = np.empty((len(p), 6), np.float32)
    f[:, 0] = p[:, 0] / frame.r
    mid, half = getattr(frame, 'line', frame.yc + .25 * frame.r), getattr(frame, 'half', .15)
    # Bottom, window row and top line up, so a title that clears the windows still does when they are larger.
    f[:, 1] = np.interp(p[:, 1], [frame.low, mid - half, mid + half, frame.top], [-1, .18, .32, 1])
    over, under = p[:, 1] > frame.top, p[:, 1] < frame.low
    f[over, 1] = 1 + (p[over, 1] - frame.top) / frame.r
    f[under, 1] = -1 - (frame.low - p[under, 1]) / frame.r
    f[:, 2] = (p[:, 2] - frame.z0) / frame.len * 18
    # On the hull, place alone decides: coarse faces would drag letters towards a face that tilts alike.
    f[:, 3:] = n * np.where(abs(p[:, 0]) < 1.1 * frame.r, .03, .6)[:, None]
    fin = frame.fin(p)
    h = (p[fin, 1] - frame.top) / (frame.tip - frame.top)
    lead, trail = np.interp(h, frame.h, frame.edge[:, 0]), np.interp(h, frame.h, frame.edge[:, 1])
    f[fin, 0] = np.sign(p[fin, 0]) * .1 + 40
    f[fin, 1] = h * 4
    f[fin, 2] = (p[fin, 2] - lead) / np.maximum(trail - lead, .2) * 4
    f[fin, 3] = np.sign(n[fin, 0]) * 2
    f[fin, 4:] = 0
    return f, fin


def sample_gallery(entry, bases, root):
    base = bases[entry['base']]
    geo = geometry(root / base['file'])
    pos, uv = triangles(geo, None)
    tex = next(iter(entry['textures'].values()), None)
    img = livery_image(root / tex if tex else image_of(root / base['file'], 'paint-0')[0])
    P, N, seen, _ = atlas(pos, uv, img.shape[0])
    seen &= ndimage.binary_erosion(seen, iterations=1) | ~ndimage.binary_dilation(ndimage.binary_erosion(seen, iterations=1), iterations=2)
    return P[seen], N[seen], img[seen][:, :3]


def livery_image(path):
    raw = path.read_bytes()
    w, h = np.frombuffer(raw, '<u4', 2, 20)
    if np.frombuffer(raw, '<u4', 1, 12)[0]:  # already plain pixels, zstd-packed
        offset, length = np.frombuffer(raw, '<u8', 2, 80)
        data = raw[offset:offset + length]
        if np.frombuffer(raw, '<u4', 1, 44)[0] == 2:
            data = livery3c.zstd.ZstdDecompressor().decompress(data, max_output_size=int(w * h * 4))
        return np.frombuffer(data, np.uint8).reshape(h, w, 4).astype(np.float32)
    data = subprocess.run(['node', str(WEB / 'dev' / 'decode-fleet-texture.mjs'), str(path)], check=True,
                          capture_output=True, creationflags=NO_WINDOW).stdout
    return np.frombuffer(data, np.uint8).reshape(h, w, 4).astype(np.float32)


def image_of(path, material):
    gltf = json.loads(path.read_text(encoding='utf8'))
    for m in gltf['materials']:
        ref = m.get('pbrMetallicRoughness', {}).get('baseColorTexture')
        if ref:
            tex = gltf['textures'][ref['index']]
            m['image'] = tex.get('source', tex.get('extensions', {}).get('KHR_texture_basisu', {}).get('source'))
    image = next(m['image'] for m in gltf['materials'] if m['name'] == material)
    return path.parent / gltf['images'][image]['uri'], [m['name'] for m in gltf['materials'] if m.get('image') == image]


def texture(asset, material):
    return livery_image(image_of(FLEET / asset['file'], material)[0])[..., :3]


def outward(p, box):
    """Direction away from the cowl's axis: the same on both airframes whichever way their faces wind."""
    mid = (box[0] + box[1]) / 2
    v = np.c_[p[:, 0] - np.sign(p[:, 0]) * mid[0], p[:, 1] - mid[1], np.zeros(len(p))]
    return v / np.maximum(np.linalg.norm(v, axis=1), 1e-6)[:, None]


def window_line(geo, frame):
    y = [q[1] for p in geo['primitives'] if p['matName'].endswith('_cabin') or p['matName'] == 'window_window'
         for t in p['tris'] for q in t[:3] if abs(q[0]) > .85 * frame.r and .15 < q[2] / frame.len < .8]
    return (float(np.median(y)), float(np.percentile(np.abs(y - np.median(y)), 90))) if len(y) > 100 else None


def window_masks(asset):
    """Night-window masks share the paint's layout: they say exactly where the airframe's windows are."""
    path = FLEET / asset['file']
    gltf = json.loads(path.read_text(encoding='utf8'))
    found = {}
    for m in gltf['materials']:
        t = m.get('emissiveTexture')
        if t:
            tex = gltf['textures'][t['index']]
            img = gltf['images'][tex.get('source', tex.get('extensions', {}).get('KHR_texture_basisu', {}).get('source'))]
            if 'cabin-window-mask' in (img.get('name') or '') + img.get('uri', ''):
                found[m['name']] = path.parent / img['uri']
    return found


def transfer(job, gallery, root, out, size=2048):
    asset = json.loads((FLEET / 'index.json').read_text(encoding='utf8'))['assets'][job['donor']]
    geo = geometry(FLEET / asset['file'])
    names = job['materials']
    pos, uv = triangles(geo, names)
    allpos, _ = triangles(geo, None)
    src, src_n, colour = sample_gallery(gallery['assets'][job['key']], gallery['bases'], root)
    quad = job.get('quad', False)
    src_frame = Frame(src, quad=quad)
    tree = None
    report = {}
    parts, encode = {}, []
    trims = job.get('cowls', [])
    tips = job.get('tips', [])
    for name in names + trims + tips:
        p, t = triangles(geo, image_of(FLEET / asset['file'], name)[1])
        parts[name] = atlas(p, t, size)
    dst_frame = Frame(np.concatenate([parts[name][0][parts[name][2]] for name in names]), allpos.reshape(-1, 3), quad)
    masks, panes = window_masks(asset), window_line(geo, dst_frame)
    line, colour = clear_windows(src, colour, src_frame, panes is not None or bool(masks))
    if line is not None and panes is not None:
        src_frame.line, (dst_frame.line, tall) = line, panes
        src_frame.half, dst_frame.half = .15, max(.15, min(.3, tall + .03))
    report['windows'] = [None if v is None else np.round(v, 2).tolist() for v in (line, panes)] + [len(masks)]
    if job.get('glass'):
        # The airframe has its own cockpit glass: paint over the source's drawn panes, which would peek out below it.
        nose = (src[:, 2] < src_frame.z0 + .075 * src_frame.len) & (src[:, 1] > src_frame.yc - .1 * src_frame.r)
        dark = nose & (colour.max(1) < 150)
        paint = nose & ~dark & (cKDTree(src[dark]).query(src, workers=6)[0] > .12)
        colour = colour.copy()
        colour[dark | (nose & ~paint)] = np.median(colour[paint], axis=0)
    linear = (colour / 255) ** 2.2
    f, fin = feature(src, src_n, src_frame)
    if src_frame.cowl is not None:
        c = src_frame.outer(src)
        f[c, 3:] = outward(src[c], src_frame.cowl) * .6
    tree = cKDTree(f)
    for name, (P, N, seen, both) in parts.items():
        q = P[seen]
        g, qfin = feature(q, N[seen], dst_frame)
        if dst_frame.cowl is not None and src_frame.cowl is not None:
            c = dst_frame.outer(q)
            a, b = dst_frame.cowl, src_frame.cowl
            m = np.c_[abs(q[c, 0]), q[c, 1:]]
            m = (m - a[0]) / (a[1] - a[0]) * (b[1] - b[0]) + b[0]
            m[:, 0] *= np.sign(q[c, 0])
            g[c] = feature(m, N[seen][c], src_frame)[0]
            radial = outward(q[c], a)
            g[c, 3:] = radial * .6
        d, i = tree.query(g, k=4, workers=6)
        w = 1 / (d + .004) ** 2
        rgb = (linear[i] * (w / w.sum(1, keepdims=True))[..., None]).sum(1)
        image = np.zeros((size, size, 3))
        image[seen] = rgb
        near = ndimage.distance_transform_edt(~seen, return_distances=False, return_indices=True)
        image = image[tuple(near)]
        image = image.reshape(size // 2, 2, size // 2, 2, 3).mean((1, 3))
        if name in tips:
            # Winglets live in the wing texture: give them the livery's winglet colour, keep the wing.
            old = Image.fromarray(texture(asset, name).astype(np.uint8)).convert('RGB').resize((size // 2, size // 2), Image.LANCZOS)
            wing = lambda p, n: (abs(p[:, 0]) > .955 * abs(p[:, 0]).max()) & (abs(n[:, 0]) > .5)
            skin = np.zeros((size, size), np.float32)
            skin[seen] = abs(q[:, 0]) > .955 * abs(allpos[..., 0]).max()
            skin[seen] *= abs(N[seen][:, 0]) > .5
            skin = ndimage.maximum_filter(skin, 5).reshape(size // 2, 2, size // 2, 2).mean((1, 3))[..., None]
            image = np.median(linear[wing(src, src_n)], axis=0) * skin + (np.asarray(old, float) / 255) ** 2.2 * (1 - skin)
        if name in masks:
            glow = Image.fromarray(livery_image(masks[name]).astype(np.uint8)).convert('L').resize((size // 2, size // 2), Image.LANCZOS)
            m = np.clip(np.asarray(glow, float)[..., None] / 128, 0, 1)
            image = image * (1 - m) + .02 * m
        if name in trims:
            # Repaint only the outer cowl skin; keep the airframe's own lips, fans and pipes.
            old = Image.fromarray(texture(asset, name).astype(np.uint8)).convert('RGB').resize((size // 2, size // 2), Image.LANCZOS)
            skin = np.zeros((size, size), np.float32)
            away = outward(q, dst_frame.cowl)
            skin[seen] = dst_frame.outer(q) & (abs((away * N[seen]).sum(1)) > .75)
            skin = ndimage.binary_opening(skin > 0, iterations=3).astype(np.float32).reshape(size // 2, 2, size // 2, 2).mean((1, 3))[..., None]
            base = (np.asarray(old, float) / 255) ** 2.2
            light = base.mean(2, keepdims=True) > .12
            if job.get('plainCowl'):
                # Donor cowls in a dark colour, or lips that differ: one clean colour beats a patchwork.
                image = np.broadcast_to(np.median(image[skin[..., 0] > .9], axis=0), image.shape)
                skin = ndimage.gaussian_filter(ndimage.binary_closing(skin[..., 0] > .5, iterations=6).astype(np.float32), .7)[..., None]
                light = np.ones_like(light)
            image = np.where(light, image * skin + base * (1 - skin), base)
        flat = Image.fromarray((np.clip(image, 0, 1) ** (1 / 2.2) * 255 + .5).astype(np.uint8)).convert('RGBA')
        order = list(parts).index(name)
        stem = out / f"{job['id']}{'-' + str(order + 1) if order else ''}"
        flat.save(str(CACHE / (stem.name + '.png')))
        half = 2 if name in job.get('small', []) else 1
        encode += [arg for px in (1024 // half, 512 // half) for arg in (str(CACHE / (stem.name + '.png')), f'{stem}.{px}.ktx2', str(px))]
        report[name] = {'both_sides': round(float(both), 3), 'far': round(float((d[:, 0] > .6).mean()), 3), 'fin': int(qfin.sum())}
    subprocess.run(['node', str(WEB / 'dev' / 'encode-paint.mjs'), *encode], check=True, creationflags=NO_WINDOW)
    swaps = {}
    for order, name in enumerate(parts):
        file = f"liveries/{job['id']}{'-' + str(order + 1) if order else ''}"
        half = 2 if name in job.get('small', []) else 1
        for kind, model, px in ('textures', 'file', 1024 // half), ('lodTextures', 'lodFile', 512 // half):
            for material in image_of(FLEET / asset[model], name)[1]:
                swaps.setdefault(kind, {})[material] = f'{file}.{px}.ktx2'
    (out / f"{job['id']}.json").write_text(json.dumps(swaps))
    return report


if __name__ == '__main__':
    jobs, out = json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    root = Path(os.environ.get('GALLERY_MODELS', WEB.parents[2] / 'deps/gallery-models/web-next/models/fleet'))
    gallery = json.loads((WEB / 'gallery-site/fleet/index.json').read_text(encoding='utf8'))
    for job in jobs:
        try:
            print(job['id'], json.dumps(transfer(job, gallery, root, out)), flush=True)
        except Exception as error:
            print(job['id'], 'FAILED', repr(error), flush=True)
