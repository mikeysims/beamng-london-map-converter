"""Night window glow maps.  blender -b --factory-startup -P build_glow.py -- jobs.json

jobs.json: [{"src": colour png, "out": glow png, "rects": [[x, y, w, h, seed], ...] or null}, ...]
For each job the glow map is black except inside the given rects (facade textures within an
atlas page; null = the whole image is one facade texture). There the window glass, dark and
grey-blue against the wall, is lit in blocks: roughly half the windows warm or cool white, the rest
dark, so buildings look occupied rather than uniformly lit. BeamNG shows the map only at night
(instanceEmissive + nightEmissive, see build_level.py).
"""
import bpy, sys, os, json, zlib, struct
import numpy as np

jobs = json.load(open(sys.argv[sys.argv.index("--") + 1]))


def load(path):
    img = bpy.data.images.load(path, check_existing=False)
    w, h = img.size
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    return px.reshape(h, w, 4)[:, :, :3]             # Blender's bottom-up rows, the same way up as UVs and atlas rects


def save_png(path, rgb):
    a = np.clip(rgb[::-1] * 255 + 0.5, 0, 255).astype(np.uint8)   # PNG rows go top-down
    h, w = a.shape[:2]
    raw = b"".join(b"\x00" + a[i].tobytes() for i in range(h))
    def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def box3(m):
    p = np.pad(m.astype(np.float32), 1, mode="edge")
    return sum(p[1 + dy:p.shape[0] - 1 + dy, 1 + dx:p.shape[1] - 1 + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)) / 9


def glow(rgb, seed):
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    L = 0.3 * r + 0.59 * g + 0.11 * b
    med = float(np.median(L))
    h, w = L.shape
    # windows are darker than the wall around them: compare with a local average (the textures are
    # small, so a window may be only a few pixels across)
    R = int(max(2, min(h, w) // 10))
    ii = np.pad(np.cumsum(np.cumsum(np.pad(L, R, mode="edge"), 0), 1), ((1, 0), (1, 0)))
    n = 2 * R + 1
    local = (ii[n:, n:] - ii[:-n, n:] - ii[n:, :-n] + ii[:-n, :-n])[:h, :w] / (n * n)
    thr = np.minimum(local * 0.82, med * 0.95)
    m = (L < thr) & (b >= r * 0.85) & (g <= np.maximum(r, b) * 1.15)   # grey-blue glass: not brick, not foliage
    m = box3(m) > 0.34                               # drop single specks
    share = float(m.mean())
    if share < 0.02 or share > 0.7:                  # no windows found, or noise all over
        return None
    B = int(max(6, min(h, w) // 8))                  # roughly one window per block
    rng = np.random.default_rng(seed)
    gy, gx = (h + B - 1) // B, (w + B - 1) // B
    lit = rng.random((gy, gx)) < 0.55
    warm = rng.random((gy, gx)) < 0.7
    col = np.where(warm[..., None], np.array([1.0, 0.78, 0.5]), np.array([0.85, 0.92, 1.0]))
    lit = np.repeat(np.repeat(lit, B, 0), B, 1)[:h, :w]
    col = np.repeat(np.repeat(col, B, 0), B, 1)[:h, :w]
    k = (0.6 + 0.4 * np.clip((thr - L) / np.maximum(thr, 1e-3), 0, 1)) * (m & lit)
    return col * k[..., None]


def feature(rgb, tint, mode):
    """Floodlit landmark (the London Eye): the whole texture glows in one colour. "bright" lights only
    the pale parts (white steel, not the red band); "all" lights everything (glass capsules)."""
    L = 0.3 * rgb[..., 0] + 0.59 * rgb[..., 1] + 0.11 * rgb[..., 2]
    k = np.clip((L - 0.45) / 0.35, 0, 1) if mode == "bright" else 0.55 + 0.45 * L
    return np.array(tint, np.float32) * k[..., None]


done = lit_rects = 0
for j in jobs:
    rgb = load(j["src"])
    if j.get("tint"):
        save_png(j["out"], feature(rgb, j["tint"], j.get("mode", "all")))
        done += 1; lit_rects += 1
        continue
    out = np.zeros_like(rgb)
    if j["rects"] is None:
        H, W = rgb.shape[:2]
        rects = [[0, 0, W, H, j.get("seed", 1)]]
    else:
        rects = j["rects"]
    sx = rgb.shape[1] / j["size"][0] if j.get("size") else 1.0      # atlas painted at another resolution
    sy = rgb.shape[0] / j["size"][1] if j.get("size") else 1.0
    for x, y, w, h, seed in rects:
        x, y, w, h = int(x * sx), int(y * sy), int(w * sx), int(h * sy)
        part = rgb[y:y + h, x:x + w]
        if part.size == 0:
            continue
        gl = glow(part, int(seed))
        if gl is not None:
            out[y:y + h, x:x + w] = gl
            lit_rects += 1
    save_png(j["out"], out)
    done += 1
print("GLOW_OK", done, lit_rects)
