# blender -b --factory-startup -P probe_uv.py -- a.glb b.glb ...
# How many materials could be atlased if each triangle's UVs are shifted by whole tiles?
import bpy, sys
import numpy as np
files = sys.argv[sys.argv.index("--") + 1:]
tot = {"mats": 0, "strict": 0, "shift": 0}
for f in files:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=f)
    per = {}
    for o in bpy.context.scene.objects:
        if o.type != "MESH" or o.name.endswith("_col") or not o.data.uv_layers.active:
            continue
        me = o.data
        me.calc_loop_triangles()
        T = len(me.loop_triangles)
        tl = np.empty(T * 3, np.int32); me.loop_triangles.foreach_get("loops", tl)
        tm = np.empty(T, np.int32); me.loop_triangles.foreach_get("material_index", tm)
        uv = np.empty(len(me.loops) * 2, np.float32); me.uv_layers.active.data.foreach_get("uv", uv)
        t = uv.reshape(-1, 2)[tl].reshape(-1, 3, 2)
        strict = ((t < -0.02) | (t > 1.02)).any((1, 2))
        lo = np.floor(t.min(1) + 0.02)
        s = t - lo[:, None, :]
        shift = ((s < -0.02) | (s > 1.02)).any((1, 2))
        for i, sl in enumerate(o.material_slots):
            if not sl.material:
                continue
            m = sl.material.name.split(".")[0]
            sel = tm == i
            a = per.setdefault(m, [False, False])
            a[0] |= bool(strict[sel].any()); a[1] |= bool(shift[sel].any())
    for m, (st, sh) in per.items():
        tot["mats"] += 1; tot["strict"] += st; tot["shift"] += sh
print("UVPROBE", tot)
