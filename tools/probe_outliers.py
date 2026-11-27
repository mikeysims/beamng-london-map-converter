# blender -b --factory-startup -P probe_outliers.py -- a.glb ...   -> objects with odd extents / long edges
import bpy, sys
import numpy as np
for f in sys.argv[sys.argv.index("--") + 1:]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=f)
    for o in bpy.context.scene.objects:
        if o.type != "MESH" or o.name.endswith("_col"):
            continue
        me = o.data
        co = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get("co", co)
        mw = np.array(o.matrix_world, np.float32)
        co = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
        me.calc_loop_triangles()
        tv = np.empty(len(me.loop_triangles) * 3, np.int32); me.loop_triangles.foreach_get("vertices", tv)
        t = co[tv].reshape(-1, 3, 3)
        e = np.max(np.linalg.norm(t - np.roll(t, 1, axis=1), axis=2), axis=1)
        ext = co.max(0) - co.min(0)
        bad = (e > 150).sum()
        if bad or ext[2] > 90 or ext[0] > 900 or ext[1] > 900 or co[:, 2].min() < -20:
            mats = {s.material.name for s in o.material_slots if s.material}
            print("OUTLIER", f.split("\\")[-1].split("/")[-1], o.name, "tris", len(t), "longedge", round(float(e.max()), 1),
                  "n>150", int(bad), "z", round(float(co[:, 2].min()), 1), round(float(co[:, 2].max()), 1),
                  "ext", [round(float(v)) for v in ext], sorted(mats)[:3])
