# blender -b --factory-startup -P fingerprint.py -- <list.txt> <out.npz>
# For each image path in list.txt: size and an 8x8 RGB(A) block-average signature.
# Works for PNG and DDS (Blender reads BC1/3/7 DDS).
import bpy, sys
import numpy as np
lst, out = sys.argv[sys.argv.index("--") + 1:][:2]
paths = [l.strip() for l in open(lst, encoding="utf-8") if l.strip()]
S = 8
names, sizes, sigs = [], [], []


def block_mean(px, n):
    h, w = px.shape[:2]
    ys = (np.arange(n + 1) * h) // n
    xs = (np.arange(n + 1) * w) // n
    out = np.zeros((n, n, px.shape[2]), np.float32)
    for i in range(n):
        for j in range(n):
            blk = px[ys[i]:max(ys[i + 1], ys[i] + 1), xs[j]:max(xs[j + 1], xs[j] + 1)]
            out[i, j] = blk.reshape(-1, px.shape[2]).mean(0)
    return out


for p in paths:
    try:
        img = bpy.data.images.load(p, check_existing=False)
        w, h = img.size
        if w == 0 or h == 0:
            bpy.data.images.remove(img); continue
        px = np.empty(w * h * 4, np.float32); img.pixels.foreach_get(px)
        ch = img.channels
        bpy.data.images.remove(img)
    except Exception:
        continue
    px = px.reshape(h, w, 4)
    if ch < 4:
        px[..., 3] = 1.0
    names.append(p); sizes.append((w, h)); sigs.append(block_mean(px, S).ravel())
np.savez(out, names=np.array(names), sizes=np.array(sizes, np.int32), sigs=np.array(sigs, np.float32))
print("FP_OK", len(names))
