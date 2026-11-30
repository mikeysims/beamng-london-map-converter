"""Top-down photo of the map for the AI road editor's texture overlay.

  blender -b --factory-startup -P render_aerial.py -- render parts_dir big12.glb
  blender -b --factory-startup -P render_aerial.py -- merge parts_dir tiles_dir

render: one chunk seen straight down, flat lit with its own textures (road markings, arrows, zebra
        crossings), cut into the shared 128 m tile grid: parts_dir/<tx>_<ty>__big12.png (with alpha).
merge:  lays the parts of each tile over one another into tiles_dir/0/<tx>_<ty>.jpg (0.25 m a
        pixel) and a coarser level tiles_dir/1/<tx>_<ty>.jpg (1 m a pixel, 512 m tiles), plus
        tiles_dir/index.json for the editor. Tile (tx, ty) covers x tx*T..(tx+1)*T, y likewise.
"""
import bpy, sys, os, re, glob, json
import numpy as np
from mathutils import Vector

T = 128.0          # tile size, metres
PX = 512           # tile size, pixels (0.25 m a pixel: arrows and lane lines are readable)
L1 = 4             # level 1 tile = 4 x 4 level 0 tiles, at 1 m a pixel

a = sys.argv[sys.argv.index("--") + 1:]
mode = a[0]


def save(path, rgba, fmt):
    h, w = rgba.shape[:2]
    img = bpy.data.images.new("out", w, h, alpha=fmt == "PNG")
    img.pixels.foreach_set(rgba.astype(np.float32).ravel())
    img.filepath_raw = path
    img.file_format = fmt
    img.save()
    bpy.data.images.remove(img)


def load(path):
    img = bpy.data.images.load(path, check_existing=False)
    w, h = img.size
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    return px.reshape(h, w, 4)


if mode == "render":
    out, glb = a[1], a[2]
    name = os.path.basename(glb)[:-4]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb)
    lo = np.full(3, 1e9); hi = np.full(3, -1e9)
    for o in list(bpy.context.scene.objects):
        if o.type != "MESH":
            continue
        if "_col" in o.name or o.name.lower().startswith("col"):
            bpy.data.objects.remove(o)              # the game's invisible collision shapes
            continue
        bb = np.array([tuple(o.matrix_world @ Vector(c)) for c in o.bound_box])
        lo = np.minimum(lo, bb.min(0)); hi = np.maximum(hi, bb.max(0))
    if (hi < lo).any():
        print("AERIAL_OK 0"); sys.exit(0)
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_WORKBENCH"
    sh = sc.display.shading
    sh.light = "FLAT"; sh.color_type = "TEXTURE"; sh.show_shadows = False; sh.show_cavity = False
    sh.show_object_outline = False
    sc.render.film_transparent = True
    sc.render.resolution_x = sc.render.resolution_y = PX
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"; sc.render.image_settings.color_mode = "RGBA"
    sc.view_settings.view_transform = "Standard"
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam); sc.camera = cam
    cam.data.type = "ORTHO"; cam.data.ortho_scale = T
    cam.data.clip_start = 0.1; cam.data.clip_end = float(hi[2] - lo[2]) + 200
    os.makedirs(out, exist_ok=True)
    n = 0
    for tx in range(int(np.floor(lo[0] / T)), int(np.floor(hi[0] / T)) + 1):
        for ty in range(int(np.floor(lo[1] / T)), int(np.floor(hi[1] / T)) + 1):
            cam.location = ((tx + 0.5) * T, (ty + 0.5) * T, float(hi[2]) + 50)
            cam.rotation_euler = (0, 0, 0)          # looking straight down, north up
            sc.render.filepath = os.path.join(out, f"{tx}_{ty}__{name}.png")
            bpy.ops.render.render(write_still=True)
            n += 1
    print("AERIAL_OK", n)

elif mode == "merge":
    parts, out = a[1], a[2]
    tiles = {}
    for f in glob.glob(os.path.join(parts, "*__*.png")):
        m = re.match(r"(-?\d+)_(-?\d+)__", os.path.basename(f))
        tiles.setdefault((int(m.group(1)), int(m.group(2))), []).append(f)
    os.makedirs(os.path.join(out, "0"), exist_ok=True)
    os.makedirs(os.path.join(out, "1"), exist_ok=True)
    bg = np.array([0.09, 0.11, 0.14])
    small = {}
    done0 = []
    for (tx, ty), fs in tiles.items():
        acc = np.zeros((PX, PX, 3), np.float32); al = np.zeros((PX, PX, 1), np.float32)
        for f in sorted(fs):
            p = load(f)
            if p.shape[:2] != (PX, PX):
                continue
            pa = p[..., 3:4]
            acc = p[..., :3] * pa + acc * (1 - pa); al = pa + al * (1 - pa)
        if al.max() < 0.01:
            continue
        rgb = acc + bg * (1 - al)
        save(os.path.join(out, "0", f"{tx}_{ty}.jpg"), np.dstack([rgb, np.ones((PX, PX))]), "JPEG")
        done0.append([tx, ty])
        q = PX // L1
        small[(tx, ty)] = rgb.reshape(q, L1, q, L1, 3).mean((1, 3))
    done1 = []
    for (Tx, Ty) in {(tx // L1, ty // L1) for tx, ty in small}:
        q = PX // L1
        big = np.tile(bg, (PX, PX, 1)).astype(np.float32)
        for i in range(L1):
            for j in range(L1):
                s = small.get((Tx * L1 + i, Ty * L1 + j))
                if s is not None:
                    big[j * q:(j + 1) * q, i * q:(i + 1) * q] = s      # rows bottom-up, like Blender's
        save(os.path.join(out, "1", f"{Tx}_{Ty}.jpg"), np.dstack([big, np.ones((PX, PX))]), "JPEG")
        done1.append([Tx, Ty])
    json.dump({"tile": T, "px": PX, "levels": [{"size": T, "tiles": done0}, {"size": T * L1, "tiles": done1}]},
              open(os.path.join(out, "index.json"), "w"))
    print("AERIAL_OK", len(done0), len(done1))
