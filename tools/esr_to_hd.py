# blender -b --factory-startup -P esr_to_hd.py -- <orig_dir> <esr_dir> <hd_dir> [scale]
# Real-ESRGAN gives 4x; store `scale`x (default 2) of the original size in the HD folder, keeping
# the original alpha range.
import bpy, sys, os
import numpy as np
a = sys.argv[sys.argv.index("--") + 1:]
od, ed, hd = a[:3]
SCALE = int(a[3]) if len(a) > 3 else 2
os.makedirs(hd, exist_ok=True)
n = 0
for f in sorted(os.listdir(ed)):
    if not f.endswith(".png") or not os.path.exists(os.path.join(od, f)):
        continue
    o = bpy.data.images.load(os.path.join(od, f), check_existing=False)
    w, h = o.size
    bpy.data.images.remove(o)
    img = bpy.data.images.load(os.path.join(ed, f), check_existing=False)
    W, H = img.size
    px = np.empty(W * H * 4, np.float32); img.pixels.foreach_get(px)
    ch = img.channels
    bpy.data.images.remove(img)
    px = px.reshape(H, W, 4)
    if ch < 4:
        px[..., 3] = 1.0
    tw, th = w * SCALE, h * SCALE
    if W % tw == 0 and H % th == 0:
        px = px.reshape(th, H // th, tw, W // tw, 4).mean((1, 3))
    out = bpy.data.images.new("hd", px.shape[1], px.shape[0], alpha=True)
    out.pixels.foreach_set(np.clip(px, 0, 1).ravel())
    out.filepath_raw = os.path.join(hd, f); out.file_format = "PNG"; out.save()
    bpy.data.images.remove(out)
    n += 1
print("ESRHD_OK", n)
