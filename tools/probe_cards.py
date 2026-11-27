# blender -b --factory-startup -P probe_cards.py -- <in.glb> <out.json>
# Large, near-vertical triangles ("billboard cards"): per object, how many and where.
import bpy, sys, json
import numpy as np
glb, out = sys.argv[sys.argv.index("--") + 1:][:2]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)
res = []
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
    big = (nz < 0.2) & (area > 120)
    if not big.any():
        continue
    for i in np.where(big)[0]:
        m = o.material_slots[tm[i]].material.name if o.material_slots and o.material_slots[tm[i]].material else "-"
        c = t[i].mean(0)
        res.append({"obj": o.name, "tris_obj": T, "mat": m, "area": round(float(area[i])),
                    "c": [round(float(v), 1) for v in c], "zmin": round(float(t[i, :, 2].min()), 1),
                    "zmax": round(float(t[i, :, 2].max()), 1)})
json.dump(res, open(out, "w"))
print("CARDS_OK", len(res))
