# blender -b --factory-startup -P probe_sheets.py -- <in.glb> <floors_dir> <out.json>
# Flat visual surfaces hanging 0.3-3 m above drivable floor (from any chunk): low "sheets" over roads.
import bpy, sys, os, glob, json
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
glb, fdir, out = sys.argv[sys.argv.index("--") + 1:][:3]
allf = np.concatenate([np.load(f).reshape(-1, 3) for f in sorted(glob.glob(os.path.join(fdir, "*.npy")))])
fb = BVHTree.FromPolygons(allf.tolist(), [(i, i + 1, i + 2) for i in range(0, len(allf), 3)], all_triangles=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)
res = {}
for o in bpy.context.scene.objects:
    if o.type != "MESH" or o.name.endswith("_col"):
        continue
    me = o.data
    me.calc_loop_triangles()
    T = len(me.loop_triangles)
    if not T:
        continue
    co = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get("co", co)
    mw = np.array(o.matrix_world, np.float32)
    co = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
    tv = np.empty(T * 3, np.int32); me.loop_triangles.foreach_get("vertices", tv)
    tm = np.empty(T, np.int32); me.loop_triangles.foreach_get("material_index", tm)
    t = co[tv].reshape(-1, 3, 3)
    cr = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    area = np.linalg.norm(cr, axis=1) / 2
    nz = np.abs(cr[:, 2]) / np.maximum(np.linalg.norm(cr, axis=1), 1e-9)
    for i in np.where((nz > 0.9) & (area > 30))[0]:
        hits = 0; samples = 0
        for w in ((1/3, 1/3), (0.6, 0.2), (0.2, 0.6), (0.2, 0.2)):
            p = t[i, 0] + (t[i, 1] - t[i, 0]) * w[0] + (t[i, 2] - t[i, 0]) * w[1]
            h = fb.ray_cast(Vector((p[0], p[1], p[2] - 0.3)), Vector((0, 0, -1)), 2.7)
            samples += 1
            hits += h[0] is not None
        if hits >= 2:
            m = o.material_slots[tm[i]].material.name.split(".")[0] if o.material_slots and o.material_slots[tm[i]].material else "-"
            k = (o.name, m)
            r = res.setdefault(k, {"obj": o.name, "mat": m, "area": 0, "n": 0, "c": [round(float(v), 1) for v in t[i].mean(0)]})
            r["area"] += float(area[i]); r["n"] += 1
json.dump(list(res.values()), open(out, "w"))
print("SHEETS_OK", len(res))
