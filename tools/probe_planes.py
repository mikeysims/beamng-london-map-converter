# blender -b --factory-startup -P probe_planes.py -- a.glb b.glb ...
# Large near-horizontal visual triangles (water sheets etc.): object, material, height, extent.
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
        cr = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        area = np.linalg.norm(cr, axis=1) / 2
        nz = np.abs(cr[:, 2]) / np.maximum(np.linalg.norm(cr, axis=1), 1e-9)
        sel = (nz > 0.95) & (area > 1500)
        if not sel.any():
            continue
        mats = {}
        for i in np.where(sel)[0]:
            m = o.material_slots[tm[i]].material.name.split(".")[0] if o.material_slots else "-"
            a = mats.setdefault(m, [0, 1e9, -1e9])
            a[0] += float(area[i]); a[1] = min(a[1], float(t[i, :, 2].min())); a[2] = max(a[2], float(t[i, :, 2].max()))
        for m, (ar, z0, z1) in mats.items():
            print("PLANE", glb.split("/")[-1].split("\\")[-1], o.name, "objtris", T, m, "area", round(ar), "z", round(z0, 1), round(z1, 1))
