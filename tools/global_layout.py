"""Plan map-wide shared texture atlases (each texture stored once).

python -I tools/global_layout.py
Reads the chunk metas (which textures are atlasable, and whether they're cut-outs), picks each
texture's source (HD copy in build/texcache_up if present, else build/texcache), and shelf-packs
them into 4096x4096 pages per group (opaque / cut). Writes build/global_atlas.json:
  {"pages": {"opaque0": {"size": [W, H], "group": "opaque"}, ...},
   "rects": {"gw_teg_123_0": {"page": "opaque0", "rect": [x, y, w, h], "src": "...png"}}}
rect is in page pixels (bottom-left origin, like Blender images / UV space).
"""
import json, os, glob, struct

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHUNKS = os.path.join(ROOT, "build", "getaway_london", "levels", "getaway_london", "art", "shapes", "chunks")
TEXCACHE = os.path.join(ROOT, "build", "texcache")
TEXUP = os.path.join(ROOT, "build", "texcache_up")
if os.environ.get("GW_NO_HD") == "1":   # original PS2 textures only
    TEXUP = os.path.join(ROOT, "build", "_no_hd_")
OUT = os.path.join(ROOT, "build", "global_atlas.json")
PAGE = 4096
BASE_PAD = 4


def png_size(path):
    with open(path, "rb") as f:
        b = f.read(24)
    return struct.unpack(">II", b[16:24])


group = {}
for f in glob.glob(os.path.join(CHUNKS, "*.meta.json")):
    m = json.load(open(f))
    if "atlas_candidates" not in m:   # old per-chunk metas: atlas keys are the groups themselves
        for g, a in m.get("atlases", {}).items():
            g = "cut" if g.startswith("cut") else "opaque"   # (shared-atlas page names are e.g. opaque3)
            for mid in a["rects"]:
                if g == "cut" or mid not in group:
                    group[mid] = g
        # metas written by the global-atlas converter list candidates explicitly
    for mid in m.get("atlas_candidates", {}):
        g = m["atlas_candidates"][mid]
        if g == "cut" or mid not in group:
            group[mid] = g

items = []
for mid, g in group.items():
    fn = mid + ".color.png"
    orig = os.path.join(TEXCACHE, fn)
    if not os.path.exists(orig):
        continue
    up = os.path.join(TEXUP, fn)
    src = up if os.path.exists(up) else orig
    w, h = png_size(src)
    ow, oh = png_size(orig)
    pad = BASE_PAD * max(1, w // max(ow, 1))
    items.append((g, mid, src, w, h, pad))

pages, rects = {}, {}
for g in ("opaque", "cut"):
    its = sorted([i for i in items if i[0] == g], key=lambda i: (-(i[4] + 2 * i[5]), -(i[3] + 2 * i[5])))
    page_i, x, y, shelf = 0, 0, 0, 0
    used_h = {}
    for _, mid, src, w, h, pad in its:
        cw, ch = w + 2 * pad, h + 2 * pad
        if x + cw > PAGE:
            x, y, shelf = 0, y + shelf, 0
        if y + ch > PAGE:
            page_i += 1; x, y, shelf = 0, 0, 0
        name = f"{g}{page_i}"
        rects[mid] = {"page": name, "rect": [x + pad, y + pad, w, h], "pad": pad, "src": src}
        used_h[name] = max(used_h.get(name, 0), y + ch)
        x += cw; shelf = max(shelf, ch)
    for name, uh in used_h.items():
        H = 1
        while H < uh:
            H *= 2
        pages[name] = {"size": [PAGE, max(H, 16)], "group": g}

json.dump({"pages": pages, "rects": rects}, open(OUT, "w"))
px = sum(p["size"][0] * p["size"][1] for p in pages.values())
used = sum(r["rect"][2] * r["rect"][3] for r in rects.values())
hd = sum(1 for r in rects.values() if r["src"].startswith(TEXUP))
print(f"textures {len(rects)} ({hd} HD)  pages {len(pages)}  page px {px/1e6:.0f}M  used {used/1e6:.0f}M  fill {used/max(px,1):.2f}")
