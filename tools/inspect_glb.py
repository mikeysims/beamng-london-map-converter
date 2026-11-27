# Run: blender -b --factory-startup -P inspect_glb.py -- <file.glb> <report.json>
import bpy, sys, json
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
src, out = argv[0], argv[1]

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)

meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
lo = Vector((1e18,) * 3); hi = Vector((-1e18,) * 3)
tris = verts = 0
objs = []
for o in meshes:
    m = o.data
    for c in o.bound_box:
        w = o.matrix_world @ Vector(c)
        lo = Vector(map(min, lo, w)); hi = Vector(map(max, hi, w))
    t = sum(len(p.vertices) - 2 for p in m.polygons)
    tris += t; verts += len(m.vertices)
    objs.append((o.name, t, [round(v, 1) for v in (o.matrix_world @ Vector(o.bound_box[0]))]))

imgs = [{"name": i.name, "size": list(i.size)} for i in bpy.data.images]
report = {
    "objects_total": len(bpy.context.scene.objects),
    "mesh_objects": len(meshes),
    "triangles": tris,
    "vertices": verts,
    "bbox_min": [round(v, 2) for v in lo],
    "bbox_max": [round(v, 2) for v in hi],
    "extent": [round(h - l, 2) for h, l in zip(hi, lo)],
    "materials": len(bpy.data.materials),
    "images": len(imgs),
    "image_sizes": sorted({tuple(i["size"]) for i in imgs}),
    "largest_objects": sorted(objs, key=lambda x: -x[1])[:15],
    "sample_names": [o.name for o in meshes[:40]],
    "material_names": [m.name for m in bpy.data.materials][:60],
}
with open(out, "w") as f:
    json.dump(report, f, indent=1, default=list)
print("REPORT_WRITTEN", out)
