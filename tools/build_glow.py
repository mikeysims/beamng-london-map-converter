"""Night window glow maps.  blender -b --factory-startup -P build_glow.py -- jobs.json

jobs.json: [{"src": colour png, "out": glow png, "rects": [[x, y, w, h, seed], ...] or null}, ...]
For each job the glow map is black except inside the given rects (facade textures within an
atlas page; null = the whole image is one facade texture). There the facade is floodlit: its own
texture, brighter for textures at street level than for upper floors (the
"high" share: how much of the texture sits more than 3 m up), so streets read as lit from below.
On top, the window glass (dark and grey-blue against the wall) is lit in blocks, so buildings look
occupied. Each facade texture gets a character (MOODS): amber homes and pubs, warm white, offices
lit floor by floor in cool or blue-white light, or a mix, and a floodlight colour to match. BeamNG shows the map only at night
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


# colour temperature ramp, t = 0 (low-pressure sodium) .. 1 (cold office daylight tubes)
TEMP_T = np.array([0.0, 0.2, 0.4, 0.6, 0.8, 1.0], np.float32)
TEMP_RGB = np.array([[1.00, 0.55, 0.20],      # ~2000 K sodium
                     [1.00, 0.68, 0.36],      # ~2700 K tungsten, amber rooms
                     [1.00, 0.80, 0.58],      # ~3200 K warm white
                     [1.00, 0.90, 0.78],      # ~4000 K neutral
                     [0.90, 0.95, 1.00],      # ~5000 K cool white offices
                     [0.72, 0.84, 1.00]],     # ~6500 K blue-white fluorescent
                    np.float32)


def temp(t):
    t = np.clip(np.asarray(t, np.float32), 0, 1)
    return np.stack([np.interp(t, TEMP_T, TEMP_RGB[:, c]) for c in range(3)], -1).astype(np.float32)


# each facade texture gets a character, so neighbouring buildings differ: (share, window colour
# temperature, its spread, lit share, lit by whole floors, floodlight temperature, floodlight strength)
MOODS = [
    (0.30, 0.20, 0.08, 0.45, False, 0.05, 1.00),   # homes, pubs, restaurants: deep amber
    (0.22, 0.38, 0.08, 0.50, False, 0.25, 0.95),   # warm white
    (0.18, 0.80, 0.08, 0.65, True,  0.50, 0.75),   # offices: cool white, lit floor by floor
    (0.12, 0.95, 0.05, 0.60, True,  0.75, 0.65),   # glassy offices: blue-white
    (0.18, 0.50, 0.30, 0.50, False, 0.15, 0.90),   # mixed: every window its own
]


def mood(seed):
    r = np.random.default_rng(seed * 7919 + 17).random()
    for m in MOODS:
        if r < m[0]:
            return m
        r -= m[0]
    return MOODS[-1]


def flood(rgb, high, m):
    """The facade lit by street lamps and floodlights: its own texture (half desaturated, so the
    light colours it), dimmer the higher up the building the texture sits."""
    L = 0.3 * rgb[..., 0] + 0.59 * rgb[..., 1] + 0.11 * rgb[..., 2]
    k = (0.42 - 0.24 * min(max(high, 0.0), 1.0)) * m[6]
    return (0.5 * rgb + 0.5 * L[..., None]) * temp(m[5]) * k


def glow(rgb, seed, high=0.5):
    m = mood(seed)
    base = flood(rgb, high, m)
    win = windows(rgb, seed, m)
    return base if win is None else np.maximum(base, win)


def windows(rgb, seed, m):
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
    mk = (L < thr) & (b >= r * 0.85) & (g <= np.maximum(r, b) * 1.15)   # grey-blue glass: not brick, not foliage
    mk = box3(mk) > 0.34                             # drop single specks
    share = float(mk.mean())
    if share < 0.02 or share > 0.7:                  # no windows found, or noise all over
        return None
    _, t0, spread, lit_share, floors, _, _ = m
    B = int(max(4, min(h, w) // 12))                 # roughly one window per block
    rng = np.random.default_rng(seed)
    gy, gx = (h + B - 1) // B, (w + B - 1) // B
    if floors:                                       # offices: whole floors on or off, a few gaps
        lit = (rng.random((gy, 1)) < lit_share) & (rng.random((gy, gx)) < 0.88)
        t = t0 + spread * rng.standard_normal((gy, 1)) + 0.03 * rng.standard_normal((gy, gx))
    else:
        lit = rng.random((gy, gx)) < lit_share
        t = t0 + spread * rng.standard_normal((gy, gx))
    bright = 0.8 + 0.4 * rng.random((gy, gx))        # some rooms brighter than others
    col = temp(t) * bright[..., None]
    lit = np.repeat(np.repeat(lit, B, 0), B, 1)[:h, :w]
    col = np.repeat(np.repeat(col, B, 0), B, 1)[:h, :w]
    k = (0.45 + 0.25 * np.clip((thr - L) / np.maximum(thr, 1e-3), 0, 1)) * box3(mk & lit)
    return col * k[..., None]


def feature(rgb, tint, mode):
    """Floodlit landmark (the London Eye): the whole texture glows in one colour. "bright" lights only
    the pale parts (white steel, not the red band); "all" lights everything (glass capsules)."""
    L = 0.3 * rgb[..., 0] + 0.59 * rgb[..., 1] + 0.11 * rgb[..., 2]
    tint = np.array(tint, np.float32)
    if mode == "flood":                              # stone floodlit in the tint: the texture shows through
        return (0.5 * rgb + 0.5 * L[..., None]) * tint * 1.1
    if mode == "clock":                              # Big Ben's clock stage: floodlit, the dial lit from within
        out = (0.5 * rgb + 0.5 * L[..., None]) * tint * 1.1
        h, w = L.shape
        yy, xx = np.mgrid[0:h, 0:w]
        dial = (yy < 0.42 * h) & (xx > 0.15 * w) & (xx < 0.85 * w) & (L > 0.5)   # rows bottom-up
        out[dial] = np.array([1.0, 0.93, 0.74], np.float32) * (0.75 + 0.25 * L[dial, None])
        return out
    k = np.clip((L - 0.45) / 0.35, 0, 1) if mode == "bright" else 0.55 + 0.45 * L
    return tint * k[..., None]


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
        rects = [[0, 0, W, H, j.get("seed", 1), j.get("high", 0.5)]]
    else:
        rects = j["rects"]
    sx = rgb.shape[1] / j["size"][0] if j.get("size") else 1.0      # atlas painted at another resolution
    sy = rgb.shape[0] / j["size"][1] if j.get("size") else 1.0
    for x, y, w, h, seed, *hi in rects:
        x, y, w, h = int(x * sx), int(y * sy), int(w * sx), int(h * sy)
        part = rgb[y:y + h, x:x + w]
        if part.size == 0:
            continue
        if len(hi) >= 3:                             # a floodlit landmark inside an atlas page
            out[y:y + h, x:x + w] = feature(part, hi[1], hi[2])
        else:
            out[y:y + h, x:x + w] = glow(part, int(seed), hi[0] if hi else 0.5)
        lit_rects += 1
    save_png(j["out"], out)
    done += 1
print("GLOW_OK", done, lit_rects)
