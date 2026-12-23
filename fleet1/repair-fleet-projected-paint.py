"""Bake separate side titles and airframe paint into the library's native UVs.

Requires Pillow, NumPy, Node and zstd. Writes discrete hero and phone assets
from downloaded donors. The Alaska colour layout, titles and tail chevron
are original and dedicated to the public domain under CC0-1.0.
"""
import json
import math
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


WEB = Path(__file__).resolve().parents[1]
FLEET = WEB / "models/fleet"
WHITE = "#f3f4f6"
ALASKA = "#163d60"
TEAL = "#58b9af"
ASA = {
    "a21n": "AAL_surface", "a321": "ACA-new_surface", "a332": "HAL_surface",
    "a333": "323_blank_surface", "a339": "323_blank_surface",
    "b789": "787-9_surface.001", "b78x": "KLM_surface",
}
# Material image, donor hero and LOD, title, colour, nose-relative centre,
# fuselage axis height and radius; title erasures use native atlas coordinates.
REPAIRS = {
    "a223-jbu-rb": (0, "a/d6987d423f83cedd.gltf", None, "jetBlue", "#152d55", .23, 3.60, 1.65,
                   [(.14, .018, .35, .085), (.67, .142, .86, .224)]),
    "a332-hawaiian": (2, "a/7ddc36245c39a48e.gltf", "lod/a/a332-hawaiian.gltf",
                      "HAWAIIAN", "#452473", .23, 4.93, 2.76,
                      [(.650, .313, .861, .368), (.144, .775, .357, .830)]),
    "a359-starlux": (1, "a/157c81d992f2e9b5.gltf", "lod/a/a359-starlux.gltf",
                      "STARLUX", "#292724", .22, 5.2, 2.94,
                      [(.344, .024, .791, .08), (.474, .317, .921, .373)]),
    "b737-united": (2, "a/3425763717d462c4.gltf", "lod/a/b737-united.gltf",
                     "UNITED", "#132f78", .32, 3.88, 1.89,
                     [(.442, .016, .759, .064), (.245, .125, .555, .171)]),
    "b78x-baw-lv": (0, "liveries/b78x-baw-lv.gltf", "liveries/b78x-baw-lv.lod.gltf",
                    "BRITISH AIRWAYS", "#132a4a", .252, 5.3, 2.82, ()),
    "e75l-delta": (1, "a/377e1666b5d9c967.gltf", "lod/a/e75l-delta.gltf",
                   "DELTA", "#192c4a", .24, 3.5, 1.51,
                   [(.573, .365, .713, .419), (.289, .759, .428, .812),
                    (.653, .443, .774, .476), (.360, .832, .482, .872)]),
}
ASA_BODY = {
    "a21n": (3.65, 1.95), "a321": (3.65, 1.95), "a332": (4.93, 2.76),
    "a333": (4.93, 2.76), "a339": (4.93, 2.76),
    "b789": (5.30, 2.82), "b78x": (5.30, 2.82),
}
# RGBA8 sRGB DFD and orientation used by livery3c.
DFD = bytes.fromhex(
    "5c00000000000000020058000101020000000000040000000000000000000700"
    "0000000000000000ff000000080007010000000000000000ff00000010000702"
    "0000000000000000ff0000001800071f0000000000000000ff000000"
)
ORIENTATION = b"\x12\x00\x00\x00KTXorientation\x00rd\x00\x00\x00"


def read_atlas(path):
    data = path.read_bytes()
    fmt, _, width, height, _, _, _, _, compression = struct.unpack_from("<9I", data, 12)
    if fmt == 0:
        rgba = subprocess.check_output(["node", WEB / "dev/decode-fleet-texture.mjs", path])
    elif fmt in (37, 43) and compression in (0, 2):
        offset, size, _ = struct.unpack_from("<3Q", data, 80)
        rgba = data[offset:offset + size]
        if compression == 2:
            rgba = subprocess.run(["zstd", "-qdc"], input=rgba, capture_output=True, check=True).stdout
    else:
        raise ValueError(f"Unsupported paint texture: {path.name}")
    return Image.frombytes("RGBA", (width, height), rgba)


def write_atlas(path, image):
    width, height = image.size
    levels = int(math.log2(max(image.size))) + 1
    dfd = 80 + 24 * levels
    kvd = dfd + len(DFD)
    header = (b"\xabKTX 20\xbb\r\n\x1a\n" + struct.pack("<9I", 43, 1, width, height, 0, 0, 1, levels, 2)
              + struct.pack("<4I2Q", dfd, len(DFD), kvd, len(ORIENTATION), 0, 0)
              + bytes(24 * levels) + DFD + ORIENTATION)
    output = bytearray(header)
    for level in reversed(range(levels)):
        mip = image.resize((max(1, width >> level), max(1, height >> level)), Image.Resampling.LANCZOS)
        pixels = mip.tobytes()
        encoded = subprocess.run(["zstd", "-qc", "-6"], input=pixels, capture_output=True, check=True).stdout
        struct.pack_into("<3Q", output, 80 + level * 24, len(output), len(encoded), len(pixels))
        output.extend(encoded)
    path.write_bytes(output)


def atlas_positions(geometry, matches, width, height, neutral):
    """Rasterize each target triangle into its UV island with barycentric positions."""
    positions = np.full((height, width, 3), np.nan, dtype=np.float32)
    weight = np.zeros((height, width), dtype=np.float32)
    for primitive in geometry["primitives"]:
        if not matches(primitive):
            continue
        for *xyz, a, b, c in primitive["tris"]:
            if a is None:
                continue
            xyz = np.asarray(xyz)
            uv = np.array([a, b, c], dtype=np.float64)
            if neutral:
                uv = uv / 16383
            uv *= (width, height)
            p, q, r = uv
            left, top = np.maximum(0, np.floor(uv.min(axis=0)).astype(int))
            right, bottom = np.minimum((width, height), np.ceil(uv.max(axis=0)).astype(int))
            if left >= right or top >= bottom:
                continue
            u, v = q - p, r - p
            det = u[0] * v[1] - u[1] * v[0]
            if abs(det) < 1e-5:
                continue
            xs = np.arange(left, right)[None, :] + .5 - p[0]
            ys = np.arange(top, bottom)[:, None] + .5 - p[1]
            s = (xs * v[1] - ys * v[0]) / det
            t = (ys * u[0] - xs * u[1]) / det
            # Prefer the largest UV triangle if a tiny trim face overlaps an island.
            current = weight[top:bottom, left:right]
            area = abs(det)
            mask = (s >= 0) & (t >= 0) & (s + t <= 1) & (current < area)
            positions[top:bottom, left:right][mask] = xyz[0] + s[mask, None] * (xyz[1] - xyz[0]) + t[mask, None] * (xyz[2] - xyz[0])
            current[mask] = area
    return positions


def rectangle(image, box):
    return tuple(round(v * image.size[i % 2]) for i, v in enumerate(box))


def erase_title(image, box, shaded=False):
    # Retain the surrounding base paint, panel marks and areas outside each title.
    left, top, right, bottom = rectangle(image, box)
    original = image.crop((left, top, right, bottom))
    pixels = np.array(original)
    lightness = pixels[:, :, :3].min(axis=2)
    if shaded:
        level = np.percentile(lightness, 81, axis=1)
        background = np.empty_like(pixels)
        background[:, :, :3] = level[:, None, None]
        background[:, :, 3] = 255
        dark = lightness < level[:, None] - 35
        replacement = Image.fromarray(background)
    else:
        dark = lightness < 175
        replacement = tuple(np.median(pixels[lightness >= 210], axis=0).astype(np.uint8))
    mask = Image.fromarray((dark * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(3))
    image.paste(replacement, (left, top, right, bottom), mask)


def paint_model(image, geometry, points, title, colour, centre, axis, radius, key, erasures):
    x, y, z = points.transpose(2, 0, 1)
    length, height = (geometry["dims"][k] for k in ("L", "H"))
    station = z / length
    body = (np.abs(x) <= radius * 1.15) & (y > axis - radius * 1.16) & (y < axis + radius * 1.16)
    side = body & (np.abs(x) > radius * .64)
    fin = (np.abs(x) < radius * .45) & (station > .74) & (y > axis + radius * 1.12)
    rgba = np.array(image)

    def fill(mask, colour):
        rgba[mask] = (*bytes.fromhex(colour[1:]), 255)

    if key.endswith("-asa-simple"):
        fill(fin, ALASKA)
        fill(fin & (np.abs(y / height - .73 - np.abs(station - .87) * 1.38) < .036), TEAL)
    elif key == "b78x-baw-lv":
        # Rebuild the base paint. The old atlas put navy
        # regions on fuselage, wing and cowl texels that share the same image.
        rgba[:] = (*bytes.fromhex(WHITE[1:]), 255)
        fill(fin, "#132a4a")
        fin_band = y / height - (station - .86) * 1.4
        fill(fin & (fin_band > .71) & (fin_band < .83), "#f2f3f5")
        fill(fin & (fin_band > .74) & (fin_band < .80), "#b5223d")
    else:
        for box in erasures:
            erase_title(image, box, shaded=key == "e75l-delta")
        rgba = np.array(image)

    glyphs = Image.new("L", (1536, 210))
    font = ImageFont.truetype("DejaVuSans-Bold.ttf", 120)
    draw = ImageDraw.Draw(glyphs)
    draw.text((768, 75), title, fill=255, anchor="mm", font=font)
    if key == "e75l-delta":
        draw.text((768, 154), "CONNECTION", fill=255, anchor="mm",
                  font=ImageFont.truetype("DejaVuSans.ttf", 47))
    glyphs = glyphs.crop(glyphs.getbbox())
    # Position below the window band and away from the top seam. Read left to
    # right along opposite longitudinal directions on the two sides.
    if key == "e75l-delta":
        title_y = axis - radius * .32
        title_h = radius * .51
    elif key == "b737-united":
        title_y = axis - radius * .33
        title_h = radius * .34
    elif key == "a359-starlux":
        title_y = axis + radius * .015
        title_h = radius * .34
    elif key == "b78x-baw-lv":
        title_y = axis - radius * .065
        title_h = radius * .34
    elif key in ("a332-hawaiian", "b789-asa-simple", "b78x-asa-simple"):
        title_y = axis - radius * .16
        title_h = radius * .34
    else:
        title_y = axis + radius * .11
        title_h = radius * .34
    limit = .18 if key == "b78x-baw-lv" else .27
    title_w = min(length * limit, title_h * glyphs.width / glyphs.height * 1.26)
    use = side & (np.abs(z - length * centre) < title_w / 2) & (np.abs(y - title_y) < title_h / 2)
    u = (((z[use] - length * centre) / title_w) * -np.sign(x[use]) + .5) * glyphs.width
    v = ((title_y - y[use]) / title_h + .5) * glyphs.height
    alpha = np.asarray(glyphs)[v.astype(int), u.astype(int)].astype(np.float32)[:, None] / 255
    if any(np.count_nonzero((alpha[:, 0] > .5) & (np.sign(x[use]) == sign)) < 8 for sign in (-1, 1)):
        raise ValueError(f"Title projection did not cover both sides: {key}")
    rgb = np.array(tuple(bytes.fromhex(colour[1:])), dtype=np.float32)
    rgba[use, :3] = np.rint(rgba[use, :3] * (1 - alpha) + rgb * alpha).astype(np.uint8)
    return Image.fromarray(rgba)


def bake(key, tag, output, donor, edge, recipe):
    image_id, title, colour, centre, axis, radius, erasures, material = recipe
    source = FLEET / donor
    target = FLEET / "liveries" / output
    model = json.loads(source.read_text(encoding="utf8"))
    with TemporaryDirectory() as tmp:
        subprocess.run(["node", WEB / "dev/livery3c-extract-uv.mjs", "--out", tmp, "paint=" + donor],
                       check=True, stdout=subprocess.DEVNULL)
        geometry = json.loads((Path(tmp) / "paint.json").read_text(encoding="utf8"))

    if material:
        image = Image.new("RGBA", (edge, edge), WHITE)
        image_id = len(model["images"])
        texture = len(model["textures"])
        sampler = len(model.setdefault("samplers", []))
        model["samplers"].append({"wrapS": 33071, "wrapT": 33071})
        model["images"].append({})
        model["textures"].append({"source": image_id, "sampler": sampler})
        for mat in model["materials"]:
            if mat.get("name") == material:
                mat["pbrMetallicRoughness"].update({
                    "baseColorFactor": [1, 1, 1, 1],
                    "baseColorTexture": {"index": texture, "extensions": {"KHR_texture_transform": {
                        "scale": [1 / 16383, 1 / 16383],
                    }}},
                })
        def matches(primitive):
            return primitive["matName"] == material
    else:
        image = read_atlas(source.parent / model["images"][image_id]["uri"])
        image.thumbnail((edge, edge), Image.Resampling.LANCZOS)

        def matches(primitive):
            return primitive["imgIdx"] == image_id

    points = atlas_positions(geometry, matches, *image.size, neutral=bool(material))
    painted = paint_model(image, geometry, points, title, colour, centre, axis, radius, key, erasures)
    # Rebase references when the source descriptor comes from a different folder.
    for section in ("buffers", "images"):
        for resource in model.get(section, []):
            uri = resource.get("uri")
            if uri and not uri.startswith("data:"):
                resource["uri"] = os.path.relpath(source.parent / uri, target.parent)
    texture_name = f"{tag}.{edge}.ktx2"
    # The library loader uses the KTX2 extension to dispatch non-Basis KTX2 too.
    model["images"][image_id]["uri"] = "./" + texture_name
    for texture in model["textures"]:
        if texture.get("source") == image_id:
            texture.setdefault("extensions", {})["KHR_texture_basisu"] = {"source": image_id}
            texture.pop("source")
    model.setdefault("extensionsUsed", [])
    for ext in ("KHR_texture_basisu", "KHR_texture_transform"):
        if ext not in model["extensionsUsed"]:
            model["extensionsUsed"].append(ext)
    write_atlas(target.parent / texture_name, painted)
    target.write_text(json.dumps(model, separators=(",", ":")), encoding="utf8")
    print(f"{output} {image.width}×{image.height}", flush=True)


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("keys", nargs="*")
    args = parser.parse_args()
    index = json.loads((FLEET / "index.json").read_text(encoding="utf8"))
    jobs = {}
    for aircraft, mat in ASA.items():
        key = aircraft + "-asa-simple"
        base = index["assets"]["white-" + aircraft]
        centre = .256 if aircraft in ("a21n", "a321") else .23
        jobs[key] = (base["file"], base["lodFile"],
                     (None, "Alaska", ALASKA, centre, *ASA_BODY[aircraft], (), mat))
    for key, (img, hero, lod, *paint) in REPAIRS.items():
        jobs[key] = (hero, lod or hero, (img, *paint, None))
    for key in args.keys or jobs:
        hero, lod, recipe = jobs[key]
        target = key if key.endswith("-asa-simple") else key + "-paint2"
        for source, extension, edge in ((hero, ".gltf", 1024), (lod, ".lod.gltf", 512)):
            bake(key, target, target + extension, source, edge, recipe)


if __name__ == "__main__":
    main()
