# blender -b --factory-startup -P compare_sheet.py -- <orig_dir> <hd_dir> <out.png> <file1> <file2> ...
# Each row: original texture (pixel-doubled) | HD replacement, both shown at 256 px tall.
import bpy, sys, os
import numpy as np
a = sys.argv[sys.argv.index("--") + 1:]
od, hd, out, files = a[0], a[1], a[2], a[3:]
S, G = 256, 8


def load(path, nearest):
    img = bpy.data.images.load(path, check_existing=False)
    w, h = img.size
    px = np.empty(w * h * 4, np.float32); img.pixels.foreach_get(px); px = px.reshape(h, w, 4)
    bpy.data.images.remove(img)
    ys = (np.arange(S) * h // S); xs = (np.arange(S) * w // S)
    return px[ys][:, xs]


rows = []
for f in files:
    o = load(os.path.join(od, f), True); h = load(os.path.join(hd, f), False)
    gap = np.ones((S, G, 4), np.float32)
    rows.append(np.concatenate([o, gap, h], 1))
    rows.append(np.ones((G, rows[-1].shape[1], 4), np.float32))
sheet = np.concatenate(rows[::-1], 0)
sheet[..., 3] = 1
img = bpy.data.images.new("cmp", sheet.shape[1], sheet.shape[0])
img.pixels.foreach_set(sheet.ravel())
img.filepath_raw = os.path.abspath(out); img.file_format = "PNG"; img.save()
print("CMP_OK")
