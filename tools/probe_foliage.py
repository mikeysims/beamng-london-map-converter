# blender -b --factory-startup -P probe_foliage.py -- <texcache_dir> <out.json>
# Find green, foliage-like textures and report their alpha statistics.
import bpy, sys, os, json
import numpy as np
d, out = sys.argv[sys.argv.index("--") + 1:][:2]
res = []
for f in sorted(os.listdir(d)):
    img = bpy.data.images.load(os.path.join(d, f), check_existing=False)
    px = np.empty(img.size[0] * img.size[1] * 4, np.float32); img.pixels.foreach_get(px)
    ch = img.channels
    bpy.data.images.remove(img)
    px = px.reshape(-1, 4)
    green = float(((px[:, 1] > px[:, 0] * 1.1) & (px[:, 1] > px[:, 2] * 1.1)).mean())
    a = px[:, 3]
    res.append({"f": f, "green": round(green, 2), "ch": ch, "amin": round(float(a.min()), 3), "amax": round(float(a.max()), 3),
                "a_lt_05": round(float((a < 0.5).mean()), 3), "a_mid": round(float(((a > 0.05) & (a < 0.95)).mean()), 3),
                "a_hist": np.histogram(a, bins=8, range=(0, 1))[0].tolist()})
json.dump(res, open(out, "w"))
print("FOLIAGE_OK", len(res))
