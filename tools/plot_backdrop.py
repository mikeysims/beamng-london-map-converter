# blender -b --factory-startup -P plot_backdrop.py -- <out.png>
# Top-down map: grey = real (playable) city cells, red = removed backdrop pieces that lay beyond it.
import bpy, sys, os, glob, json
import numpy as np
out = os.path.abspath(sys.argv[sys.argv.index("--") + 1])
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
occ = np.concatenate([np.load(f) for f in glob.glob(os.path.join(root, "build/occupancy/*.npy"))])
pts = []
for f in glob.glob(os.path.join(root, "build/getaway_london/levels/getaway_london/art/shapes/chunks/*.meta.json")):
    pts += json.load(open(f)).get("backdrop", {}).get("beyond_xy", [])
pts = np.array(pts, np.float32).reshape(-1, 4)
x0, y0 = occ[:, 0].min() - 20, occ[:, 1].min() - 20
x1, y1 = occ[:, 0].max() + 20, occ[:, 1].max() + 20
S = 1  # px per 5 m cell
W, H = int(x1 - x0) * S, int(y1 - y0) * S
img = np.ones((H, W, 4), np.float32)
ix = ((occ[:, 0] - x0) * S).astype(int); iy = ((occ[:, 1] - y0) * S).astype(int)
img[iy, ix, :3] = 0.55
for x, y, n, z in pts:
    cx, cy = int((x / 5 - x0) * S), int((y / 5 - y0) * S)
    r = max(1, int(np.sqrt(n) / 4))
    img[max(0, cy - r):cy + r + 1, max(0, cx - r):cx + r + 1, :3] = (0.9, 0.1, 0.1)
im = bpy.data.images.new("m", W, H)
im.pixels.foreach_set(img.ravel())
im.filepath_raw = out; im.file_format = "PNG"; im.save()
print("PLOT_OK", len(pts), int(pts[:, 2].sum()) if len(pts) else 0)
