# blender -b --factory-startup -P render_object.py -- <in.glb> <object-name-substring> <out.png>
# Quick textured look at one object (workbench renderer), camera framed on its bounding box.
import bpy, sys
from mathutils import Vector
glb, needle, out = sys.argv[sys.argv.index("--") + 1:][:3]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)
objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and needle in o.name and not o.name.endswith("_col")]
for o in bpy.context.scene.objects:
    if o.type == "MESH" and o not in objs:
        o.hide_render = True
pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
ctr, size = (lo + hi) / 2, (hi - lo).length
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
bpy.context.scene.collection.objects.link(cam)
cam.location = ctr + Vector((0.9, -0.9, 0.35)).normalized() * size * 1.1
cam.rotation_euler = (ctr - cam.location).to_track_quat("-Z", "Y").to_euler()
cam.data.clip_end = size * 10
sc = bpy.context.scene
sc.camera = cam
sc.render.engine = "BLENDER_WORKBENCH"
sc.display.shading.color_type = "TEXTURE"
sc.display.shading.light = "FLAT"
sc.render.resolution_x, sc.render.resolution_y = 900, 900
import os
sc.render.filepath = os.path.abspath(out)
bpy.ops.render.render(write_still=True)
print("RENDERED", [o.name for o in objs], "z", round(lo.z, 1), round(hi.z, 1))
