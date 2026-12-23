"""LIVERY3C constraint-aware livery generator.

Generates corrected -r2 textures and glTF/LOD descriptors for the 12 defective
airline liveries without modifying any existing model binaries in place.
Enforces hard geometric placement constraints derived directly from each donor
airframe's 3D mesh and UV layout:
  1. Fuselage titles sit strictly ABOVE the 3D cabin window band (and inside door spans).
  2. Tail logos and text sit strictly INSIDE the eroded vertical-stabilizer fin polygon
     and strictly within each side's fin UV island.
  3. Cockpit window regions are never painted over with dark blobs.
  4. Wing meshes are strictly protected from fuselage belly/cheatline bleed.
  5. Nacelle meshes stay clean (no pitch-black blobs).
  6. Output KTX2 files are VK_FORMAT_R8G8B8A8_SRGB (43) + ZSTD (2) with full mipmaps,
     hero <= 1024px, LOD <= 512px (matching PHONE_MEMORY_BUDGET).
"""

import json
import math
import os
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import zstandard as zstd
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage

REPO = Path(__file__).resolve().parents[2]
WEB_NEXT = REPO / "web-next"
FLEET = WEB_NEXT / "models" / "fleet"
LIV_DIR = FLEET / "liveries"
EXTRACT_SCRIPT = WEB_NEXT / "dev" / "livery3c-extract-uv.mjs"
CACHE_DIR = REPO / "tmp" / "livery3c-uv-cache"
REPORT_PATH = REPO / "tmp" / "livery3c-placement-report.json"

FONT_DIR = Path(r"C:\Windows\Fonts")
FONTS = {
    "sans_bold": FONT_DIR / "arialbd.ttf",
    "sans_narrow": FONT_DIR / "ARIALNB.TTF",
    "sans_segoe": FONT_DIR / "segoeuib.ttf",
    "serif_bold": FONT_DIR / "georgiab.ttf",
    "serif_bold_italic": FONT_DIR / "georgiaz.ttf",
    "sans_bold_italic": FONT_DIR / "arialbi.ttf",
}

# Semantic triangle part IDs
PART_NONE = 0
PART_FUSELAGE_PORT = 1
PART_FUSELAGE_STBD = 2
PART_FUSELAGE_PORT_UPPER = 13
PART_FUSELAGE_STBD_UPPER = 14
PART_FUSELAGE_TOP = 3
PART_FUSELAGE_BELLY = 4
PART_FIN_PORT = 5
PART_FIN_STBD = 6
PART_FIN_EDGE = 7
PART_WING = 8
PART_WINGLET = 9
PART_NACELLE = 10
PART_HORIZ_STAB = 11
PART_WHITE_TRIM = 12  # e.g. B77W window surrounds (img4)

# KTX2 exact 92-byte DFD for VK_FORMAT_R8G8B8A8_SRGB
KTX2_DFD_RGBA8_SRGB = bytes.fromhex(
    "5c00000000000000020058000101020000000000040000000000000000000700"
    "0000000000000000ff000000080007010000000000000000ff00000010000702"
    "0000000000000000ff0000001800071f0000000000000000ff000000"
)
KTX2_KVD_ORIENT = b"\x12\x00\x00\x00KTXorientation\x00rd\x00\x00\x00"


def hex_rgb(h: str):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def encode_ktx2_rgba_zstd(pil_img: Image.Image, out_path: Path):
    """Write a spec-compliant VK_FORMAT_R8G8B8A8_SRGB + ZSTD mipmapped KTX2 file."""
    img = pil_img.convert("RGBA")
    w, h = img.size
    assert (w & (w - 1)) == 0 and (h & (h - 1)) == 0, f"Non-POT size {w}x{h}"
    level_count = int(math.log2(max(w, h))) + 1

    cctx = zstd.ZstdCompressor(level=12)
    mips = []
    cur = img
    for lvl in range(level_count):
        mw = max(1, w >> lvl)
        mh = max(1, h >> lvl)
        if lvl > 0:
            cur = img.resize((mw, mh), Image.Resampling.LANCZOS)
        raw = cur.tobytes("raw", "RGBA")
        comp = cctx.compress(raw)
        mips.append((comp, len(raw)))

    dfd_off = 80 + level_count * 24
    dfd_len = len(KTX2_DFD_RGBA8_SRGB)
    kvd_off = dfd_off + dfd_len
    kvd_len = len(KTX2_KVD_ORIENT)
    data_start = kvd_off + kvd_len

    # Store smallest mip first (per KTX2 spec)
    level_entries = [None] * level_count
    payload = bytearray()
    cursor = data_start
    for lvl in range(level_count - 1, -1, -1):
        comp, ulen = mips[lvl]
        level_entries[lvl] = (cursor, len(comp), ulen)
        payload.extend(comp)
        cursor += len(comp)

    out = bytearray()
    out.extend(b"\xabKTX 20\xbb\r\n\x1a\n")
    out.extend(struct.pack("<9I", 43, 1, w, h, 0, 0, 1, level_count, 2))
    out.extend(struct.pack("<4I2Q", dfd_off, dfd_len, kvd_off, kvd_len, 0, 0))
    for off, blen, ulen in level_entries:
        out.extend(struct.pack("<3Q", off, blen, ulen))
    out.extend(KTX2_DFD_RGBA8_SRGB)
    out.extend(KTX2_KVD_ORIENT)
    out.extend(payload)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(out)


def load_font(name: str, size: int) -> ImageFont.FreeTypeFont:
    p = FONTS.get(name, FONTS["sans_bold"])
    return ImageFont.truetype(str(p), max(8, int(round(size))))


def draw_fitted_text(
    canvas: Image.Image,
    spans: list[tuple[str, str, tuple[int, int, int]]],
    box: tuple[int, int, int, int],
    align: str = "center",
    pad_frac: float = 0.04,
    tracking_px: int = 0,
):
    """Draw multi-span text auto-scaled to fit cleanly INSIDE box (x0, y0, x1, y1).
    Returns the exact tight foreground pixel bbox (rx0, ry0, rx1, ry1) on canvas.
    """
    x0, y0, x1, y1 = box
    bw = max(4, x1 - x0)
    bh = max(4, y1 - y0)
    avail_w = bw * (1.0 - 2 * pad_frac)
    avail_h = bh * (1.0 - 2 * pad_frac)

    # Measure at reference size 200px to get exact aspect ratio
    ref_size = 200
    tmp = Image.new("RGBA", (1, 1))
    td = ImageDraw.Draw(tmp)

    def measure(sz):
        total_w = 0
        min_top = 1e9
        max_bot = -1e9
        parts = []
        for idx, (text, fname, col) in enumerate(spans):
            fnt = load_font(fname, sz)
            bb = td.textbbox((0, 0), text, font=fnt)
            tw = bb[2] - bb[0]
            adv = td.textlength(text, font=fnt)
            min_top = min(min_top, bb[1])
            max_bot = max(max_bot, bb[3])
            parts.append((text, fnt, col, bb, adv))
            total_w += adv
        total_w += tracking_px * max(0, sum(len(s[0]) for s in spans) - 1)
        return total_w, max_bot - min_top, min_top, parts

    ref_w, ref_h, _, _ = measure(ref_size)
    scale = min(avail_w / max(1.0, ref_w), avail_h / max(1.0, ref_h))
    font_sz = max(8, int(math.floor(ref_size * scale)))

    # Refine downwards if slightly over
    while font_sz > 8:
        tw, th, min_top, parts = measure(font_sz)
        if tw <= avail_w + 0.5 and th <= avail_h + 0.5:
            break
        font_sz -= 1

    # Render onto a clean scratch layer so we can measure exact non-empty alpha bbox
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    if align == "left":
        cur_x = x0 + bw * pad_frac
    elif align == "right":
        cur_x = x1 - bw * pad_frac - tw
    else:
        cur_x = x0 + (bw - tw) * 0.5
    base_y = y0 + (bh - th) * 0.5 - min_top

    for text, fnt, col, bb, adv in parts:
        if tracking_px == 0:
            ld.text((cur_x, base_y), text, font=fnt, fill=col + (255,))
            cur_x += adv
        else:
            for ch in text:
                ld.text((cur_x, base_y), ch, font=fnt, fill=col + (255,))
                cur_x += td.textlength(ch, font=fnt) + tracking_px

    arr = np.array(layer)
    ys, xs = np.nonzero(arr[:, :, 3] > 20)
    if len(xs) == 0:
        raise RuntimeError(f"Text rendered empty for spans={spans} in box={box}")
    rx0, ry0, rx1, ry1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    canvas.alpha_composite(layer)
    return (rx0, ry0, rx1, ry1), arr[:, :, 3] > 20


# ---------------------------------------------------------------------------
# Airframe 3D Geometry + UV G-Buffer Builder
# ---------------------------------------------------------------------------

AIRFRAME_SPECS = {
    "a320": {
        "src_gltf": "liveries/a320-wal-lv.gltf",
        "main_img": 3,
        "secondary_imgs": {},
        "fus_r": 2.18,
        "fus_y": (1.55, 6.04),
        "win_y": (4.343, 4.785),
        "door1_aft_z": 6.04,
        "door2_fwd_z": 21.0,
        "cockpit_box": (1.0, 3.8, 4.1, 5.2),
        "fin_z_min": 28.5,
        "hstab_z_min": 32.0,
        "nacelle_box": (2.8, 7.5, 0.5, 3.6, 10.5, 17.5),  # |x0|,|x1|, y0,y1, z0,z1
        "winglet_x_min": 16.2,
    },
    "a321": {
        "src_gltf": "liveries/a321-gxa-lv.gltf",
        "main_img": 3,
        "secondary_imgs": {},
        "fus_r": 2.18,
        "fus_y": (1.64, 6.06),
        "win_y": (4.340, 4.780),
        "door1_aft_z": 6.04,
        "door2_fwd_z": 13.26,
        "cockpit_box": (1.0, 3.8, 4.1, 5.2),
        "fin_z_min": 35.5,
        "hstab_z_min": 39.0,
        "nacelle_box": (2.8, 7.5, 0.5, 3.6, 14.5, 22.0),
        "winglet_x_min": 16.2,
    },
    "a333": {
        "src_gltf": "liveries/a333-aca-lv.gltf",
        "main_img": 2,
        "secondary_imgs": {},
        "fus_r": 2.98,
        "fus_y": (2.04, 8.27),
        "win_y": (5.80, 6.18),  # painted windows for passenger A333
        "door1_aft_z": 7.5,
        "door2_fwd_z": 25.0,
        "cockpit_box": (0.8, 4.1, 5.7, 7.2),
        "fin_z_min": 49.0,
        "hstab_z_min": 55.5,
        "nacelle_box": None,
        "winglet_x_min": 28.5,
    },
    "a359": {
        "src_gltf": "liveries/a359-uae-lv.gltf",
        "main_img": 1,
        "secondary_imgs": {},
        "fus_r": 3.22,
        "fus_y": (1.86, 8.75),
        "win_y": (5.995, 6.503),
        "door1_aft_z": 8.68,
        "door2_fwd_z": 17.22,
        "cockpit_box": (1.2, 4.1, 5.7, 7.1),
        "fin_z_min": 53.0,
        "hstab_z_min": 57.5,
        "nacelle_box": (6.5, 13.0, 0.4, 4.8, 21.0, 29.0),
        "winglet_x_min": 29.5,
    },
    "a35k": {
        "src_gltf": "liveries/a35k-jal-lv.gltf",
        "main_img": 1,
        "secondary_imgs": {},
        "fus_r": 3.22,
        "fus_y": (1.86, 8.75),
        "win_y": (5.995, 6.503),
        "door1_aft_z": 8.68,
        "door2_fwd_z": 21.03,
        "cockpit_box": (1.2, 4.1, 5.7, 7.1),
        "fin_z_min": 60.0,
        "hstab_z_min": 64.5,
        "nacelle_box": (6.5, 13.0, 0.4, 4.8, 23.0, 33.0),
        "winglet_x_min": 29.5,
    },
    "b738": {
        "src_gltf": "liveries/b738-kai-lv.gltf",
        "main_img": 2,
        "secondary_imgs": {},
        "fus_r": 1.88,
        "fus_y": (1.16, 5.18),
        "win_y": (3.553, 3.898),
        "door1_aft_z": 6.91,
        "door2_fwd_z": 18.0,
        "cockpit_box": (1.1, 3.6, 3.3, 4.3),
        "fin_z_min": 26.0,
        "hstab_z_min": 33.5,
        "nacelle_box": (3.2, 7.0, 0.2, 2.8, 12.0, 19.5),
        "winglet_x_min": 16.5,
    },
    "b77w": {
        "src_gltf": "liveries/b77w-aca-lv.gltf",
        "main_img": 0,  # fuselage
        "fin_img": 7,   # tail fin + engine lips
        "secondary_imgs": {
            4: ("white_surround", 512),  # AFR4BRI_surface (window surrounds, hero 1024/lod 512)
            5: ("belly_match", 256),     # AFR1rac_surface (wing root fairing)
            6: ("belly_match", 256),     # AFR3BRI_surface (lower belly)
            9: ("nacelle", 256),         # AFR8BRI_surface/chrome (nacelle!)
            12: ("belly_match", 256),    # AFR3_surface (belly patch)
        },
        "fus_r": 3.25,
        "fus_y": (2.28, 8.99),
        "win_y": (5.992, 6.662),  # exact cabin windows between L1 and L2
        "door1_aft_z": 7.05,
        "door2_fwd_z": 16.05,
        "cockpit_box": (0.8, 4.0, 5.8, 7.2),
        "fin_z_min": 59.5,
        "hstab_z_min": 62.0,
        "nacelle_box": (7.0, 12.5, 0.5, 5.0, 24.5, 42.0),
        "winglet_x_min": 999.0,
    },
    "b789": {
        "src_gltf": "liveries/b789-amx-lv.gltf",
        "main_img": 0,
        "secondary_imgs": {
            1: ("nacelle", 256),
        },
        "fus_r": 3.31,
        "fus_y": (1.94, 8.73),
        "win_y": (5.932, 6.465),
        "door1_aft_z": 8.13,
        "door2_fwd_z": 33.8,
        "cockpit_box": (1.0, 4.0, 5.6, 6.9),
        "fin_z_min": 50.5,
        "hstab_z_min": 54.0,
        "nacelle_box": None,  # B789 nacelles are on dedicated img1; never tag img0 wing panels above engine!
        "winglet_x_min": 27.8,
    },
    "crj9": {
        "src_gltf": "liveries/crj9-jia-lv.gltf",
        "main_img": 1,
        "secondary_imgs": {
            6: ("nacelle", 256),
            8: ("winglet", 256),
        },
        "fus_r": 1.45,
        "fus_y": (0.95, 3.89),
        "win_y": (2.797, 3.145),
        "door1_aft_z": 5.75,
        "door2_fwd_z": 18.0,
        "cockpit_box": (1.2, 3.9, 2.7, 3.5),
        "fin_z_min": 28.0,
        "hstab_z_min": 31.0,
        "nacelle_box": (1.8, 3.5, 2.3, 4.2, 25.0, 30.5),
        "winglet_x_min": 11.8,
    },
}


def ensure_uv_cache():
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    missing = []
    for af, spec in AIRFRAME_SPECS.items():
        if not (CACHE_DIR / f"{af}.json").exists():
            missing.append(f"{af}={spec['src_gltf']}")
    if missing:
        cmd = ["node", str(EXTRACT_SCRIPT), "--out", str(CACHE_DIR), *missing]
        subprocess.run(cmd, check=True)


def classify_triangle(af: str, p0, p1, p2, img_idx: int):
    spec = AIRFRAME_SPECS[af]
    c = (p0 + p1 + p2) / 3.0
    n = np.cross(p1 - p0, p2 - p0)
    nl = np.linalg.norm(n)
    if nl > 1e-9:
        n = n / nl
    x, y, z = float(c[0]), float(c[1]), float(c[2])
    nx = float(n[0])
    fus_r = spec["fus_r"]
    fus_top = spec["fus_y"][1]

    # Dedicated secondary images
    if af == "b789" and img_idx == 1:
        return PART_NACELLE, c, n
    if af == "b77w" and img_idx == 9:
        return PART_NACELLE, c, n
    if af == "b77w" and img_idx == 4:
        return PART_WHITE_TRIM, c, n
    if af == "crj9" and img_idx == 6:
        return PART_NACELLE, c, n
    if af == "crj9" and img_idx == 8:
        return PART_WINGLET, c, n

    # Nacelle check before wing check
    nb = spec["nacelle_box"]
    if nb is not None:
        ax0, ax1, ny0, ny1, nz0, nz1 = nb
        if ax0 <= abs(x) <= ax1 and ny0 <= y <= ny1 and nz0 <= z <= nz1:
            return PART_NACELLE, c, n

    # Winglet check
    if abs(x) >= spec["winglet_x_min"]:
        return PART_WINGLET, c, n

    # Vertical stabilizer (fin)
    if af == "b77w" and img_idx == 7:
        fin_y_thresh = fus_top - 0.65
    elif af == "b789":
        fin_y_thresh = fus_top - 0.25
    elif af == "crj9":
        fin_y_thresh = fus_top - 0.15
    else:
        fin_y_thresh = fus_top + 0.15
    if y > fin_y_thresh and z > spec["fin_z_min"] and abs(x) < 1.55:
        if abs(nx) < 0.18:
            return PART_FIN_EDGE, c, n
        return (PART_FIN_PORT if nx < 0 else PART_FIN_STBD), c, n

    # Horizontal stabilizer (only outer span away from tailcone)
    if z > spec["hstab_z_min"] and abs(x) > 1.85 and y < fus_top + 2.5:
        return PART_HORIZ_STAB, c, n

    fus_mid_y = 0.5 * (spec["fus_y"][0] + fus_top)
    horizontal = abs(n[1]) > max(abs(nx), abs(n[2]))
    # A low wing root can still lie within the fuselage's maximum radius.
    if abs(x) > fus_r + 0.50 or (horizontal and y < fus_mid_y and abs(x) > fus_r * 0.88):
        return PART_WING, c, n

    # Keep the dorsal surface on the neutral base coat. Side titles are projected
    # onto the lateral faces even where their vertical range reaches the crown.
    if horizontal and y >= fus_mid_y:
        return PART_FUSELAGE_TOP, c, n
    if y >= fus_mid_y:
        return (PART_FUSELAGE_PORT_UPPER if x < 0 else PART_FUSELAGE_STBD_UPPER), c, n
    return (PART_FUSELAGE_PORT if x < 0 else PART_FUSELAGE_STBD), c, n


def rasterize_uv_gbuffer(af: str, geom: dict, target_img_idx: int, res: int = 2048):
    """Rasterize all triangles belonging to target_img_idx into a res x res UV G-buffer.
    Stores part_id, world (X, Y, Z), and unit normal nx per pixel.
    """
    part_buf = np.zeros((res, res), dtype=np.uint8)
    pos_buf = np.zeros((res, res, 3), dtype=np.float32)
    nx_buf = np.zeros((res, res), dtype=np.float32)
    prio_buf = np.zeros((res, res), dtype=np.uint8)

    # Shared atlas texels must stay neutral on the wing and crown.
    PRIO = {
        PART_NONE: 0,
        PART_HORIZ_STAB: 9,
        PART_WING: 9,
        PART_FIN_EDGE: 3,
        PART_NACELLE: 4,
        PART_WINGLET: 4,
        PART_WHITE_TRIM: 5,
        PART_FUSELAGE_PORT: 6,
        PART_FUSELAGE_STBD: 6,
        PART_FUSELAGE_PORT_UPPER: 7,
        PART_FUSELAGE_STBD_UPPER: 7,
        PART_FIN_PORT: 8,
        PART_FIN_STBD: 8,
        PART_FUSELAGE_TOP: 9,
    }

    fin_port_tris = []
    fin_stbd_tris = []

    for prim in geom["primitives"]:
        if prim["imgIdx"] != target_img_idx:
            continue
        for t in prim["tris"]:
            if t[3] is None:
                continue
            p0 = np.array(t[0], dtype=np.float32)
            p1 = np.array(t[1], dtype=np.float32)
            p2 = np.array(t[2], dtype=np.float32)
            part, c, n = classify_triangle(af, p0, p1, p2, target_img_idx)
            if part == PART_FIN_PORT:
                fin_port_tris.append((p0, p1, p2))
            elif part == PART_FIN_STBD:
                fin_stbd_tris.append((p0, p1, p2))

            u0, v0 = t[3][0] % 1.0, t[3][1] % 1.0
            u1, v1 = t[4][0] % 1.0, t[4][1] % 1.0
            u2, v2 = t[5][0] % 1.0, t[5][1] % 1.0
            # Guard against wrap-around seam triangles
            if max(u0, u1, u2) - min(u0, u1, u2) > 0.45 or max(v0, v1, v2) - min(v0, v1, v2) > 0.45:
                continue

            x0, y0 = u0 * res, v0 * res
            x1, y1 = u1 * res, v1 * res
            x2, y2 = u2 * res, v2 * res

            ix0 = max(0, int(math.floor(min(x0, x1, x2))))
            ix1 = min(res - 1, int(math.ceil(max(x0, x1, x2))))
            iy0 = max(0, int(math.floor(min(y0, y1, y2))))
            iy1 = min(res - 1, int(math.ceil(max(y0, y1, y2))))
            if ix1 < ix0 or iy1 < iy0:
                continue

            denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(denom) < 1e-6:
                continue
            inv_d = 1.0 / denom

            xs = np.arange(ix0, ix1 + 1, dtype=np.float32) + 0.5
            ys = np.arange(iy0, iy1 + 1, dtype=np.float32) + 0.5
            gx, gy = np.meshgrid(xs, ys)

            w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) * inv_d
            w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) * inv_d
            w2 = 1.0 - w0 - w1

            eps = -1e-4
            inside = (w0 >= eps) & (w1 >= eps) & (w2 >= eps)
            if not np.any(inside):
                continue

            pr = PRIO[part]
            sub_prio = prio_buf[iy0 : iy1 + 1, ix0 : ix1 + 1]
            # For fuselage overlaps (e.g. a320 dorsal/fairing strip), prefer larger |nx|
            mask = inside & ((pr > sub_prio) | ((pr == sub_prio) & (abs(n[0]) > np.abs(nx_buf[iy0 : iy1 + 1, ix0 : ix1 + 1]))))
            if not np.any(mask):
                continue

            sub_part = part_buf[iy0 : iy1 + 1, ix0 : ix1 + 1]
            sub_pos = pos_buf[iy0 : iy1 + 1, ix0 : ix1 + 1]
            sub_nx = nx_buf[iy0 : iy1 + 1, ix0 : ix1 + 1]

            sub_part[mask] = part
            sub_prio[mask] = pr
            sub_nx[mask] = float(n[0])
            w0m, w1m, w2m = w0[mask], w1[mask], w2[mask]
            sub_pos[mask, 0] = w0m * p0[0] + w1m * p1[0] + w2m * p2[0]
            sub_pos[mask, 1] = w0m * p0[1] + w1m * p1[1] + w2m * p2[1]
            sub_pos[mask, 2] = w0m * p0[2] + w1m * p1[2] + w2m * p2[2]

    return {
        "res": res,
        "part": part_buf,
        "pos": pos_buf,
        "nx": nx_buf,
        "fin_port_tris": fin_port_tris,
        "fin_stbd_tris": fin_stbd_tris,
    }


def build_fin_profile_mask(fin_tris: list, ppm: float = 80.0):
    """Rasterize the 3D fin triangles onto a 2D (Z, Y) side-profile boolean mask."""
    if not fin_tris:
        return None
    pts = np.array([v for tri in fin_tris for v in tri], dtype=np.float32)
    z0, z1 = float(pts[:, 2].min()), float(pts[:, 2].max())
    y0, y1 = float(pts[:, 1].min()), float(pts[:, 1].max())
    pad = 0.5
    z0 -= pad
    z1 += pad
    y0 -= pad
    y1 += pad
    W = max(64, int(math.ceil((z1 - z0) * ppm)))
    H = max(64, int(math.ceil((y1 - y0) * ppm)))
    im = Image.new("L", (W, H), 0)
    dr = ImageDraw.Draw(im)
    for p0, p1, p2 in fin_tris:
        poly = [
            ((float(p[2]) - z0) * ppm, (y1 - float(p[1])) * ppm)
            for p in (p0, p1, p2)
        ]
        dr.polygon(poly, fill=255)
    mask = np.array(im) > 127
    mask = ndimage.binary_closing(mask, iterations=3)
    mask = ndimage.binary_fill_holes(mask)
    # Keep only the largest connected component (the actual vertical stabilizer fin)
    labeled, ncomp = ndimage.label(mask)
    if ncomp > 1:
        sizes = ndimage.sum(mask, labeled, range(1, ncomp + 1))
        best_id = int(np.argmax(sizes)) + 1
        mask = labeled == best_id
    return {"mask": mask, "z0": z0, "z1": z1, "y0": y0, "y1": y1, "ppm": ppm, "W": W, "H": H}


def find_safe_fin_box(fin_prof: dict, margin_m: float = 0.42, aspect_hint: float = 1.2, y_frac_range=(0.24, 0.82)):
    """Find a clean rectangle strictly INSIDE the isotropically eroded fin polygon mask.
    Returns (safe_mask, rect_px=(x0,y0,x1,y1), rect_zy=(z_left, y_bot, z_right, y_top)).
    """
    ppm = fin_prof["ppm"]
    dist = ndimage.distance_transform_edt(fin_prof["mask"])
    safe = dist >= (margin_m * ppm)
    if np.count_nonzero(safe) < 100:
        safe = dist >= (margin_m * 0.55 * ppm)
    H, W = safe.shape

    fin_ys = np.nonzero(fin_prof["mask"])[0]
    fy_top, fy_bot = int(fin_ys.min()), int(fin_ys.max())
    fh = fy_bot - fy_top
    row_lo = int(fy_bot - y_frac_range[1] * fh)
    row_hi = int(fy_bot - y_frac_range[0] * fh)

    row_bounds = {}
    for r in range(max(0, row_lo), min(H, row_hi + 1)):
        cols = np.nonzero(safe[r])[0]
        if len(cols) >= 8:
            row_bounds[r] = (int(cols[0]), int(cols[-1]) + 1)

    best = None
    rows = sorted(row_bounds.keys())
    step = max(1, len(rows) // 80)
    for i in range(0, len(rows), step):
        r0 = rows[i]
        lx, rx = row_bounds[r0]
        for j in range(i + step, len(rows), step):
            r1 = rows[j]
            # Tighten lx, rx over all rows in [r0, r1]
            for r_mid in range(rows[j - step] + 1, r1 + 1):
                if r_mid not in row_bounds:
                    lx, rx = 1, 0
                    break
                lx = max(lx, row_bounds[r_mid][0])
                rx = min(rx, row_bounds[r_mid][1])
            bw = rx - lx
            bh = r1 - r0
            if bw < 10:
                break
            if bh < 10:
                continue
            fit_h = min(bh, bw / aspect_hint)
            fit_w = fit_h * aspect_hint
            score = fit_w * fit_h
            mid_frac = (fy_bot - 0.5 * (r0 + r1)) / max(1, fh)
            score *= 1.0 - 0.25 * abs(mid_frac - 0.54)
            if best is None or score > best[0]:
                if np.all(safe[r0:r1, lx:rx]):
                    best = (score, (lx, r0, rx, r1))

    assert best is not None, "Could not find inscribed safe box inside fin polygon"
    x0, y0, x1, y1 = best[1]
    assert np.all(safe[y0:y1, x0:x1]), "Selected fin box escaped eroded safe mask!"
    z_l = fin_prof["z0"] + x0 / ppm
    z_r = fin_prof["z0"] + x1 / ppm
    y_t = fin_prof["y1"] - y0 / ppm
    y_b = fin_prof["y1"] - y1 / ppm
    return safe, (x0, y0, x1, y1), (z_l, y_b, z_r, y_t)


def dilate_rgb(rgb: np.ndarray, valid: np.ndarray, max_dist: float = 4.0) -> np.ndarray:
    """Fill uncovered UV pixels within max_dist of a valid UV pixel to prevent mipmap halos
    without bleeding dark colours across empty gaps between separate UV islands.
    """
    if np.all(valid) or not np.any(valid):
        return rgb
    dist, inds = ndimage.distance_transform_edt(~valid, return_distances=True, return_indices=True)
    out = rgb.copy()
    near = (~valid) & (dist <= max_dist)
    out[near] = rgb[inds[0, near], inds[1, near]]
    return out


def sample_bilinear(img_arr: np.ndarray, fx: np.ndarray, fy: np.ndarray) -> np.ndarray:
    """Bilinear sample HxWx3 uint8 array at float pixel coords (fx, fy)."""
    H, W = img_arr.shape[:2]
    fx = np.clip(fx, 0.0, W - 1.001)
    fy = np.clip(fy, 0.0, H - 1.001)
    x0 = fx.astype(np.int32)
    y0 = fy.astype(np.int32)
    x1 = np.minimum(x0 + 1, W - 1)
    y1 = np.minimum(y0 + 1, H - 1)
    dx = (fx - x0)[:, None]
    dy = (fy - y0)[:, None]
    c00 = img_arr[y0, x0].astype(np.float32)
    c10 = img_arr[y0, x1].astype(np.float32)
    c01 = img_arr[y1, x0].astype(np.float32)
    c11 = img_arr[y1, x1].astype(np.float32)
    out = (c00 * (1 - dx) + c10 * dx) * (1 - dy) + (c01 * (1 - dx) + c11 * dx) * dy
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


# ---------------------------------------------------------------------------
# Vector Emblem Drawing Helpers (CC0 original geometric primitives)
# ---------------------------------------------------------------------------

def draw_maple_leaf(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, color):
    """Crisp symmetric stylized Canadian maple leaf inside circle radius r."""
    # Classic 11-point geometric maple leaf polygon (normalized to [-1, 1])
    pts_norm = [
        (0.00, -0.95),
        (0.14, -0.60), (0.32, -0.66), (0.24, -0.26),
        (0.56, -0.44), (0.52, -0.24), (0.86, -0.28),
        (0.72, -0.02), (0.88, 0.10), (0.46, 0.24),
        (0.52, 0.38), (0.08, 0.34), (0.07, 0.88),
        (-0.07, 0.88), (-0.08, 0.34), (-0.52, 0.38),
        (-0.46, 0.24), (-0.88, 0.10), (-0.72, -0.02),
        (-0.86, -0.28), (-0.52, -0.24), (-0.56, -0.44),
        (-0.24, -0.26), (-0.32, -0.66), (-0.14, -0.60),
    ]
    pts = [(cx + px * r, cy + py * r) for px, py in pts_norm]
    draw.polygon(pts, fill=color)


def draw_globe_emblem(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, color):
    """Stylized wire-frame globe emblem inside circle radius r."""
    lw = max(3, int(round(r * 0.11)))
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=color, width=lw)
    draw.ellipse((cx - r * 0.50, cy - r, cx + r * 0.50, cy + r), outline=color, width=max(2, lw - 1))
    draw.line((cx, cy - r, cx, cy + r), fill=color, width=max(2, lw - 1))
    draw.line((cx - r, cy, cx + r, cy), fill=color, width=max(2, lw - 1))
    # Latitude arcs
    for sgn in (-1, 1):
        dy = sgn * r * 0.44
        dx = math.sqrt(max(0.0, r * r - dy * dy))
        draw.line((cx - dx, cy + dy, cx + dx, cy + dy), fill=color, width=max(2, lw - 1))


def draw_jal_crane(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, red, white):
    """Stylized geometric Tsurumaru crane disc inside circle radius r."""
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=red)
    # Wing & neck cutouts in white
    pts_top = [
        (cx - r * 0.68, cy + r * 0.08),
        (cx - r * 0.05, cy - r * 0.08),
        (cx + r * 0.52, cy - r * 0.62),
        (cx + r * 0.30, cy - r * 0.05),
        (cx + r * 0.72, cy + r * 0.18),
        (cx + r * 0.10, cy + r * 0.14),
        (cx - r * 0.45, cy + r * 0.55),
        (cx - r * 0.25, cy + r * 0.16),
    ]
    draw.polygon(pts_top, fill=white)
    # Upper crest notch
    draw.polygon([
        (cx - r * 0.55, cy - r * 0.52),
        (cx - r * 0.02, cy - r * 0.14),
        (cx - r * 0.22, cy - r * 0.74),
    ], fill=white)


def draw_amx_eagle(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, navy, silver):
    """Stylized Aeromexico silver medallion with bold geometric eagle silhouette inside r."""
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=silver)
    # Bold stylized eagle head & swept feathers facing right/forward
    eagle = [
        (cx - r * 0.85, cy - r * 0.20),
        (cx - r * 0.10, cy - r * 0.32),
        (cx + r * 0.25, cy - r * 0.72),
        (cx + r * 0.15, cy - r * 0.22),
        (cx + r * 0.78, cy - r * 0.08),
        (cx + r * 0.42, cy + r * 0.16),
        (cx + r * 0.68, cy + r * 0.42),
        (cx + r * 0.05, cy + r * 0.28),
        (cx - r * 0.32, cy + r * 0.74),
        (cx - r * 0.28, cy + r * 0.18),
    ]
    draw.polygon(eagle, fill=navy)


def draw_tiare_flower(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, white, center_col):
    """Stylized 6-petal Tahitian Tiare flower inside circle radius r."""
    for k in range(6):
        ang = math.radians(k * 60 - 15)
        ca, sa = math.cos(ang), math.sin(ang)
        pa, qa = -sa, ca
        pts = [
            (cx + ca * r * 0.14, cy + sa * r * 0.14),
            (cx + ca * r * 0.55 + pa * r * 0.24, cy + sa * r * 0.55 + qa * r * 0.24),
            (cx + ca * r * 0.96, cy + sa * r * 0.96),
            (cx + ca * r * 0.55 - pa * r * 0.24, cy + sa * r * 0.55 - qa * r * 0.24),
        ]
        draw.polygon(pts, fill=white)
    draw.ellipse((cx - r * 0.16, cy - r * 0.16, cx + r * 0.16, cy + r * 0.16), fill=center_col)


# ---------------------------------------------------------------------------
# The 12 Target Liveries Configuration
# ---------------------------------------------------------------------------

LIVERIES = [
    {
        "key": "a320-wal-lv",
        "airframe": "a320",
        "airline": "World Atlantic Airlines",
        "base": "#f5f7fa",
        "wing_grey": "#e4e8ec",
        "belly": {"y_max": 3.45, "color": "#0c2a54", "stripe_h": 0.28, "stripe_color": "#1a8fd4"},
        "title": {
            "spans": [("WORLD ATLANTIC", "sans_bold", "#0c2a54")],
            "y_range": (4.92, 5.56),
            "z_range": (6.6, 19.2),
        },
        "tail": {"bg": "#0c2a54", "diag_stripe": "#1a8fd4", "emblem": ("globe", "#ffffff")},
        "nacelle": {"base": "#0c2a54", "band": "#1a8fd4", "lip": "#c8cfd6"},
        "winglet": {"base": "#0c2a54", "tip": "#1a8fd4"},
    },
    {
        "key": "a321-gxa-lv",
        "airframe": "a321",
        "airline": "GlobalX",
        "base": "#f5f7fa",
        "wing_grey": "#e4e8ec",
        "aft_wrap": {"z_start": 36.8, "color": "#0a2857", "slope": 0.42},
        "title": {
            "spans": [("GLOBAL", "sans_bold", "#0a2857"), ("X", "sans_bold", "#00a6e2")],
            "y_range": (4.92, 5.62),
            "z_range": (6.5, 13.0),  # cleanly between Door L1 (6.04) and Door L2 (13.26)
        },
        "tail": {"bg": "#0a2857", "emblem": ("globalx", "#ffffff", "#00a6e2")},
        "nacelle": {"base": "#0a2857", "band": "#00a6e2", "lip": "#c8cfd6"},
        "winglet": {"base": "#0a2857", "tip": "#00a6e2"},
    },
    {
        "key": "a333-aca-lv",
        "airframe": "a333",
        "airline": "Air Canada",
        "base": "#f5f7fa",
        "wing_grey": "#e4e8ec",
        "belly": {"y_max": 3.65, "color": "#181c22"},
        "painted_windows": {"y_center": 5.99, "h": 0.34, "sections": [(8.2, 16.5), (18.8, 34.5), (37.2, 50.8)]},
        "title": {
            "spans": [("AIR CANADA", "sans_bold", "#181c22")],
            "y_range": (6.42, 7.36),
            "z_range": (9.2, 24.5),
        },
        "tail": {"bg": "#181c22", "emblem": ("maple", "#d61f26")},
        "nacelle": {"base": "#f5f7fa", "lip": "#c8cfd6"},
        "winglet": {"base": "#181c22", "tip": "#d61f26"},
    },
    {
        "key": "a333-maa-lv",
        "airframe": "a333",
        "airline": "Mas Air Cargo",
        "freighter": True,
        "base": "#f5f7fa",
        "wing_grey": "#e4e8ec",
        "aft_wrap": {"z_start": 44.0, "color": "#0d1e42", "accent": "#f26522", "accent2": "#00a8c6", "slope": 0.55},
        "title": {
            "spans": [("mas", "sans_bold", "#0d1e42"), (" CARGO", "sans_bold", "#f26522")],
            "y_range": (5.25, 6.45),
            "z_range": (9.5, 26.5),
        },
        "tail": {
            "bg": "#0d1e42",
            "le_ribbons": ("#f26522", "#00a8c6"),
            "emblem": ("text", "mas", "sans_bold", "#ffffff", 1.85),
        },
        "nacelle": {"base": "#f5f7fa", "lip": "#c8cfd6"},
        "winglet": {"base": "#0d1e42", "tip": "#f26522"},
    },
    {
        "key": "a359-uae-lv",
        "airframe": "a359",
        "airline": "Emirates",
        "base": "#f6f7f9",
        "wing_grey": "#e4e8ec",
        "belly": {"y_max": 3.50, "color": "#e2e6eb"},
        "aft_wrap": {"z_start": 50.5, "color": "#c8102e", "accent": "#00732f", "slope": 0.65},
        "title": {
            "spans": [("Emirates", "serif_bold", "#b6862c")],
            "y_range": (6.74, 7.98),
            "z_range": (9.0, 17.0),  # strictly between L1 (8.68) and L2 (17.22)
        },
        "tail": {"bg": "#f6f7f9", "uae_flag": True},
        "nacelle": {"base": "#f6f7f9", "band": "#c29438", "lip": "#c8cfd6"},
        "winglet": {"base": "#c8102e", "tip": "#00732f"},
    },
    {
        "key": "a35k-jal-lv",
        "airframe": "a35k",
        "airline": "Japan Airlines",
        "base": "#f7f8fa",
        "wing_grey": "#e4e8ec",
        "title": {
            "spans": [("JAPAN AIRLINES", "sans_bold", "#181c22")],
            "y_range": (6.78, 7.82),
            "z_range": (9.2, 20.6),  # strictly between L1 (8.68) and L2 (21.03)
        },
        "tail": {"bg": "#f7f8fa", "emblem": ("jal_crane", "#c80815", "#ffffff")},
        "nacelle": {"base": "#f7f8fa", "lip": "#c8cfd6"},
        "winglet": {"base": "#f7f8fa", "tip": "#c80815"},
    },
    {
        "key": "b738-kai-lv",
        "airframe": "b738",
        "airline": "KaiserAir",
        "base": "#f5f7fa",
        "wing_grey": "#e4e8ec",
        "cheatline": {"y0": 3.16, "y1": 3.40, "color": "#6b1024", "gold_y0": 3.06, "gold_y1": 3.16, "gold": "#c89e3c"},
        "title": {
            "spans": [("KAISERAIR", "serif_bold", "#6b1024")],
            "y_range": (4.06, 4.72),
            "z_range": (7.3, 16.0),  # cleanly aft of L1 (6.91)
        },
        "tail": {
            "bg": "#6b1024",
            "le_accent": "#c89e3c",
            "emblem": ("text", "KA", "serif_bold", "#ffffff", 1.45),
        },
        "nacelle": {"base": "#6b1024", "band": "#c89e3c", "lip": "#c8cfd6"},
        "winglet": {"base": "#6b1024", "tip": "#c89e3c"},
    },
    {
        "key": "b77w-aca-lv",
        "airframe": "b77w",
        "airline": "Air Canada",
        "base": "#f5f7fa",
        "wing_grey": "#e4e8ec",
        "belly": {"y_max": 4.45, "color": "#181c22"},
        "title": {
            "spans": [("AIR CANADA", "sans_bold", "#181c22")],
            "y_range": (6.84, 7.56),
            "z_range": (7.9, 16.4),  # strictly between L1 (7.69) and L2 (16.85), below side UV seam
        },
        "tail": {"bg": "#181c22", "emblem": ("maple", "#d61f26")},
        # Clean bright silver-white nacelle with subtle red/charcoal ring (NO black nacelle blob!)
        "nacelle": {"base": "#eef1f5", "band": "#d61f26", "band2": "#2a313b", "lip": "#c8cfd6"},
        "winglet": {"base": "#e4e8ec", "tip": "#e4e8ec"},
        "fix_transparent_nav": True,
    },
    {
        "key": "b789-amx-lv",
        "airframe": "b789",
        "airline": "Aeromexico",
        "base": "#f5f7fa",
        "wing_grey": "#e4e8ec",
        "belly": {"y_max": 4.35, "color": "#0b2244", "stripe_h": 0.24, "stripe_color": "#ce1126"},
        "title": {
            "spans": [("AEROMEXICO", "sans_bold", "#0b2244")],
            "y_range": (6.76, 7.82),
            "z_range": (8.8, 17.8),
        },
        "tail": {"bg": "#0b2244", "emblem": ("amx_eagle", "#0b2244", "#dce2e8")},
        "nacelle": {"base": "#0b2244", "band": "#ce1126", "lip": "#c8cfd6"},
        "winglet": {"base": "#0b2244", "tip": "#ce1126"},
    },
    {
        "key": "b789-ana-lv",
        "airframe": "b789",
        "airline": "All Nippon Airways",
        "base": "#f5f7fa",
        "wing_grey": "#e4e8ec",
        "belly": {"y_max": 3.55, "color": "#e2e6eb"},
        "cheatline": {"y0": 5.18, "y1": 5.56, "color": "#003087", "gold_y0": 5.02, "gold_y1": 5.18, "gold": "#009bdb"},
        "title": {
            "spans": [("ANA  ", "sans_bold", "#003087"), ("Inspiration of JAPAN", "sans_segoe", "#009bdb")],
            "y_range": (6.76, 7.82),
            "z_range": (8.8, 28.5),  # cleanly aft of L1 (8.13) on flat cylindrical fuselage!
        },
        "tail": {
            "bg": "#003087",
            "le_accent": "#009bdb",
            "emblem": ("text", "ANA", "sans_bold_italic", "#ffffff", 2.05),
        },
        "nacelle": {"base": "#f5f7fa", "band": "#003087", "lip": "#c8cfd6"},
        "winglet": {"base": "#003087", "tip": "#009bdb"},
    },
    {
        "key": "b789-tht-lv",
        "airframe": "b789",
        "airline": "Air Tahiti Nui",
        "base": "#f5f7fa",
        "wing_grey": "#e4e8ec",
        "aft_wrap": {"z_start": 44.5, "color": "#0077a8", "accent": "#20b8d4", "accent2": "#0c2a54", "slope": 0.48},
        "title": {
            "spans": [("Air Tahiti Nui", "serif_bold", "#0077a8")],
            "y_range": (6.76, 7.82),
            "z_range": (9.0, 21.5),
        },
        "tail": {
            "bg": "#0c2a54",
            "upper_bg": "#20b8d4",
            "emblem": ("tiare", "#ffffff", "#0077a8"),
        },
        "nacelle": {"base": "#0077a8", "band": "#20b8d4", "lip": "#c8cfd6"},
        "winglet": {"base": "#0077a8", "tip": "#20b8d4"},
    },
    {
        "key": "crj9-jia-lv",
        "airframe": "crj9",
        "airline": "PSA Airlines (American Eagle)",
        "base": "#e4e8ee",
        "wing_grey": "#dde2e8",
        "title": {
            "spans": [("American Eagle", "sans_bold", "#1b2430")],
            "y_range": (3.24, 3.74),
            "z_range": (6.1, 15.8),  # cleanly aft of L1 (5.75), strictly above win_top (3.145)
        },
        "tail": {"bg": "#e4e8ee", "aa_flag": True},
        "nacelle": {"base": "#e4e8ee", "lip": "#c2c9d1"},
        "winglet": {"base": "#004a99", "tip": "#c8102e"},
    },
]


# ---------------------------------------------------------------------------
# Side-Profile Fuselage & Fin Canvas Painters
# ---------------------------------------------------------------------------

def render_fuselage_canvases(cfg: dict, af_spec: dict, L: float):
    """Render high-res PORT and STARBOARD fuselage side canvases and verify title constraints.
    Canvas coordinates: X = longitudinal (0..L*ppm), Y = vertical (y_top down to y_bot).
    Port canvas is mirrored horizontally when rendering text so text reads left-to-right from tail to nose!
    """
    ppm = 48.0
    y_bot, y_top = af_spec["fus_y"][0] - 0.5, af_spec["fus_y"][1] + 0.5
    W = int(math.ceil(L * ppm))
    H = int(math.ceil((y_top - y_bot) * ppm))
    base_rgb = hex_rgb(cfg["base"])

    def z_to_px(z):
        return z * ppm

    def y_to_px(y):
        return (y_top - y) * ppm

    def make_base_side():
        im = Image.new("RGBA", (W, H), base_rgb + (255,))
        dr = ImageDraw.Draw(im)

        # Lower belly paint
        if "belly" in cfg:
            b = cfg["belly"]
            yb = y_to_px(b["y_max"])
            dr.rectangle((0, yb, W, H), fill=hex_rgb(b["color"]) + (255,))
            if "stripe_h" in b:
                ys = y_to_px(b["y_max"] + b["stripe_h"])
                dr.rectangle((0, ys, W, yb), fill=hex_rgb(b["stripe_color"]) + (255,))

        # Horizontal cheatline (strictly below windows!)
        if "cheatline" in cfg:
            ch = cfg["cheatline"]
            assert ch["y1"] < af_spec["win_y"][0] - 0.05, f"{cfg['key']}: cheatline touches windows!"
            dr.rectangle((z_to_px(1.8), y_to_px(ch["y1"]), z_to_px(L - 2.5), y_to_px(ch["y0"])),
                         fill=hex_rgb(ch["color"]) + (255,))
            if "gold" in ch:
                dr.rectangle((z_to_px(2.0), y_to_px(ch["gold_y1"]), z_to_px(L - 2.8), y_to_px(ch["gold_y0"])),
                             fill=hex_rgb(ch["gold"]) + (255,))

        # Aft tailcone diagonal sweep
        if "aft_wrap" in cfg:
            aw = cfg["aft_wrap"]
            z0 = aw["z_start"]
            slope = aw.get("slope", 0.45)
            # Sweeps upward toward tail
            poly = [
                (z_to_px(z0), y_to_px(y_bot)),
                (z_to_px(z0 + (y_top - y_bot) * slope), y_to_px(y_top)),
                (W, y_to_px(y_top)),
                (W, H),
            ]
            dr.polygon(poly, fill=hex_rgb(aw["color"]) + (255,))
            if "accent" in aw:
                dz = 1.6
                poly_a = [
                    (z_to_px(z0 - dz), y_to_px(y_bot)),
                    (z_to_px(z0 - dz + (y_top - y_bot) * slope), y_to_px(y_top)),
                    (z_to_px(z0 + (y_top - y_bot) * slope), y_to_px(y_top)),
                    (z_to_px(z0), y_to_px(y_bot)),
                ]
                dr.polygon(poly_a, fill=hex_rgb(aw["accent"]) + (255,))
            if "accent2" in aw:
                dz = 0.7
                poly_a2 = [
                    (z_to_px(z0 + dz), y_to_px(y_bot)),
                    (z_to_px(z0 + dz + (y_top - y_bot) * slope), y_to_px(y_top)),
                    (W, y_to_px(y_top)),
                    (W, H),
                ]
                dr.polygon(poly_a2, fill=hex_rgb(aw["accent2"]) + (255,))

        # Painted passenger windows (A333 passenger only, since A333 has no 3D cabin window glass)
        if "painted_windows" in cfg:
            pw = cfg["painted_windows"]
            yc = pw["y_center"]
            wh = pw["h"]
            ww = wh * 0.64
            pitch = 0.62
            for sz0, sz1 in pw["sections"]:
                z = sz0
                while z <= sz1:
                    rx0, ry0 = z_to_px(z - ww * 0.5), y_to_px(yc + wh * 0.5)
                    rx1, ry1 = z_to_px(z + ww * 0.5), y_to_px(yc - wh * 0.5)
                    dr.rounded_rectangle((rx0, ry0, rx1, ry1), radius=max(2, (rx1 - rx0) * 0.42), fill=(26, 33, 42, 255))
                    z += pitch

        # HARD COCKPIT EXCLUSION PROTECTION: keep cockpit box clean base colour!
        cz0, cz1, cy0, cy1 = af_spec["cockpit_box"]
        dr.rectangle((z_to_px(cz0), y_to_px(cy1), z_to_px(cz1), y_to_px(cy0)), fill=base_rgb + (255,))
        return im

    # Render starboard (Z increases left->right) and port (Z decreases left->right)
    stbd = make_base_side()
    port_base = make_base_side().transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    # Hard check title placement constraints BEFORE drawing!
    t = cfg["title"]
    ty0, ty1 = t["y_range"]
    tz0, tz1 = t["z_range"]
    is_freighter = cfg.get("freighter", False)
    win_top = af_spec["win_y"][1]
    fus_crown = af_spec["fus_y"][1]

    if not is_freighter:
        assert ty0 >= win_top + 0.08, f"{cfg['key']}: title_y0={ty0:.3f} must be >= win_top+0.08 ({win_top+0.08:.3f})"
    assert ty1 <= fus_crown - 0.12, f"{cfg['key']}: title_y1={ty1:.3f} must be <= crown-0.12 ({fus_crown-0.12:.3f})"
    assert tz0 >= af_spec["door1_aft_z"], f"{cfg['key']}: title_z0={tz0:.2f} overlaps Door 1 ({af_spec['door1_aft_z']:.2f})"

    spans = [(txt, fn, hex_rgb(col)) for (txt, fn, col) in t["spans"]]

    # Draw title on STARBOARD (left = tz0, right = tz1)
    stbd_box = (int(round(z_to_px(tz0))), int(round(y_to_px(ty1))),
                int(round(z_to_px(tz1))), int(round(y_to_px(ty0))))
    (sx0, sy0, sx1, sy1), _ = draw_fitted_text(stbd, spans, stbd_box, align="center", pad_frac=0.02)

    # Draw title on PORT (flipped canvas: left = W - z_to_px(tz1), right = W - z_to_px(tz0))
    port_box = (int(round(W - z_to_px(tz1))), int(round(y_to_px(ty1))),
                int(round(W - z_to_px(tz0))), int(round(y_to_px(ty0))))
    draw_fitted_text(port_base, spans, port_box, align="center", pad_frac=0.02)
    # Unflip port canvas back into Z-indexed coordinates (0..L) for unified sampling!
    port = port_base.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    # Convert actual rendered pixel bbox back to exact world metres for verification report
    actual_y_max = y_top - sy0 / ppm
    actual_y_min = y_top - sy1 / ppm
    actual_z_min = sx0 / ppm
    actual_z_max = sx1 / ppm

    if not is_freighter:
        assert actual_y_min > win_top + 0.06, (
            f"{cfg['key']}: rendered title bottom {actual_y_min:.3f}m too close to window top {win_top:.3f}m!"
        )
    assert actual_y_max < fus_crown - 0.10, (
        f"{cfg['key']}: rendered title top {actual_y_max:.3f}m too close to crown {fus_crown:.3f}m!"
    )

    # Verify cockpit box has zero dark pixels (except base color itself)
    cz0, cz1, cy0, cy1 = af_spec["cockpit_box"]
    stbd_rgb = np.array(stbd.convert("RGB"))
    cockpit_crop = stbd_rgb[max(0, int(y_to_px(cy1))):min(H, int(y_to_px(cy0))),
                            max(0, int(z_to_px(cz0))):min(W, int(z_to_px(cz1)))]
    cockpit_dark = int(np.count_nonzero(cockpit_crop.mean(axis=2) < 90))
    assert cockpit_dark == 0, f"{cfg['key']}: {cockpit_dark} dark pixels inside cockpit exclusion box!"

    metrics = {
        "window_y_max_m": None if is_freighter else round(win_top, 4),
        "fuselage_crown_y_m": round(fus_crown, 4),
        "door1_aft_z_m": round(af_spec["door1_aft_z"], 3),
        "title_y_min_m": round(actual_y_min, 4),
        "title_y_max_m": round(actual_y_max, 4),
        "title_z_min_m": round(actual_z_min, 3),
        "title_z_max_m": round(actual_z_max, 3),
        "clearance_above_windows_m": None if is_freighter else round(actual_y_min - win_top, 4),
        "clearance_below_crown_m": round(fus_crown - actual_y_max, 4),
        "cockpit_dark_pixels": cockpit_dark,
    }
    return {
        "stbd": stbd_rgb,
        "port": np.array(port.convert("RGB")),
        "y_bot": y_bot,
        "y_top": y_top,
        "ppm": ppm,
        "metrics": metrics,
    }


def render_fin_canvases(cfg: dict, fin_prof: dict):
    """Render high-res PORT and STARBOARD tail fin canvases and assert 0 emblem pixels outside fin island."""
    W, H = fin_prof["W"], fin_prof["H"]
    ppm = fin_prof["ppm"]
    tc = cfg["tail"]
    bg_rgb = hex_rgb(tc["bg"])

    def make_fin_bg():
        im = Image.new("RGBA", (W, H), bg_rgb + (255,))
        dr = ImageDraw.Draw(im)

        # Optional two-tone upper fin (e.g. Air Tahiti Nui)
        if "upper_bg" in tc:
            fin_ys = np.nonzero(fin_prof["mask"])[0]
            fy_top, fy_bot = int(fin_ys.min()), int(fin_ys.max())
            split_y = int(fy_top + 0.42 * (fy_bot - fy_top))
            dr.polygon([(0, 0), (W, 0), (W, split_y - int(0.18 * H)), (0, split_y + int(0.22 * H))],
                       fill=hex_rgb(tc["upper_bg"]) + (255,))

        # Diagonal sky-blue accent stripe across fin (World Atlantic)
        if "diag_stripe" in tc:
            col = hex_rgb(tc["diag_stripe"]) + (255,)
            dr.polygon([(0, int(H * 0.72)), (W, int(H * 0.28)), (W, int(H * 0.48)), (0, int(H * 0.90))], fill=col)

        # Leading-edge accent stripe(s)
        if "le_accent" in tc or "le_ribbons" in tc:
            # Trace leading edge (leftmost mask pixel per row)
            le_pts = []
            for r in range(H):
                cols = np.nonzero(fin_prof["mask"][r])[0]
                if len(cols):
                    le_pts.append((int(cols[0]), r))
            if le_pts:
                if "le_accent" in tc:
                    w_px = max(8, int(0.55 * ppm))
                    poly = [(x - 20, y) for x, y in le_pts] + [(x + w_px, y) for x, y in reversed(le_pts)]
                    dr.polygon(poly, fill=hex_rgb(tc["le_accent"]) + (255,))
                if "le_ribbons" in tc:
                    c1, c2 = hex_rgb(tc["le_ribbons"][0]) + (255,), hex_rgb(tc["le_ribbons"][1]) + (255,)
                    w1 = max(10, int(0.42 * ppm))
                    w2 = max(18, int(0.76 * ppm))
                    poly2 = [(x - 20, y) for x, y in le_pts] + [(x + w2, y) for x, y in reversed(le_pts)]
                    poly1 = [(x - 20, y) for x, y in le_pts] + [(x + w1, y) for x, y in reversed(le_pts)]
                    dr.polygon(poly2, fill=c2)
                    dr.polygon(poly1, fill=c1)

        # Emirates UAE flag tail
        if tc.get("uae_flag"):
            fin_ys = np.nonzero(fin_prof["mask"])[0]
            fy_top, fy_bot = int(fin_ys.min()), int(fin_ys.max())
            fh = fy_bot - fy_top
            dr.rectangle((0, 0, W, fy_top + int(0.32 * fh)), fill=hex_rgb("#00732f") + (255,))
            dr.rectangle((0, fy_top + int(0.32 * fh), W, fy_top + int(0.64 * fh)), fill=hex_rgb("#f6f7f9") + (255,))
            dr.rectangle((0, fy_top + int(0.64 * fh), W, H), fill=hex_rgb("#14181e") + (255,))
            # Red vertical-swept leading-edge stripe
            le_pts = []
            for r in range(H):
                cols = np.nonzero(fin_prof["mask"][r])[0]
                if len(cols):
                    le_pts.append((int(cols[0]), r))
            if le_pts:
                w_red = max(14, int(1.05 * ppm))
                poly = [(x - 20, y) for x, y in le_pts] + [(x + w_red, y) for x, y in reversed(le_pts)]
                dr.polygon(poly, fill=hex_rgb("#c8102e") + (255,))

        # American Eagle (CRJ9) iconic red/white/blue angled tail stripes
        if tc.get("aa_flag"):
            fin_ys = np.nonzero(fin_prof["mask"])[0]
            fy_top, fy_bot = int(fin_ys.min()), int(fin_ys.max())
            fh = fy_bot - fy_top
            stripes = [
                (0.00, 0.20, "#004a99"),
                (0.20, 0.34, "#f5f7fa"),
                (0.34, 0.52, "#c8102e"),
                (0.52, 0.66, "#f5f7fa"),
                (0.66, 0.84, "#c8102e"),
                (0.84, 1.05, "#004a99"),
            ]
            for f0, f1, col in stripes:
                y0 = fy_top + int(f0 * fh)
                y1 = fy_top + int(f1 * fh)
                dr.polygon([(0, y0 - 8), (W, y0 + 18), (W, y1 + 18), (0, y1 - 8)], fill=hex_rgb(col) + (255,))
        return im

    stbd = make_fin_bg()
    port_flipped = make_fin_bg().transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    outside_pixels = 0
    emb_kind = tc["emblem"][0] if "emblem" in tc else None
    if cfg["airframe"] == "crj9":
        margin_m = 0.20
    elif emb_kind == "text":
        margin_m = 0.36
    else:
        margin_m = 0.28
    emblem_box_zy = None

    if "emblem" in tc:
        emb = tc["emblem"]
        kind = emb[0]
        aspect_hint = emb[4] if kind == "text" else 1.0
        # For ribbons on leading edge (e.g. a333-maa-lv), push safe mask further from LE
        if "le_ribbons" in tc:
            margin_m = 0.48
        safe_mask, (bx0, by0, bx1, by1), emblem_box_zy = find_safe_fin_box(
            fin_prof, margin_m=margin_m, aspect_hint=aspect_hint
        )

        def paint_emblem_on(target_img: Image.Image, box_px, flipped: bool):
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ld = ImageDraw.Draw(layer)
            x0, y0, x1, y1 = box_px
            cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
            rad = 0.46 * min(x1 - x0, y1 - y0)

            if kind == "text":
                _, txt, fname, col_hex, _ = emb
                draw_fitted_text(layer, [(txt, fname, hex_rgb(col_hex))], box_px, align="center", pad_frac=0.05)
            elif kind == "maple":
                draw_maple_leaf(ld, cx, cy, rad, hex_rgb(emb[1]) + (255,))
            elif kind == "globe":
                draw_globe_emblem(ld, cx, cy, rad, hex_rgb(emb[1]) + (255,))
            elif kind == "globalx":
                c_w, c_c = hex_rgb(emb[1]) + (255,), hex_rgb(emb[2]) + (255,)
                w_bar = rad * 0.34
                # Stylized bold X strictly inside box
                ld.polygon([
                    (cx - rad * 0.85, cy - rad * 0.85), (cx - rad * 0.85 + w_bar, cy - rad * 0.85),
                    (cx + rad * 0.85, cy + rad * 0.85), (cx + rad * 0.85 - w_bar, cy + rad * 0.85),
                ], fill=c_c)
                ld.polygon([
                    (cx + rad * 0.85 - w_bar * 1.1, cy - rad * 0.85), (cx + rad * 0.85, cy - rad * 0.85),
                    (cx - rad * 0.85 + w_bar * 1.1, cy + rad * 0.85), (cx - rad * 0.85, cy + rad * 0.85),
                ], fill=c_w)
            elif kind == "jal_crane":
                draw_jal_crane(ld, cx, cy, rad, hex_rgb(emb[1]) + (255,), hex_rgb(emb[2]) + (255,))
            elif kind == "amx_eagle":
                draw_amx_eagle(ld, cx, cy, rad, hex_rgb(emb[1]) + (255,), hex_rgb(emb[2]) + (255,))
            elif kind == "tiare":
                draw_tiare_flower(ld, cx, cy, rad, hex_rgb(emb[1]) + (255,), hex_rgb(emb[2]) + (255,))

            alpha_mask = np.array(layer)[:, :, 3] > 20
            check_safe = np.fliplr(safe_mask) if flipped else safe_mask
            out_cnt = int(np.count_nonzero(alpha_mask & ~check_safe))
            target_img.alpha_composite(layer)
            return out_cnt

        out_s = paint_emblem_on(stbd, (bx0, by0, bx1, by1), flipped=False)
        out_p = paint_emblem_on(port_flipped, (W - bx1, by0, W - bx0, by1), flipped=True)
        outside_pixels = out_s + out_p
        assert outside_pixels == 0, f"{cfg['key']}: {outside_pixels} tail emblem pixels fell outside eroded fin island!"

    port = port_flipped.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return {
        "stbd": np.array(stbd.convert("RGB")),
        "port": np.array(port.convert("RGB")),
        "z0": fin_prof["z0"],
        "y1": fin_prof["y1"],
        "ppm": ppm,
        "metrics": {
            "fin_margin_m": margin_m,
            "tail_emblem_outside_safe_pixels": outside_pixels,
            "emblem_box_zy": [round(v, 3) for v in emblem_box_zy] if emblem_box_zy else None,
        },
    }


def paint_gbuffer_texture(cfg: dict, af_spec: dict, gbuf: dict, fus_data: dict, fin_data: dict | None):
    """Compose a 2048x2048 RGB texture from the UV G-buffer + verified side/fin canvases."""
    res = gbuf["res"]
    part = gbuf["part"]
    pos = gbuf["pos"]

    base_rgb = np.array(hex_rgb(cfg["base"]), dtype=np.uint8)
    wing_rgb = np.array(hex_rgb(cfg["wing_grey"]), dtype=np.uint8)
    rgb = np.broadcast_to(base_rgb, (res, res, 3)).copy()

    # Protect cabin window cutout holes inside upper fuselage from overlapping lower/interior triangles (e.g. A320)
    upper_mask = (part == PART_FUSELAGE_PORT_UPPER) | (part == PART_FUSELAGE_STBD_UPPER)
    if np.any(upper_mask):
        window_holes = ndimage.binary_fill_holes(upper_mask) & ~upper_mask
        lower_in_holes = window_holes & ((part == PART_FUSELAGE_PORT) | (part == PART_FUSELAGE_STBD))
        if np.any(lower_in_holes):
            part = part.copy()
            part[lower_in_holes] = PART_NONE

    valid = part != PART_NONE

    # 1. Fuselage port & starboard
    # Note: in glTF model frame (+Z = aft, +Y = up), X > 0 faces port (+Z after -PI/2 Y rot)
    # where nose is on the right and text reads left-to-right from aft->fwd ("port" canvas),
    # while X < 0 faces starboard where nose is on the left ("stbd" canvas).
    for p_id, side_key in (
        (PART_FUSELAGE_PORT, "stbd"),
        (PART_FUSELAGE_PORT_UPPER, "stbd"),
        (PART_FUSELAGE_STBD, "port"),
        (PART_FUSELAGE_STBD_UPPER, "port"),
    ):
        m = part == p_id
        if np.any(m):
            fx = pos[m, 2] * fus_data["ppm"]
            fy = (fus_data["y_top"] - pos[m, 1]) * fus_data["ppm"]
            rgb[m] = sample_bilinear(fus_data[side_key], fx, fy)

    # 2. Tail fin port & starboard (strictly isolated per side!)
    if fin_data is not None:
        for p_id, side_key in ((PART_FIN_PORT, "stbd"), (PART_FIN_STBD, "port")):
            m = part == p_id
            if np.any(m):
                fx = (pos[m, 2] - fin_data["z0"]) * fin_data["ppm"]
                fy = (fin_data["y1"] - pos[m, 1]) * fin_data["ppm"]
                rgb[m] = sample_bilinear(fin_data[side_key], fx, fy)
        m_edge = part == PART_FIN_EDGE
        if np.any(m_edge):
            rgb[m_edge] = np.array(hex_rgb(cfg["tail"]["bg"]), dtype=np.uint8)

    # 3. Protected neutral wings & horizontal stabilizers
    m_wing = (part == PART_WING) | (part == PART_HORIZ_STAB)
    if np.any(m_wing):
        rgb[m_wing] = wing_rgb

    # 4. White window-surround trim (B77W img4)
    m_trim = part == PART_WHITE_TRIM
    if np.any(m_trim):
        rgb[m_trim] = base_rgb

    # 5. Nacelles (clean metallic lip + livery cowl + optional accent band)
    m_nac = part == PART_NACELLE
    if np.any(m_nac):
        nc = cfg["nacelle"]
        zs = pos[m_nac, 2]
        z_min, z_max = float(np.percentile(zs, 1)), float(np.percentile(zs, 99))
        z_span = max(0.5, z_max - z_min)
        frac = (zs - z_min) / z_span  # 0 = intake lip, 1 = aft cowl
        cols = np.broadcast_to(np.array(hex_rgb(nc["base"]), dtype=np.uint8), (zs.shape[0], 3)).copy()
        if "band" in nc:
            bmask = (frac >= 0.30) & (frac <= 0.48)
            cols[bmask] = hex_rgb(nc["band"])
        if "band2" in nc:
            b2 = (frac >= 0.48) & (frac <= 0.56)
            cols[b2] = hex_rgb(nc["band2"])
        lip_mask = frac < 0.14
        cols[lip_mask] = hex_rgb(nc["lip"])
        rgb[m_nac] = cols

    # 6. Winglets
    m_wl = part == PART_WINGLET
    if np.any(m_wl):
        wc = cfg["winglet"]
        ys = pos[m_wl, 1]
        y_min, y_max = float(ys.min()), float(ys.max())
        y_span = max(0.2, y_max - y_min)
        frac = (ys - y_min) / y_span
        cols = np.broadcast_to(np.array(hex_rgb(wc["base"]), dtype=np.uint8), (ys.shape[0], 3)).copy()
        cols[frac > 0.65] = hex_rgb(wc["tip"])
        rgb[m_wl] = cols

    # Verify wing protection invariant on the baked UV buffer!
    wing_non_neutral = 0
    if np.any(part == PART_WING):
        wdiff = np.abs(rgb[part == PART_WING].astype(np.int16) - wing_rgb.astype(np.int16)).max(axis=1)
        wing_non_neutral = int(np.count_nonzero(wdiff > 0))
        assert wing_non_neutral == 0, f"{cfg['key']}: {wing_non_neutral} non-neutral wing pixels!"

    rgb = dilate_rgb(rgb, valid, max_dist=4.0)
    return Image.fromarray(rgb), wing_non_neutral


def write_r2_gltf(src_gltf_path: Path, dst_gltf_path: Path, old_key: str, new_key: str,
                  is_lod: bool, fix_transparent_nav: bool = False):
    """Clone glTF descriptor to a new -r2 file, repointing only local ./ KTX2 URIs."""
    g = json.loads(src_gltf_path.read_text(encoding="utf8"))
    for im in g.get("images", []):
        uri = im.get("uri")
        if isinstance(uri, str) and uri.startswith("./"):
            im["uri"] = uri.replace(f"./{old_key}", f"./{new_key}", 1)
    if fix_transparent_nav:
        for m in g.get("materials", []):
            if m.get("name") == "transparent_surface":
                pbr = m.setdefault("pbrMetallicRoughness", {})
                pbr.pop("baseColorTexture", None)
                pbr["baseColorFactor"] = [1.0, 1.0, 1.0, 0.0]
                m["alphaMode"] = "BLEND"
    dst_gltf_path.write_text(json.dumps(g, separators=(",", ":")), encoding="utf8")


def main():
    ensure_uv_cache()

    # Cache loaded geometry and rasterized G-buffers per airframe
    geom_cache = {}
    gbuf_cache = {}
    fin_prof_cache = {}

    def get_airframe_assets(af: str):
        if af not in geom_cache:
            geom_cache[af] = json.loads((CACHE_DIR / f"{af}.json").read_text(encoding="utf8"))
            spec = AIRFRAME_SPECS[af]
            main_img = spec["main_img"]
            gbuf_cache[(af, main_img)] = rasterize_uv_gbuffer(af, geom_cache[af], main_img, res=2048)
            fin_img = spec.get("fin_img", main_img)
            if fin_img != main_img:
                gbuf_cache[(af, fin_img)] = rasterize_uv_gbuffer(af, geom_cache[af], fin_img, res=2048)
            fin_tris = gbuf_cache[(af, fin_img)]["fin_port_tris"] + gbuf_cache[(af, fin_img)]["fin_stbd_tris"]
            fin_prof_cache[af] = build_fin_profile_mask(fin_tris, ppm=80.0)
            for sec_img, (kind, size) in spec["secondary_imgs"].items():
                sec_res = 1024 if size >= 512 else 512
                gbuf_cache[(af, sec_img)] = rasterize_uv_gbuffer(af, geom_cache[af], sec_img, res=sec_res)
        return geom_cache[af]

    index_path = FLEET / "index.json"
    index = json.loads(index_path.read_text(encoding="utf8"))
    report = {}

    for cfg in LIVERIES:
        old_key = cfg["key"]
        new_key = f"{old_key}-r2"
        af = cfg["airframe"]
        af_spec = AIRFRAME_SPECS[af]
        geom = get_airframe_assets(af)
        L = float(geom["dims"]["L"])

        print(f"Generating {new_key} ({af.upper()}, {cfg['airline']})...")
        fus_data = render_fuselage_canvases(cfg, af_spec, L)
        fin_data = render_fin_canvases(cfg, fin_prof_cache[af])

        main_img = af_spec["main_img"]
        fin_img = af_spec.get("fin_img", main_img)

        # Read original glTF to see exact local image naming pattern
        src_hero = LIV_DIR / f"{old_key}.gltf"
        src_lod = LIV_DIR / f"{old_key}.lod.gltf"
        hero_g = json.loads(src_hero.read_text(encoding="utf8"))

        wing_non_neutral_total = 0
        generated_files = []

        for img_idx, im in enumerate(hero_g.get("images", [])):
            uri = im.get("uri")
            if not (isinstance(uri, str) and uri.startswith("./")):
                continue
            new_uri = uri.replace(f"./{old_key}", f"./{new_key}", 1)
            new_fname = new_uri[2:]
            is_1024 = new_fname.endswith(".1024.ktx2")
            is_256 = new_fname.endswith(".256.ktx2")

            if img_idx == main_img or img_idx == fin_img:
                tex2048, wnn = paint_gbuffer_texture(
                    cfg, af_spec, gbuf_cache[(af, img_idx)], fus_data,
                    fin_data if img_idx == fin_img else None
                )
                wing_non_neutral_total += wnn
                img1024 = tex2048.resize((1024, 1024), Image.Resampling.LANCZOS)
                img512 = tex2048.resize((512, 512), Image.Resampling.LANCZOS)
                out1024 = LIV_DIR / new_fname
                out512 = LIV_DIR / new_fname.replace(".1024.ktx2", ".512.ktx2")
                encode_ktx2_rgba_zstd(img1024, out1024)
                encode_ktx2_rgba_zstd(img512, out512)
                generated_files.extend([out1024.name, out512.name])
            elif img_idx in af_spec["secondary_imgs"]:
                kind, target_sz = af_spec["secondary_imgs"][img_idx]
                tex_sec, wnn = paint_gbuffer_texture(cfg, af_spec, gbuf_cache[(af, img_idx)], fus_data, None)
                wing_non_neutral_total += wnn
                if is_1024:
                    out1024 = LIV_DIR / new_fname
                    out512 = LIV_DIR / new_fname.replace(".1024.ktx2", ".512.ktx2")
                    encode_ktx2_rgba_zstd(tex_sec.resize((1024, 1024), Image.Resampling.LANCZOS), out1024)
                    encode_ktx2_rgba_zstd(tex_sec.resize((512, 512), Image.Resampling.LANCZOS), out512)
                    generated_files.extend([out1024.name, out512.name])
                elif is_256:
                    out256 = LIV_DIR / new_fname
                    encode_ktx2_rgba_zstd(tex_sec.resize((256, 256), Image.Resampling.LANCZOS), out256)
                    generated_files.append(out256.name)
                else:
                    raise RuntimeError(f"Unexpected secondary image filename {new_fname}")
            else:
                raise RuntimeError(f"Unhandled local image {img_idx}: {uri} in {old_key}")

        # Write NEW -r2 glTF and -r2.lod.gltf descriptors (never modify originals!)
        dst_hero = LIV_DIR / f"{new_key}.gltf"
        dst_lod = LIV_DIR / f"{new_key}.lod.gltf"
        fix_nav = bool(cfg.get("fix_transparent_nav", False))
        write_r2_gltf(src_hero, dst_hero, old_key, new_key, is_lod=False, fix_transparent_nav=fix_nav)
        write_r2_gltf(src_lod, dst_lod, old_key, new_key, is_lod=True, fix_transparent_nav=fix_nav)
        generated_files.extend([dst_hero.name, dst_lod.name])

        # Repoint index.json entry to the new -r2 files
        rec = index["assets"][old_key]
        rec["file"] = f"liveries/{new_key}.gltf"
        rec["lodFile"] = f"liveries/{new_key}.lod.gltf"

        report[old_key] = {
            "new_files_prefix": new_key,
            "airframe": af,
            "airline": cfg["airline"],
            "fuselage": fus_data["metrics"],
            "tail": fin_data["metrics"],
            "wing_non_neutral_pixels": wing_non_neutral_total,
            "generated_files": sorted(generated_files),
        }
        print(
            f"  OK: title_y=[{fus_data['metrics']['title_y_min_m']:.2f}, {fus_data['metrics']['title_y_max_m']:.2f}] "
            f"(gap_above_win={fus_data['metrics']['clearance_above_windows_m']}), "
            f"tail_outside_px={fin_data['metrics']['tail_emblem_outside_safe_pixels']}, "
            f"cockpit_dark={fus_data['metrics']['cockpit_dark_pixels']}, wing_leak={wing_non_neutral_total}"
        )

    with index_path.open("w", encoding="utf8", newline="\n") as fh:
        json.dump(index, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    print(f"\nAll {len(LIVERIES)} liveries generated cleanly! Report: {REPORT_PATH}")


if __name__ == "__main__":
    main()
