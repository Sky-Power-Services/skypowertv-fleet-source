"""3D-to-UV clean vector livery rasterizer for GPL airframes in models/fleet.

Evaluates declarative vector paint schemes (hull curves, fin chord geometry,
isometric roundels, two-tone left-to-right typography, nacelles, and winglets)
and projects them onto each donor glTF's exact 3D-to-UV mesh triangles with
2x supersampling and 16-px island-edge dilation. Zero copied raster artwork;
zero painted aircraft registrations.
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[2]
UV_CACHE = ROOT / 'tmp-livery1/uv-cache'
RAW_OUT = ROOT / 'tmp-livery1/baked-raw'
RECIPES_FILE = Path(__file__).resolve().parent / 'fleet-liveries.json'

FONTS = {
    'sans-bold': 'C:/Windows/Fonts/arialbd.ttf',
    'sans-black': 'C:/Windows/Fonts/ariblk.ttf',
    'sans-italic': 'C:/Windows/Fonts/arialbi.ttf',
    'sans-regular': 'C:/Windows/Fonts/arial.ttf',
    'serif-bold': 'C:/Windows/Fonts/georgiab.ttf',
    'trebuchet-bold': 'C:/Windows/Fonts/trebucbd.ttf',
}


def load_font(style: str, px: int) -> ImageFont.FreeTypeFont:
    path = Path(FONTS.get(style, FONTS['sans-bold']))
    if not path.is_file():
        path = Path(FONTS['sans-bold'])
    return ImageFont.truetype(str(path), max(12, int(px)))


def catmull_rom_chain(pts, steps_per_seg=24):
    """Smooth spline through [(x, y), ...] control points."""
    if len(pts) <= 2:
        return [tuple(p) for p in pts]
    ext = [pts[0]] + list(pts) + [pts[-1]]
    out = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = [np.asarray(ext[k], dtype=float) for k in (i - 1, i, i + 1, i + 2)]
        for s in range(steps_per_seg):
            t = s / steps_per_seg
            t2, t3 = t * t, t * t * t
            pt = 0.5 * (
                (2.0 * p1)
                + (-p0 + p2) * t
                + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
                + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
            )
            out.append((float(pt[0]), float(pt[1])))
    out.append((float(pts[-1][0]), float(pts[-1][1])))
    return out


def draw_emblem_shape(draw: ImageDraw.ImageDraw, kind: str, cx: float, cy: float, r: float, color: str, starboard: bool):
    """Simplified original geometric vector motifs (never copied pixel logos)."""
    d = -1.0 if starboard else 1.0  # Nose direction on profile (+1 = left/nose is -x, so noseward is -d)
    # Note: on profile canvas, x=0 is nose (left) and x=W is tail (right).
    # Both port_profile and stbd_profile have nose at x=0! Wait:
    # A bird/emblem facing the NOSE faces -X on BOTH port_profile and stbd_profile!
    # Let's verify: on port side, nose is left (-col). On starboard side, nose is right (+screenX),
    # which corresponds to z=0 (col=0)! So in (z, y) coordinates, noseward is ALWAYS -col on BOTH!
    _ = d
    if kind == 'maple-leaf':
        # Clean 11-point geometric stylized leaf symmetric around vertical axis
        pts = [
            (0.00, -0.82), (0.14, -0.46), (0.34, -0.54), (0.26, -0.20),
            (0.68, -0.32), (0.52, -0.05), (0.76,  0.06), (0.34,  0.32),
            (0.40,  0.50), (0.07,  0.44), (0.07,  0.84), (-0.07, 0.84),
            (-0.07, 0.44), (-0.40, 0.50), (-0.34, 0.32), (-0.76, 0.06),
            (-0.52,-0.05), (-0.68,-0.32), (-0.26,-0.20), (-0.34,-0.54),
            (-0.14,-0.46),
        ]
        draw.polygon([(cx + px * r, cy + py * r) for px, py in pts], fill=color)
    elif kind == 'bird-glide':
        # Simplified geometric soaring bird facing noseward (-x)
        pts = [
            (-0.78, -0.08), (-0.22, -0.16), (0.32, -0.68), (0.16, -0.14),
            (0.76, -0.02), (0.20,  0.14), (0.48,  0.64), (-0.16, 0.16),
        ]
        draw.polygon([(cx + px * r, cy + py * r) for px, py in pts], fill=color)
    elif kind == 'crane-glide':
        # Simplified slender geometric crane facing noseward (-x)
        pts = [
            (-0.85,  0.02), (-0.20, -0.08), (0.45, -0.62), (0.18, -0.08),
            (0.82,  0.12), (0.16,  0.14), (0.52,  0.48), (-0.22, 0.10),
        ]
        draw.polygon([(cx + px * r, cy + py * r) for px, py in pts], fill=color)
    elif kind == 'globe-meridian':
        # Geometric circle + latitude/longitude arcs
        w = max(2, round(r * 0.11))
        draw.ellipse((cx - r * 0.82, cy - r * 0.82, cx + r * 0.82, cy + r * 0.82), outline=color, width=w)
        draw.ellipse((cx - r * 0.42, cy - r * 0.82, cx + r * 0.42, cy + r * 0.82), outline=color, width=w)
        draw.line([(cx - r * 0.82, cy), (cx + r * 0.82, cy)], fill=color, width=w)
        draw.line([(cx - r * 0.70, cy - r * 0.40), (cx + r * 0.70, cy - r * 0.40)], fill=color, width=max(1, w - 1))
        draw.line([(cx - r * 0.70, cy + r * 0.40), (cx + r * 0.70, cy + r * 0.40)], fill=color, width=max(1, w - 1))
    elif kind == 'shield-outline':
        pts = [
            (-0.62, -0.78), (0.62, -0.78), (0.62, 0.08),
            (0.46, 0.48), (0.0, 0.84), (-0.46, 0.48), (-0.62, 0.08),
        ]
        w = max(3, round(r * 0.12))
        draw.polygon([(cx + px * r, cy + py * r) for px, py in pts], outline=color, width=w)
        # Upper arch inside shield
        arch = [(-0.60, -0.42), (-0.20, -0.58), (0.25, -0.54), (0.60, -0.32)]
        draw.line([(cx + px * r, cy + py * r) for px, py in catmull_rom_chain(arch, 12)], fill=color, width=w)
    elif kind == 'phoenix-swirl':
        # Geometric S-ribbon swirl facing noseward
        outer = [(-0.55, -0.45), (-0.05, -0.75), (0.55, -0.35), (0.15, 0.10), (-0.35, 0.55), (0.35, 0.72)]
        inner = [(0.45, 0.52), (-0.08, 0.38), (0.35, -0.05), (0.72, -0.42), (0.05, -0.55), (-0.42, -0.28)]
        poly = catmull_rom_chain(outer, 14) + catmull_rom_chain(inner, 14)
        draw.polygon([(cx + px * r, cy + py * r) for px, py in poly], fill=color)
    elif kind == 'sunburst':
        # Geometric sun rays radiating from lower-aft corner of fin
        for deg in range(135, 265, 16):
            a0 = math.radians(deg - 4.5)
            a1 = math.radians(deg + 4.5)
            pts = [
                (cx + math.cos(a0) * r * 0.22, cy + math.sin(a0) * r * 0.22),
                (cx + math.cos(a0) * r * 1.35, cy + math.sin(a0) * r * 1.35),
                (cx + math.cos(a1) * r * 1.35, cy + math.sin(a1) * r * 1.35),
                (cx + math.cos(a1) * r * 0.22, cy + math.sin(a1) * r * 0.22),
            ]
            draw.polygon(pts, fill=color)


def paste_title(canvas: Image.Image, title_spec: dict, z_px: float, y_px: float, hull_h_px: float, starboard: bool):
    """Render single or multi-part airline title readable left-to-right on both sides."""
    style = title_spec.get('font', 'sans-bold')
    target_h = max(14, round(title_spec.get('h', 0.20) * hull_h_px))
    font = load_font(style, int(target_h * 1.45))
    parts = title_spec.get('parts') or [{'text': title_spec['text'], 'color': title_spec['color']}]
    gap = round(title_spec.get('gap', 0.0) * target_h)

    # Measure all parts at common baseline
    rendered_parts = []
    min_top = 10**9
    max_bot = -10**9
    total_w = 0
    for idx, p in enumerate(parts):
        txt = p['text']
        bbox = font.getbbox(txt)
        w = max(1, bbox[2] - bbox[0])
        min_top = min(min_top, bbox[1])
        max_bot = max(max_bot, bbox[3])
        rendered_parts.append((txt, p['color'], bbox[0], w))
        total_w += w + (gap if idx > 0 else 0)

    raw_h = max(1, max_bot - min_top)
    strip = Image.new('RGBA', (total_w + 8, raw_h + 8), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(strip)
    cursor_x = 4
    for idx, (txt, col, left_off, w) in enumerate(rendered_parts):
        if idx > 0:
            cursor_x += gap
        sdraw.text((cursor_x - left_off, 4 - min_top), txt, font=font, fill=col)
        cursor_x += w

    # Scale strip so cap-height matches target_h cleanly
    scale = target_h / max(1, raw_h)
    new_w = max(1, round(strip.width * scale))
    new_h = max(1, round(strip.height * scale))
    strip = strip.resize((new_w, new_h), Image.Resampling.LANCZOS)

    rot = float(title_spec.get('rotation', 0.0))
    if abs(rot) > 0.1:
        strip = strip.rotate(rot, resample=Image.Resampling.BICUBIC, expand=True)

    if starboard:
        # Starboard viewer sees Z=L on screen-left and Z=0 on screen-right,
        # so flipping horizontally in Z makes text read left-to-right!
        strip = strip.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    px = round(z_px - strip.width / 2)
    py = round(y_px - strip.height / 2)
    canvas.paste(strip, (px, py), strip)


def render_side_profile(meta: dict, recipe: dict, starboard: bool, W: int = 2560, H_px: int = 1024) -> np.ndarray:
    """Render 2D side-elevation profile (W x H_px, col 0 = nose Z=0, col W-1 = tail Z=L)."""
    L = meta['L']
    y_min_world = 0.0
    y_max_world = meta['H'] + 0.6
    keel_y = meta['keelY']
    crown_y = meta['mainCrownY']
    hull_h = max(1.0, crown_y - keel_y)
    fin_root_y = meta['finRootY']
    fin_tip_y = meta['finTipY']
    fin_le = meta['finLeZ']
    fin_te = meta['finTeZ']

    def hull_to_px(u_h: float, v_h: float):
        z = u_h * L
        y = crown_y - v_h * hull_h
        col = (z / L) * (W - 1)
        row = ((y_max_world - y) / (y_max_world - y_min_world)) * (H_px - 1)
        return (col, row)

    def fin_uv_to_world(u_f: float, v_f: float):
        # v_f: 0 = fin_tip_y, 1 = fin_root_y (allow <0 and >1 extrapolation!)
        s = 1.0 - v_f  # 0 at root, 1 at tip
        y = fin_root_y + s * (fin_tip_y - fin_root_y)
        sc = max(0.0, min(0.9999, s)) * (len(fin_le) - 1)
        i0 = int(math.floor(sc))
        i1 = min(len(fin_le) - 1, i0 + 1)
        frac = sc - i0
        le = fin_le[i0] * (1.0 - frac) + fin_le[i1] * frac
        te = fin_te[i0] * (1.0 - frac) + fin_te[i1] * frac
        # Linearly extrapolate leading/trailing sweep outside [0, 1]
        if s > 1.0:
            slope_le = (fin_le[-1] - fin_le[0])
            slope_te = (fin_te[-1] - fin_te[0])
            le = fin_le[-1] + (s - 1.0) * slope_le
            te = fin_te[-1] + (s - 1.0) * slope_te
        elif s < 0.0:
            slope_le = (fin_le[min(4, len(fin_le)-1)] - fin_le[0]) * 3.5
            slope_te = (fin_te[min(4, len(fin_te)-1)] - fin_te[0]) * 3.5
            le = fin_le[0] + s * slope_le
            te = fin_te[0] + s * slope_te
        chord = max(0.8, te - le)
        z = le + u_f * chord
        return z, y

    def fin_to_px(u_f: float, v_f: float):
        z, y = fin_uv_to_world(u_f, v_f)
        col = (z / L) * (W - 1)
        row = ((y_max_world - y) / (y_max_world - y_min_world)) * (H_px - 1)
        return (col, row)

    img = Image.new('RGB', (W, H_px), recipe.get('hullBase', '#f5f7fa'))
    draw = ImageDraw.Draw(img)

    # 1. Fuselage layers (polygons, smooth waves, cheatlines, belly pans, aft wraps)
    for layer in recipe.get('hullLayers', []):
        kind = layer.get('kind', 'poly')
        color = layer['color']
        if kind == 'poly':
            pts = [hull_to_px(u, v) for u, v in layer['pts']]
            draw.polygon(pts, fill=color)
        elif kind == 'wave':
            # ctrl: [[u, v_top, v_bot], ...]
            top_ctrl = [(c[0], c[1]) for c in layer['ctrl']]
            bot_ctrl = [(c[0], c[2]) for c in reversed(layer['ctrl'])]
            pts = [hull_to_px(u, v) for u, v in (catmull_rom_chain(top_ctrl, 20) + catmull_rom_chain(bot_ctrl, 20))]
            draw.polygon(pts, fill=color)
        elif kind == 'cockpit-mask':
            u0, u1 = layer.get('u0', 0.032), layer.get('u1', 0.095)
            vc = layer.get('v', 0.37)
            vh = layer.get('h', 0.13)
            p0 = hull_to_px(u0, vc - vh * 0.5)
            p1 = hull_to_px(u1, vc + vh * 0.5)
            x0, x1 = min(p0[0], p1[0]), max(p0[0], p1[0])
            y0, y1 = min(p0[1], p1[1]), max(p0[1], p1[1])
            draw.rounded_rectangle((x0, y0, x1, y1), radius=max(3, round((y1 - y0) * 0.45)), fill=color)

    # 2. Vertical fin base (with generous bleed margin around leading/trailing/tip edges)
    if 'finBase' in recipe and recipe['finBase']:
        fin_bg = [
            fin_to_px(-0.22, -0.16),
            fin_to_px(1.22, -0.16),
            fin_to_px(1.22, 1.02),
            fin_to_px(-0.18, 1.02),
        ]
        draw.polygon(fin_bg, fill=recipe['finBase'])

    # 3. Vertical fin vector layers
    fin_h_m = max(1.5, fin_tip_y - fin_root_y)
    px_per_m_y = (H_px - 1) / (y_max_world - y_min_world)
    px_per_m_z = (W - 1) / L

    for layer in recipe.get('finLayers', []):
        kind = layer.get('kind', 'poly')
        color = layer['color']
        if kind == 'poly':
            pts = [fin_to_px(u, v) for u, v in layer['pts']]
            draw.polygon(pts, fill=color)
        elif kind == 'ribbon':
            top_pts = catmull_rom_chain(layer['top'], 18)
            bot_pts = catmull_rom_chain(list(reversed(layer['bot'])), 18)
            pts = [fin_to_px(u, v) for u, v in (top_pts + bot_pts)]
            draw.polygon(pts, fill=color)
        elif kind == 'roundel':
            # Isometric circle in physical meters so fin sweep never skews circles!
            zc, yc = fin_uv_to_world(layer['u'], layer['v'])
            r_m = layer['r'] * fin_h_m
            cx = (zc / L) * (W - 1)
            cy = ((y_max_world - yc) / (y_max_world - y_min_world)) * (H_px - 1)
            rx = r_m * px_per_m_z
            ry = r_m * px_per_m_y
            draw.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=color)
            if 'emblem' in layer:
                # Draw emblem in isometric meter space then scale x/y to match px_per_m_z / px_per_m_y
                em_sz = max(64, round(max(rx, ry) * 3.0))
                em_img = Image.new('RGBA', (em_sz * 2, em_sz * 2), (0, 0, 0, 0))
                edraw = ImageDraw.Draw(em_img)
                draw_emblem_shape(
                    edraw,
                    layer['emblem'],
                    em_sz,
                    em_sz,
                    em_sz * layer.get('emblemScale', 0.72),
                    layer.get('emblemColor', '#ffffff'),
                    starboard,
                )
                target_w = max(4, round(rx * 2.0 * 1.5))
                target_h = max(4, round(ry * 2.0 * 1.5))
                # Crop central 1.5r box -> em_sz +/- 0.75*em_sz
                c0 = round(em_sz * 0.25)
                c1 = round(em_sz * 1.75)
                em_crop = em_img.crop((c0, c0, c1, c1)).resize((target_w, target_h), Image.Resampling.LANCZOS)
                img.paste(em_crop, (round(cx - target_w / 2), round(cy - target_h / 2)), em_crop)
        elif kind == 'emblem':
            zc, yc = fin_uv_to_world(layer['u'], layer['v'])
            r_m = layer['r'] * fin_h_m
            cx = (zc / L) * (W - 1)
            cy = ((y_max_world - yc) / (y_max_world - y_min_world)) * (H_px - 1)
            rx = r_m * px_per_m_z
            ry = r_m * px_per_m_y
            em_sz = max(96, round(max(rx, ry) * 3.2))
            em_img = Image.new('RGBA', (em_sz * 2, em_sz * 2), (0, 0, 0, 0))
            edraw = ImageDraw.Draw(em_img)
            draw_emblem_shape(edraw, layer['shape'], em_sz, em_sz, em_sz * 0.75, color, starboard)
            c0, c1 = round(em_sz * 0.15), round(em_sz * 1.85)
            tw = max(4, round(rx * 2.0 * 1.7))
            th = max(4, round(ry * 2.0 * 1.7))
            em_crop = em_img.crop((c0, c0, c1, c1)).resize((tw, th), Image.Resampling.LANCZOS)
            img.paste(em_crop, (round(cx - tw / 2), round(cy - th / 2)), em_crop)
        elif kind == 'fin-text':
            zc, yc = fin_uv_to_world(layer['u'], layer['v'])
            cx = (zc / L) * (W - 1)
            cy = ((y_max_world - yc) / (y_max_world - y_min_world)) * (H_px - 1)
            paste_title(img, layer, cx, cy, fin_h_m * px_per_m_y, starboard)

    # 4. Crisp cabin window belt for passenger models whose donor lacks 3D cabin window geometry
    if not meta['cabin3d'] and not meta.get('freighter') and not recipe.get('freighter'):
        win_v = recipe.get('windowV', 0.46)
        _, win_y = hull_to_px(0.5, win_v)
        win_h = max(3, round(0.38 * px_per_m_y))
        win_w = max(2, round(0.27 * px_per_m_z))
        step_z = 0.54
        z_cur = L * 0.115
        doors = [L * 0.10, L * 0.29, L * 0.56, L * 0.81]
        while z_cur <= L * 0.795:
            if all(abs(z_cur - dz) > 0.75 for dz in doors):
                wx = round((z_cur / L) * (W - 1))
                wy = round(win_y)
                draw.rounded_rectangle(
                    (wx - win_w // 2, wy - win_h // 2, wx + win_w // 2, wy + win_h // 2),
                    radius=max(1, win_w // 2),
                    fill='#18222d',
                )
            z_cur += step_z

    # 5. Fuselage airline titles (always crisp left-to-right on both sides, zero registration!)
    hull_h_px = hull_h * px_per_m_y
    for tspec in recipe.get('titles', []):
        tx, ty = hull_to_px(tspec['u'], tspec.get('v', 0.36))
        paste_title(img, tspec, tx, ty, hull_h_px, starboard)

    return np.asarray(img, dtype=np.uint8)


def hex_to_rgb(h: str):
    h = h.lstrip('#')
    return np.array([int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)], dtype=np.uint8)


def dilate_uv_islands(canvas: np.ndarray, covered: np.ndarray, bg_rgb: np.ndarray, iterations: int = 16) -> np.ndarray:
    """Extend UV island boundary colors outward by `iterations` texels to prevent mip seam bleed."""
    out = canvas.copy()
    mask = covered.copy()
    shifts = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)]
    for _ in range(iterations):
        unfilled = ~mask
        if not np.any(unfilled):
            break
        acc = np.zeros((out.shape[0], out.shape[1], 3), dtype=np.int32)
        cnt = np.zeros((out.shape[0], out.shape[1]), dtype=np.int32)
        for dy, dx in shifts:
            s_mask = np.roll(np.roll(mask, dy, axis=0), dx, axis=1)
            s_img = np.roll(np.roll(out, dy, axis=0), dx, axis=1)
            hit = unfilled & s_mask
            if np.any(hit):
                acc[hit] += s_img[hit]
                cnt[hit] += 1
        newly = cnt > 0
        if not np.any(newly):
            break
        out[newly] = (acc[newly] // cnt[newly, None]).astype(np.uint8)
        mask |= newly
    out[~mask] = bg_rgb
    return out


def rasterize_donor_image(
    tris: np.ndarray,
    meta: dict,
    img_idx: int,
    recipe: dict,
    port_prof: np.ndarray,
    stbd_prof: np.ndarray,
    uv_size: int,
) -> np.ndarray:
    """Rasterize 3D triangles onto a (uv_size x uv_size) RGB texture."""
    H_uv = W_uv = uv_size
    bg_rgb = hex_to_rgb(recipe.get('hullBase', '#f5f7fa'))
    canvas = np.empty((H_uv, W_uv, 3), dtype=np.uint8)
    canvas[:] = bg_rgb
    covered = np.zeros((H_uv, W_uv), dtype=bool)

    L = meta['L']
    span = meta['span']
    H_world = meta['H']
    y_max_world = H_world + 0.6
    hull_r = meta['hullR']
    crown_y = meta['mainCrownY']

    nac_spec = recipe.get('nacelle', {})
    nac_rgb = hex_to_rgb(nac_spec.get('base', '#f3f5f8'))
    lip_rgb = hex_to_rgb(nac_spec.get('lip', '#bcc4cc'))
    nac_stripe = nac_spec.get('stripe')
    nac_stripe_rgb = hex_to_rgb(nac_stripe['color']) if nac_stripe else None

    wl_spec = recipe.get('winglet', {})
    wl_rgb = hex_to_rgb(wl_spec.get('base', recipe.get('finBase') or recipe.get('hullBase', '#f5f7fa')))
    wl_tip_rgb = hex_to_rgb(wl_spec['tipColor']) if 'tipColor' in wl_spec else None

    wing_rgb = hex_to_rgb('#dce1e6')

    img_name = (meta['images'][str(img_idx)]['name'] or '').lower()
    force_nacelle = any(k in img_name for k in ('engine', 'cowl', 'cf6', 'afr8', 'turbofan'))
    force_winglet = any(k in img_name for k in ('winglet', 'wingtip', 'texneo'))

    # Measure nacelle Z & winglet Y bounds for this image if present
    xc_all = (tris[:, 0] + tris[:, 3] + tris[:, 6]) / 3.0
    yc_all = (tris[:, 1] + tris[:, 4] + tris[:, 7]) / 3.0
    zc_all = (tris[:, 2] + tris[:, 5] + tris[:, 8]) / 3.0

    nac_mask_tri = np.full(len(tris), force_nacelle, dtype=bool)
    if not force_nacelle and not force_winglet:
        # Check donor B789 img[1] (VIR_surface.003: engines + wing roots)
        nac_mask_tri = (
            (np.abs(xc_all) > hull_r * 1.22)
            & (np.abs(xc_all) < span * 0.39)
            & (zc_all < L * 0.66)
            & (yc_all < crown_y * 0.72)
        )

    if np.any(nac_mask_tri):
        nac_z_min = float(np.min(tris[nac_mask_tri][:, [2, 5, 8]]))
        nac_z_max = float(np.max(tris[nac_mask_tri][:, [2, 5, 8]]))
    else:
        nac_z_min, nac_z_max = L * 0.25, L * 0.38
    nac_len = max(0.5, nac_z_max - nac_z_min)

    wl_mask_tri = np.full(len(tris), force_winglet, dtype=bool)
    if not force_winglet:
        wl_mask_tri = (np.abs(xc_all) > span * 0.41) & ((yc_all > H_world * 0.22) | (np.abs(tris[:, 9]) > 0.38))

    if np.any(wl_mask_tri):
        wl_y_min = float(np.min(tris[wl_mask_tri][:, [1, 4, 7]]))
        wl_y_max = float(np.max(tris[wl_mask_tri][:, [1, 4, 7]]))
    else:
        wl_y_min, wl_y_max = H_world * 0.22, H_world * 0.45
    wl_h = max(0.3, wl_y_max - wl_y_min)

    H_prof, W_prof, _ = port_prof.shape

    # Precompute pixel UVs wrapped/clamped cleanly into [0, 1]
    u0 = np.clip(tris[:, 12], 0.0, 1.0) * (W_uv - 1)
    v0 = np.clip(tris[:, 13], 0.0, 1.0) * (H_uv - 1)
    u1 = np.clip(tris[:, 14], 0.0, 1.0) * (W_uv - 1)
    v1 = np.clip(tris[:, 15], 0.0, 1.0) * (H_uv - 1)
    u2 = np.clip(tris[:, 16], 0.0, 1.0) * (W_uv - 1)
    v2 = np.clip(tris[:, 17], 0.0, 1.0) * (H_uv - 1)

    ix0 = np.maximum(0, np.floor(np.minimum(np.minimum(u0, u1), u2)).astype(np.int32))
    ix1 = np.minimum(W_uv - 1, np.ceil(np.maximum(np.maximum(u0, u1), u2)).astype(np.int32))
    iy0 = np.maximum(0, np.floor(np.minimum(np.minimum(v0, v1), v2)).astype(np.int32))
    iy1 = np.minimum(H_uv - 1, np.ceil(np.maximum(np.maximum(v0, v1), v2)).astype(np.int32))

    denom = (v1 - v2) * (u0 - u2) + (u2 - u1) * (v0 - v2)

    for i in range(len(tris)):
        x_lo, x_hi = int(ix0[i]), int(ix1[i])
        y_lo, y_hi = int(iy0[i]), int(iy1[i])
        if x_lo > x_hi or y_lo > y_hi:
            continue

        xc = float(xc_all[i])
        yc = float(yc_all[i])
        nx = float(tris[i, 9])
        d = float(denom[i])

        # Degenerate/tiny UV triangle: stamp nearest texel
        if abs(d) < 1e-5:
            cx_i = min(W_uv - 1, max(0, int(round((u0[i] + u1[i] + u2[i]) / 3.0))))
            cy_i = min(H_uv - 1, max(0, int(round((v0[i] + v1[i] + v2[i]) / 3.0))))
            if wl_mask_tri[i]:
                col = wl_rgb
            elif nac_mask_tri[i]:
                col = nac_rgb
            elif abs(xc) > hull_r * 1.22:
                col = wing_rgb
            else:
                prof = port_prof if (xc < -0.04 or (abs(xc) <= 0.04 and nx <= 0)) else stbd_prof
                px = min(W_prof - 1, max(0, int(round((zc_all[i] / L) * (W_prof - 1)))))
                py = min(H_prof - 1, max(0, int(round(((y_max_world - yc) / y_max_world) * (H_prof - 1)))))
                col = prof[py, px]
            canvas[cy_i, cx_i] = col
            covered[cy_i, cx_i] = True
            continue

        inv_d = 1.0 / d
        gx = np.arange(x_lo, x_hi + 1, dtype=np.float32)[None, :]
        gy = np.arange(y_lo, y_hi + 1, dtype=np.float32)[:, None]

        b0 = ((v1[i] - v2[i]) * (gx - u2[i]) + (u2[i] - u1[i]) * (gy - v2[i])) * inv_d
        b1 = ((v2[i] - v0[i]) * (gx - u2[i]) + (u0[i] - u2[i]) * (gy - v2[i])) * inv_d
        b2 = 1.0 - b0 - b1

        inside = (b0 >= -2e-3) & (b1 >= -2e-3) & (b2 >= -2e-3)
        if not np.any(inside):
            continue

        if wl_mask_tri[i]:
            if wl_tip_rgb is not None:
                yp = b0 * tris[i, 1] + b1 * tris[i, 4] + b2 * tris[i, 7]
                t_wl = (yp[inside] - wl_y_min) / wl_h
                cols = np.where((t_wl > 0.68)[:, None], wl_tip_rgb, wl_rgb)
                canvas[y_lo:y_hi + 1, x_lo:x_hi + 1][inside] = cols
            else:
                canvas[y_lo:y_hi + 1, x_lo:x_hi + 1][inside] = wl_rgb
            covered[y_lo:y_hi + 1, x_lo:x_hi + 1][inside] = True
            continue

        if nac_mask_tri[i]:
            zp = b0 * tris[i, 2] + b1 * tris[i, 5] + b2 * tris[i, 8]
            t_nac = (zp[inside] - nac_z_min) / nac_len
            cols = np.empty((int(np.sum(inside)), 3), dtype=np.uint8)
            cols[:] = nac_rgb
            cols[t_nac < 0.085] = lip_rgb
            if nac_stripe_rgb is not None:
                s0, s1 = nac_stripe.get('u0', 0.35), nac_stripe.get('u1', 0.48)
                cols[(t_nac >= s0) & (t_nac <= s1)] = nac_stripe_rgb
            canvas[y_lo:y_hi + 1, x_lo:x_hi + 1][inside] = cols
            covered[y_lo:y_hi + 1, x_lo:x_hi + 1][inside] = True
            continue

        if abs(xc) > hull_r * 1.22:
            canvas[y_lo:y_hi + 1, x_lo:x_hi + 1][inside] = wing_rgb
            covered[y_lo:y_hi + 1, x_lo:x_hi + 1][inside] = True
            continue

        # Fuselage or vertical fin: bilinear/nearest sample on high-res 2560x1024 side profile
        yp = (b0 * tris[i, 1] + b1 * tris[i, 4] + b2 * tris[i, 7])[inside]
        zp = (b0 * tris[i, 2] + b1 * tris[i, 5] + b2 * tris[i, 8])[inside]

        prof = port_prof if (xc < -0.04 or (abs(xc) <= 0.04 and nx <= 0)) else stbd_prof
        px = np.clip(np.rint((zp / L) * (W_prof - 1)).astype(np.int32), 0, W_prof - 1)
        py = np.clip(np.rint(((y_max_world - yp) / y_max_world) * (H_prof - 1)).astype(np.int32), 0, H_prof - 1)

        canvas[y_lo:y_hi + 1, x_lo:x_hi + 1][inside] = prof[py, px]
        covered[y_lo:y_hi + 1, x_lo:x_hi + 1][inside] = True

    return dilate_uv_islands(canvas, covered, bg_rgb, iterations=14)


def resolve_recipe(entry: dict, schemes: dict) -> dict:
    base = dict(schemes[entry['scheme']])
    for k, v in entry.items():
        if k not in ('id', 'operator', 'type', 'scheme'):
            base[k] = v
    return base


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--id', action='append', help='Bake only specific livery id(s)')
    parser.add_argument('--save-profiles', action='store_true', help='Save 2D profile debug PNGs')
    args = parser.parse_args()

    spec_doc = json.loads(RECIPES_FILE.read_text(encoding='utf-8'))
    schemes = spec_doc['schemes']
    entries = spec_doc['liveries']
    if args.id:
        want = set(args.id)
        entries = [e for e in entries if e['id'] in want]

    RAW_OUT.mkdir(parents=True, exist_ok=True)
    prof_dir = ROOT / 'tmp-livery1/profiles'
    if args.save_profiles:
        prof_dir.mkdir(parents=True, exist_ok=True)

    donor_cache = {}

    for entry in entries:
        lid = entry['id']
        tcode = entry['type']
        recipe = resolve_recipe(entry, schemes)

        if tcode not in donor_cache:
            meta = json.loads((UV_CACHE / f'{tcode}.json').read_text(encoding='utf-8'))
            tris_by_img = {}
            for img_idx in meta['paintImages']:
                bfile = UV_CACHE / meta['images'][str(img_idx)]['binFile']
                arr = np.frombuffer(bfile.read_bytes(), dtype=np.float32).reshape(-1, 18)
                tris_by_img[img_idx] = arr
            donor_cache[tcode] = (meta, tris_by_img)
        else:
            meta, tris_by_img = donor_cache[tcode]

        port_prof = render_side_profile(meta, recipe, starboard=False)
        stbd_prof = render_side_profile(meta, recipe, starboard=True)

        if args.save_profiles:
            Image.fromarray(port_prof).save(prof_dir / f'{lid}.port.png')

        # Determine primary vs secondary images for multi-image donors
        paint_imgs = meta['paintImages']
        if tcode == 'B77W':
            primary_imgs = {0, 4, 7}
        elif tcode == 'B77L':
            primary_imgs = {0, 8}
        else:
            primary_imgs = {paint_imgs[0]}

        manifest_imgs = {}
        for img_idx in paint_imgs:
            tris = tris_by_img[img_idx]
            if img_idx in primary_imgs:
                # Render at 2048x2048 (2x supersampled) -> LANCZOS downsample to 1024 for hero
                hi = rasterize_donor_image(tris, meta, img_idx, recipe, port_prof, stbd_prof, 2048)
                img_1024 = Image.fromarray(hi).resize((1024, 1024), Image.Resampling.LANCZOS)
                suffix = '' if len(primary_imgs) == 1 else f'.img{img_idx}'
                raw_path = RAW_OUT / f'{lid}{suffix}.1024.png'
                img_1024.save(raw_path, compress_level=1)
                manifest_imgs[str(img_idx)] = {'tier': 'primary', 'suffix': suffix, 'raw': raw_path.name}
            else:
                # Secondary nacelle/winglet/fillet image: render at 512x512 -> LANCZOS to 256x256 (<= 512 phone budget!)
                sec = rasterize_donor_image(tris, meta, img_idx, recipe, port_prof, stbd_prof, 512)
                img_256 = Image.fromarray(sec).resize((256, 256), Image.Resampling.LANCZOS)
                raw_path = RAW_OUT / f'{lid}.img{img_idx}.256.png'
                img_256.save(raw_path, compress_level=1)
                manifest_imgs[str(img_idx)] = {'tier': 'secondary', 'raw': raw_path.name}

        (RAW_OUT / f'{lid}.meta.json').write_text(
            json.dumps({'id': lid, 'operator': entry['operator'], 'type': tcode, 'donor': meta['donor'], 'images': manifest_imgs}, indent=2),
            encoding='utf-8',
        )
        print(f'Baked {lid} ({entry["operator"]} {tcode}) -> {len(manifest_imgs)} image(s)', flush=True)


if __name__ == '__main__':
    main()
