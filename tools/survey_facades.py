"""Which textures are building facades: blender -b --factory-startup -P survey_facades.py -- out.json big1.glb ...

For every material, sums triangle area on near-vertical faces and in total, and the share of that
vertical area lying more than 3 m above the lowest point of its tile (upper floors, not kerbs or
low walls). build_glow.py uses this to decide which textures get lit windows at night.
"""
import bpy, sys, re, json
import numpy as np

a = sys.argv[sys.argv.index("--") + 1:]
out, glbs = a[0], a[1:]
stats = {}


def tile_of(o):
    while o is not None:
        m = re.match(r"t(\d+)", o.name)
        if m:
            return m.group(1)
        o = o.parent
    return None


for glb in glbs:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=glb)
    objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and not o.name.endswith("_col")]
    tile_lo = {}
    data = []
    for o in objs:
        me = o.data
        n = len(me.vertices)
        if n == 0:
            continue
        co = np.empty(n * 3, np.float32); me.vertices.foreach_get("co", co)
        mw = np.array(o.matrix_world, np.float32)
        co = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
        me.calc_loop_triangles()
        T = len(me.loop_triangles)
        if T == 0:
            continue
        tv = np.empty(T * 3, np.int32); me.loop_triangles.foreach_get("vertices", tv)
        mi = np.empty(T, np.int32); me.loop_triangles.foreach_get("material_index", mi)
        t = co[tv].reshape(-1, 3, 3)
        names = [s.material.name.split(".")[0] if s.material else "" for s in o.material_slots] or [""]
        tl = tile_of(o)
        tile_lo[tl] = min(tile_lo.get(tl, 1e9), float(t[:, :, 2].min()))
        data.append((tl, t, mi, names))
    for tl, t, mi, names in data:
        cr = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        ar = np.linalg.norm(cr, axis=1) / 2
        nz = np.abs(cr[:, 2]) / np.maximum(2 * ar, 1e-9)
        vert = nz < 0.3
        high = t[:, :, 2].min(1) > tile_lo[tl] + 3.0
        for k, nm in enumerate(names):
            sel = np.clip(mi, 0, len(names) - 1) == k
            if not sel.any() or not nm:
                continue
            s = stats.setdefault(nm, [0.0, 0.0, 0.0])
            s[0] += float(ar[sel].sum()); s[1] += float(ar[sel & vert].sum()); s[2] += float(ar[sel & vert & high].sum())
json.dump({k: [round(v, 1) for v in s] for k, s in stats.items()}, open(out, "w"))
print("SURVEY_OK", len(stats))
