"""Match PCSX2 replacement textures (by content) to the map's extracted textures and write HD copies.

blender -b --factory-startup --python tools/match_pack.py -- <ours.npz> <pack_npz_glob> <out_dir> <report.json> [scale]

For each map texture: shortlist pack textures with the same aspect ratio by 8x8 colour signature,
then confirm by shrinking the pack texture to the original size and comparing all pixels (RGB RMSE).
Confirmed matches are written to out_dir at `scale` x the original size (default 2), with the
PS2-range alpha (0.5 = opaque) expanded to 0..1.
"""
import bpy, sys, os, glob, json
import numpy as np

a = sys.argv[sys.argv.index("--") + 1:]
OURS, PACKGLOB, OUT, REPORT = a[:4]
SCALE = int(a[4]) if len(a) > 4 else 2
ACCEPT = 0.045        # RGB RMSE (0..1) for a confirmed match
SHORTLIST = 4
os.makedirs(OUT, exist_ok=True)

o = np.load(OURS)
p_names, p_sizes, p_sigs = [], [], []
for f in sorted(glob.glob(PACKGLOB)):
    d = np.load(f)
    p_names += list(d["names"]); p_sizes.append(d["sizes"]); p_sigs.append(d["sigs"])
p_sizes = np.concatenate(p_sizes); p_sigs = np.concatenate(p_sigs)
p_names = np.array(p_names)
print("ours", len(o["names"]), "pack", len(p_names))


def rgb_sig(s):
    return s.reshape(-1, 8, 8, 4)[..., :3].reshape(len(s), -1)


P_rgb = rgb_sig(p_sigs)
O_rgb = rgb_sig(o["sigs"])
p_aspect = np.round(np.log2(p_sizes[:, 0] / p_sizes[:, 1]), 3)


def load(path):
    img = bpy.data.images.load(path, check_existing=False)
    w, h = img.size
    px = np.empty(w * h * 4, np.float32); img.pixels.foreach_get(px)
    ch = img.channels
    bpy.data.images.remove(img)
    px = px.reshape(h, w, 4)
    if ch < 4:
        px[..., 3] = 1.0
    return px


def shrink(px, w, h):
    H, W = px.shape[:2]
    fy, fx = H // h, W // w
    if fy < 1 or fx < 1 or fy * h != H or fx * w != W:
        return None
    return px.reshape(h, fy, w, fx, 4).mean((1, 3))


def save(px, path):
    h, w = px.shape[:2]
    img = bpy.data.images.new("hd", w, h, alpha=True)
    img.pixels.foreach_set(np.clip(px, 0, 1).ravel())
    img.filepath_raw = path; img.file_format = "PNG"; img.save()
    bpy.data.images.remove(img)


report = {}
matched = 0
for i, (name, (w, h)) in enumerate(zip(o["names"], o["sizes"])):
    asp = round(float(np.log2(w / h)), 3)
    cand = np.where((p_aspect == asp) & (p_sizes[:, 0] >= w))[0]
    if not len(cand):
        continue
    d = np.abs(P_rgb[cand] - O_rgb[i]).mean(1)
    best = cand[np.argsort(d)[:SHORTLIST]]
    ours = load(str(name))
    found = None
    for k in best:
        pk = load(str(p_names[k]))
        sm = shrink(pk, w, h)
        if sm is None:
            continue
        rmse = float(np.sqrt(((sm[..., :3] - ours[..., :3]) ** 2).mean()))
        if found is None or rmse < found[0]:
            found = (rmse, k, pk)
    if found and found[0] < ACCEPT:
        rmse, k, pk = found
        hd = shrink(pk, w * SCALE, h * SCALE)
        if hd is None:
            hd = pk
        # PS2 alpha: 0x80 (0.5) is opaque. Rescale so it matches the extracted texture's range.
        oa = ours[..., 3].max()
        pa = max(float(hd[..., 3].max()), 1e-3)
        hd[..., 3] = np.clip(hd[..., 3] * (oa / pa), 0, 1)
        save(hd, os.path.join(OUT, os.path.basename(str(name))))
        report[os.path.basename(str(name))] = {"pack": os.path.basename(str(p_names[k])), "rmse": round(rmse, 4)}
        matched += 1
    if i % 500 == 0:
        print("progress", i, "matched", matched, flush=True)
json.dump(report, open(REPORT, "w"), indent=0)
print("MATCH_OK", matched, "of", len(o["names"]))
