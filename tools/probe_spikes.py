# blender -b --factory-startup -P probe_spikes.py -- a.glb b.glb ...
# Very tall, very thin geometry (a "line to the sky"): triangles spanning > 40 m vertically
# whose horizontal footprint is under 3 m.
import bpy, sys
import numpy as np
for glb in sys.argv[sys.argv.index("--") + 1:]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb)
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
        zs = t[:, :, 2].max(1) - t[:, :, 2].min(1)
        xy = np.maximum(t[:, :, 0].max(1) - t[:, :, 0].min(1), t[:, :, 1].max(1) - t[:, :, 1].min(1))
        sel = (zs > 40) & (xy < 3)
        for i in np.where(sel)[0]:
            m = o.material_slots[tm[i]].material.name if o.material_slots and o.material_slots[tm[i]].material else "-"
            print("SPIKE", glb.replace("\\", "/").split("/")[-1], o.name, "objtris", T, m,
                  "z", round(float(t[i, :, 2].min()), 1), round(float(t[i, :, 2].max()), 1),
                  "xy", round(float(xy[i]), 2), "at", [round(float(v), 1) for v in t[i].mean(0)[:2]])
