"""Repair the B763F fuselage bands and B789 wing-root paint at both resolutions.

Run with the original downloaded fleet pack, Pillow and zstd. The upper band
has its nose on the left and the lower band has its nose on the right.
The tail, engine and wing artwork is retained.
"""

import base64
import json
import math
from pathlib import Path
import struct
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

WEB = Path(__file__).resolve().parents[1]
FLEET = WEB / "models/fleet/liveries"
FONT = "DejaVuSans-Bold.ttf"
WHITE = "#f1f3f6"
RED = "#d51231"

# (title runs, aft body, aft stripe); coordinates are in the fuselage band.
SCHEMES = {
    "aca": ([("AIR CANADA ", "#181b22"), ("CARGO", RED)], "#181b22", None),
    "ajt": ([("AMERIJET", "#07529d")], "#07529d", None),
    "csb": ([("21 ", "#edb432"), ("AIR", "#14294d")], "#14294d", "#edb432"),
    "css": ([("SF ", RED), ("AIRLINES", "#16191d")], "#16191d", None),
    "dhk": ([("DHL", "#d40522")], None, None),
    **{op: ([("LATAM ", "#1f1179"), ("CARGO", RED)], None, "#211487")
       for op in ("lae", "lne", "lpe")},
}


def repaint_bands(image, operator):
    w, h = image.size
    title, aft, stripe = SCHEMES[operator]
    # Leave the separate tail islands below the fuselage bands.
    for nose_left, top, bottom, title_y in ((True, 0, .125, .041), (False, .134, .253, .176)):
        start, stop = round(top * h), round(bottom * h)
        band = Image.new("RGBA", (w, stop - start), "#ffcc00" if operator == "dhk" else WHITE)
        draw = ImageDraw.Draw(band)
        bh = band.height
        if operator == "dhk":
            draw.rectangle((0, bh*.74, w, bh*.79), fill="#d40522")
        if aft:
            draw.polygon([(w*.405, 0), (w, 0), (w, bh), (w*.478, bh)], fill=aft)
        if stripe:
            x = .665 if aft else .755
            width = .10 if aft else .068
            draw.polygon([(w*x, 0), (w*(x+width), 0),
                          (w*(x+width+.105), bh), (w*(x+.105), bh)], fill=stripe)
        if not nose_left:
            band = ImageOps.mirror(band)
            draw = ImageDraw.Draw(band)
        font = ImageFont.truetype(FONT, round(h * .026))
        title_width = sum(draw.textlength(run, font=font) for run, _ in title)
        x = w * (.260 if nose_left else .740) - title_width / 2
        for run, colour in title:
            draw.text((x, h * title_y - start), run, font=font, fill=colour, anchor="lm")
            x += draw.textlength(run, font=font)
        image.paste(band, (0, start))
    return image


def trim_red_wing_paint(image, geometry, uri):
    mask = Image.new("L", image.size)
    draw = ImageDraw.Draw(mask)
    w, h = image.size
    for primitive in geometry["primitives"]:
        if primitive["imgUri"] != uri:
            continue
        for *positions, a, b, c in primitive["tris"]:
            if a is None:
                continue
            x, y, z = (sum(axis) / 3 for axis in zip(*positions))
            # The cowl bands use a separate texture. Keep the wingtip trim.
            if 3.0 < abs(x) < 16 and y > 3.8 and 24 < z < 29:
                draw.polygon([(u*w, v*h) for u, v in (a, b, c)], fill=255)
    r, g, b, _ = image.split()
    red = ImageChops.multiply(r.point(lambda i: 255 if i > 105 else 0),
                             g.point(lambda i: 255 if i < 105 else 0))
    red = ImageChops.multiply(red, b.point(lambda i: 255 if i < 120 else 0))
    bleed = ImageChops.multiply(mask.filter(ImageFilter.MaxFilter(3)), red)
    if bleed.getbbox() is None:
        raise ValueError(f"No misplaced paint covered in {uri}")
    image.paste("#f1f3f6", (0, 0, w, h), bleed)
    return image


def rebuild_ktx2(data, repaint):
    vk_format, _, width, height, _, _, faces, levels, compression = struct.unpack_from("<9I", data, 12)
    if (vk_format, faces, compression) != (43, 1, 2) or (width, height) not in ((1024, 1024), (512, 512)):
        raise ValueError("Unexpected livery texture format")
    source = [struct.unpack_from("<3Q", data, 80 + 24*i) for i in range(levels)]
    offset, size, _ = source[0]
    rgba = subprocess.run(["zstd", "-qdc"], input=data[offset:offset+size], check=True, capture_output=True).stdout
    image = repaint(Image.frombytes("RGBA", (width, height), rgba))
    output = bytearray(data[:min(level[0] for level in source)])
    for mip in reversed(range(levels)):
        pixels = image.resize((max(1, width >> mip), max(1, height >> mip)), Image.Resampling.LANCZOS).tobytes()
        compressed = subprocess.run(["zstd", "-qc", "-6"], input=pixels, check=True, capture_output=True).stdout
        struct.pack_into("<3Q", output, 80 + mip*24, len(output), len(compressed), len(pixels))
        output.extend(compressed)
    return output


def write_output(path, data):
    if path.exists() and path.read_bytes() == data:
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    Path(tmp.name).replace(path)


def write_repaired_model(key, suffix, tag, repaint):
    original = json.loads((FLEET / (key + suffix)).read_text(encoding="utf8"))
    images = [image for image in original["images"]
              if image["uri"] in (f"./{key}.1024.ktx2", f"./{key}.512.ktx2")]
    if len(images) != 1:
        raise ValueError(f"{key + suffix}: expected one fuselage paint texture, got {len(images)}")
    uri = images[0]["uri"]
    corrected = uri.replace(key, key + tag, 1)
    write_output(FLEET / corrected, rebuild_ktx2((FLEET / uri).read_bytes(), repaint))
    images[0]["uri"] = corrected
    write_output(FLEET / (key + tag + suffix), json.dumps(original, separators=(",", ":")).encode("utf8"))
    print(f"Rebuilt {key + tag + suffix}", flush=True)


def repair_qatar_fans(suffix):
    key = "b77w-qtr-lv"
    model = json.loads((FLEET / (key + suffix)).read_text(encoding="utf8"))
    motions = model["extras"]["livesfo"]["motions"]
    # The fan and backing originally share a washed-out silver finish with
    # neighbouring surfaces. Use separate blade and backing finishes.
    finishes = {
        "blades": [0.23, 0.26, 0.30, 1],
        "backing": [0.029, 0.035, 0.043, 1],
        "spinner": [0.20, 0.24, 0.28, 1],
    }
    materials = {}
    for name, colour in finishes.items():
        materials[name] = len(model["materials"])
        model["materials"].append({
            "name": "engine_fan_" + name, "doubleSided": True, "alphaMode": "OPAQUE",
            "pbrMetallicRoughness": {
                "baseColorFactor": colour, "metallicFactor": 0.35, "roughnessFactor": 0.52,
            },
        })
    fan_count = 0
    hubs = []
    for node in model["nodes"]:
        if "mesh" not in node:
            continue
        fan = next((motions[i] for i in node.get("extras", {}).get("m", [])
                    if motions[i]["c"] == "fans"), None)
        if fan is None:
            continue
        source = model["meshes"][node["mesh"]]
        finish = "blades" if fan["p"][2] < 26.28 else "backing"
        if finish == "blades":
            hubs.append(fan["p"])
            paint = model["materials"][source["primitives"][0]["material"]]["pbrMetallicRoughness"]
            model["materials"][materials["blades"]]["pbrMetallicRoughness"]["baseColorTexture"] = paint["baseColorTexture"]
        node["mesh"] = len(model["meshes"])
        model["meshes"].append({
            **source, "primitives": [{**part, "material": materials[finish]} for part in source["primitives"]],
        })
        fan_count += 1
    if fan_count != 4:
        raise ValueError(f"{key + suffix}: expected two fan assemblies, got {fan_count}")
    add_fan_spinners(model, hubs, materials["spinner"])
    write_output(FLEET / (key + "-fan" + suffix), json.dumps(model, separators=(",", ":")).encode("utf8"))


def add_fan_spinners(model, hubs, material):
    """Small rounded cones at the authored fan pivots, with the same mesh reused."""
    steps = 16
    rings = [(0, -.34), (.12, -.30), (.30, -.015)]
    vertices = [
        (radius * math.cos(i * 2 * math.pi / steps), radius * math.sin(i * 2 * math.pi / steps), z)
        for radius, z in rings for i in range(steps)
    ]
    indices = []
    for row in range(len(rings) - 1):
        for i in range(steps):
            a = row * steps + i
            b = row * steps + (i + 1) % steps
            indices.extend([a, b, a + steps, b, b + steps, a + steps])
    positions = b"".join(struct.pack("<3f", *p) for p in vertices)
    indices_bytes = struct.pack(f"<{len(indices)}H", *indices)
    data = positions + indices_bytes
    buffer = len(model["buffers"])
    model["buffers"].append({
        "uri": "data:application/octet-stream;base64," + base64.b64encode(data).decode("ascii"),
        "byteLength": len(data),
    })
    view = len(model["bufferViews"])
    model["bufferViews"].extend([
        {"buffer": buffer, "byteLength": len(positions), "target": 34962},
        {"buffer": buffer, "byteOffset": len(positions), "byteLength": len(indices_bytes), "target": 34963},
    ])
    accessor = len(model["accessors"])
    model["accessors"].extend([
        {"bufferView": view, "componentType": 5126, "count": len(vertices), "type": "VEC3",
         "min": [-.30, -.30, -.34], "max": [.30, .30, -.015]},
        {"bufferView": view + 1, "componentType": 5123, "count": len(indices), "type": "SCALAR"},
    ])
    mesh = len(model["meshes"])
    model["meshes"].append({"primitives": [{
        "attributes": {"POSITION": accessor}, "indices": accessor + 1, "material": material,
    }]})
    for point in hubs:
        model["nodes"][model["scenes"][model.get("scene", 0)]["nodes"][0]]["children"].append(len(model["nodes"]))
        model["nodes"].append({"name": "engine_fan_spinner", "mesh": mesh, "translation": point})


def main():
    for suffix in (".gltf", ".lod.gltf"):
        repair_qatar_fans(suffix)
        for op in SCHEMES:
            write_repaired_model(f"b763-{op}-lv", suffix, "-body", lambda image: repaint_bands(image, op))

        key = "b789-thy-lv"
        with TemporaryDirectory() as tmp:
            subprocess.run(["node", str(WEB / "dev/livery3c-extract-uv.mjs"), "--out", tmp,
                            f"wing=liveries/{key}{suffix}"], check=True)
            geometry = json.loads((Path(tmp) / "wing.json").read_text(encoding="utf8"))
        size = 512 if suffix == ".lod.gltf" else 1024
        write_repaired_model(key, suffix, "-wing",
                             lambda image: trim_red_wing_paint(image, geometry, f"./{key}.{size}.ktx2"))


if __name__ == "__main__":
    main()
