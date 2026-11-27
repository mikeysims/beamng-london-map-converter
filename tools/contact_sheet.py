# blender -b --factory-startup -P contact_sheet.py -- <dir> <out.png> <file1> <file2> ...
# Lays textures out in a grid (each scaled to 128x128) with a checkerboard behind alpha.
import bpy, sys, os
import numpy as np
a = sys.argv[sys.argv.index("--") + 1:]
d, out, files = a[0], a[1], a[2:]
C, S = 8, 128
R = (len(files) + C - 1) // C
sheet = np.zeros((R * (S + 4), C * (S + 4), 4), np.float32); sheet[..., 3] = 1
yy, xx = np.mgrid[0:S, 0:S]
checker = np.where(((yy // 16) + (xx // 16)) % 2 == 0, 0.85, 0.55)[..., None]
for i, f in enumerate(files):
    img = bpy.data.images.load(os.path.join(d, f), check_existing=False)
    img.scale(S, S)
    px = np.empty(S * S * 4, np.float32); img.pixels.foreach_get(px); px = px.reshape(S, S, 4)
    rgb = px[..., :3] * px[..., 3:4] + checker * (1 - px[..., 3:4])
    r, c = divmod(i, C)
    y0 = (R - 1 - r) * (S + 4); x0 = c * (S + 4)
    sheet[y0:y0 + S, x0:x0 + S, :3] = rgb
out_img = bpy.data.images.new("sheet", sheet.shape[1], sheet.shape[0])
out_img.pixels.foreach_set(sheet.ravel())
out_img.filepath_raw = os.path.abspath(out); out_img.file_format = "PNG"; out_img.save()
print("SHEET_OK", len(files))
