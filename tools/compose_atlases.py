# blender -b --factory-startup -P compose_atlases.py -- <global_atlas.json> <out_dir>
# Paints every shared atlas page from its source textures (HD where available), with edge padding.
import bpy, sys, os, json
import numpy as np
gl_path, out_dir = sys.argv[sys.argv.index("--") + 1:][:2]
GL = json.load(open(gl_path))
os.makedirs(out_dir, exist_ok=True)
by_page = {}
for mid, r in GL["rects"].items():
    by_page.setdefault(r["page"], []).append(r)
for page, rs in by_page.items():
    W, H = GL["pages"][page]["size"]
    canvas = np.zeros((H, W, 4), np.float32)
    for r in rs:
        rx, ry, w, h = r["rect"]
        img = bpy.data.images.load(r["src"], check_existing=False)
        if tuple(img.size) != (w, h):
            img.scale(w, h)
        px = np.empty(w * h * 4, np.float32); img.pixels.foreach_get(px)
        ch = img.channels
        bpy.data.images.remove(img)
        px = px.reshape(h, w, 4)
        if ch < 4:
            px[..., 3] = 1.0
        pad = r["pad"]                              # the layout reserved exactly this margin
        canvas[ry - pad:ry + h + pad, rx - pad:rx + w + pad] = np.pad(px, ((pad, pad), (pad, pad), (0, 0)), mode="edge")
    img = bpy.data.images.new("gatlas_" + page, W, H, alpha=True)
    img.pixels.foreach_set(canvas.ravel())
    img.filepath_raw = os.path.join(out_dir, f"gatlas_{page}.color.png")
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    print("PAGE", page, W, H, len(rs), flush=True)
print("COMPOSE_OK", len(by_page))
