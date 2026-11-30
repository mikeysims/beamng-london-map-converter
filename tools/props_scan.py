"""Find the moveable-prop designs (props.KINDS) in rip chunks.

  blender -b --factory-startup -P props_scan.py -- <out_dir> <chunk.glb> [<chunk.glb> ...]

Writes <out_dir>/<chunk>.json: every copy of a known design with sample vertices (world space), and
the full mesh (corners with uv and material) of the first copy of each design in the chunk, for
props_mod.py to build the design from.
"""
import bpy, sys, os, re, json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import props

argv = sys.argv[sys.argv.index("--") + 1:]
OUT = argv[0]
os.makedirs(OUT, exist_ok=True)
for path in argv[1:]:
    name = os.path.splitext(os.path.basename(path))[0]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=path)
    copies, meshes = [], {}
    for o in bpy.context.scene.objects:
        if o.type != "MESH" or not re.fullmatch(r"o\d+", o.name):
            continue
        key = props.key_of([s.material.name for s in o.material_slots if s.material], len(o.data.vertices))
        kind = props.BY_KEY.get(key)
        if not kind:
            continue
        mw = o.matrix_world
        vs = [mw @ v.co for v in o.data.vertices]
        copies.append({"o": o.name, "k": kind[0],
                       "s": [[round(c, 4) for c in vs[i]] for i in props.sample_idx(len(vs))]})
        if kind[0] in meshes:
            continue
        me = o.data
        me.calc_loop_triangles()
        uv = me.uv_layers.active.data if me.uv_layers.active else None
        slots = [props.mat_id(s.material.name) if s.material else "" for s in o.material_slots]
        tris = []
        for t in me.loop_triangles:
            m = slots[t.material_index] if t.material_index < len(slots) else ""
            tris.append([m] + [[round(c, 4) for c in vs[me.loops[li].vertex_index]]
                               + ([round(uv[li].uv[0], 5), round(uv[li].uv[1], 5)] if uv else [0, 0])
                               for li in t.loops])
        meshes[kind[0]] = {"o": o.name, "verts": [[round(c, 4) for c in v] for v in vs], "tris": tris}
    with open(os.path.join(OUT, name + ".json"), "w") as f:
        json.dump({"copies": copies, "meshes": meshes}, f)
print("SCAN_OK")
