# blender -b --factory-startup -P export_occupancy.py -- <in.glb> <out.npy>
# Where the REAL city geometry is: 5 m grid cells covered by visual triangles of every tile except
# the PS2 river/backdrop tiles (see lod_tiles), with the lowest and highest z seen in each cell.
# The Thames water sheet and the mirrored reflections below it don't count either. convert_chunk.py uses this to drop
# backdrop scenery that duplicates the real city.
import bpy, sys, re
from mathutils import Vector
import numpy as np
glb, out = sys.argv[sys.argv.index("--") + 1:][:2]
WATER = "teg:19263"
CELL = 5.0
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)


def tile_of(o):
    while o is not None:
        m = re.match(r"t(\d+)", o.name)
        if m:
            return m.group(1)
        o = o.parent
    return None


def lod_tiles(objs, water_prefix):
    """PS2 river/backdrop tiles: no pedestrian collision, and either the Thames water sheet,
    mirrored reflections deep below zero, or a footprint over 200 m. Compact visual-only tiles
    (Big Ben, rooftops, landmarks) are real and are not included."""
    info = {}
    for o in objs:
        t = tile_of(o)
        if t is None:
            continue
        d = info.setdefault(t, {"chars": False, "water": False, "lo": [1e9] * 3, "hi": [-1e9] * 3})
        if o.name.endswith("_wall_characters_col"):
            d["chars"] = True
        if o.name.endswith("_col"):
            continue
        if any(s.material and s.material.name.startswith(water_prefix) for s in o.material_slots):
            d["water"] = True
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            d["lo"] = [min(a, b) for a, b in zip(d["lo"], w)]; d["hi"] = [max(a, b) for a, b in zip(d["hi"], w)]
    def fp(d):
        return max(d["hi"][0] - d["lo"][0], d["hi"][1] - d["lo"][1])
    # Normally a tile with pedestrian collision is real city. A few giant river tiles have some (a
    # bridge, an embankment) but are mostly river sheet, mirrored reflections and skyline cut-outs:
    # treat those as river tiles too; their bridges and roads survive through the road/bridge rules.
    return {t for t, d in info.items() if
            (not d["chars"] and (d["water"] or d["lo"][2] < -10 or fp(d) > 200)) or
            (d["chars"] and d["water"] and d["lo"][2] < -20 and fp(d) > 300)}


objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
lod = lod_tiles(objs, WATER)
pts = []
for o in objs:
    if o.name.endswith("_col") or tile_of(o) in lod:
        continue
    me = o.data
    co = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get("co", co)
    mw = np.array(o.matrix_world, np.float32)
    co = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
    me.calc_loop_triangles()
    T = len(me.loop_triangles)
    if T == 0:
        continue
    tv = np.empty(T * 3, np.int32); me.loop_triangles.foreach_get("vertices", tv)
    mi = np.empty(T, np.int32); me.loop_triangles.foreach_get("material_index", mi)
    water = np.array([bool(s.material and s.material.name.startswith(WATER)) for s in o.material_slots] or [False])
    t = co[tv].reshape(-1, 3, 3)
    t = t[~water[np.clip(mi, 0, len(water) - 1)] & (t[:, :, 2].max(1) > -1.0)]
    # sample each triangle at its corners, edge midpoints and centroid so big faces mark their cells
    s = np.concatenate([t.reshape(-1, 3), ((t + np.roll(t, 1, 1)) / 2).reshape(-1, 3), t.mean(1)])
    pts.append(s)
if pts:
    p = np.concatenate(pts)
    cell = np.floor(p[:, :2] / CELL).astype(np.int32)
    key = cell[:, 0].astype(np.int64) * 100000 + cell[:, 1]
    order = np.argsort(key)
    key, p, cell = key[order], p[order], cell[order]
    uk, first = np.unique(key, return_index=True)
    zmin = np.minimum.reduceat(p[:, 2], first); zmax = np.maximum.reduceat(p[:, 2], first)
    res = np.column_stack([cell[first, 0], cell[first, 1], zmin, zmax]).astype(np.float32)
else:
    res = np.zeros((0, 4), np.float32)
np.save(out, res)
print("OCC_OK", len(lod), len(res))
