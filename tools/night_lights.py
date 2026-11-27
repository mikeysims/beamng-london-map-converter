"""Night lighting for the level: lights that BeamNG switches on at dusk and off at dawn.

BeamNG's environment code enables every light with the dynamic field nightLight = "1" at night
(and disables it by day), so these cost nothing in daylight. Placed from:
  - the game's own props (chunk metas list tall thin props as "poles"): Belisha beacons get an
    orange glow, traffic lights a dim red one at the signal head, lamp posts a lamp;
  - the AI road network: street lamps every 40-55 m, alternating sides, where no prop lamp is near;
  - the street map (build/roads_map.png): a warm glow wherever a building frontage faces the
    street, for lit shop windows.
Plain Python only.
"""
import os, math, zlib, struct

# Props identified from renders of the rip (texture -> what it is):
BEACON_MATS = {"gw_teg_3696_0"}                        # Belisha beacon: black pole, amber globe (3 m)
SIGNAL_MATS = {"gw_teg_19002_0"}                       # traffic signal pole with its lights (about 4 m)
LAMP_MATS = {"gw_teg_16180_0", "gw_teg_3691_0"}        # street lamp posts (6-8 m; 16180 also covers bollards)

STREET_GAP = {"main": 45.0, "street": 50.0, "side": 65.0}
SHOP_GAP = 32.0
SIGNAL_GAP = 12.0       # one red glow per cluster of signal poles
DOWN = [1, 0, 0, 0, -8.74e-08, -1, 0, 1, -8.74e-08]    # spotlight pointing straight down


def _spot(pos, color, rng, bright, inner=70, outer=140):
    return {"class": "SpotLight", "position": pos, "color": color + [1], "range": rng, "brightness": bright,
            "intensity": 9000, "innerAngle": inner, "outerAngle": outer, "castShadows": False,
            "attenuationRatio": [1, 0, 0], "isEnabled": False, "nightLight": "1", "rotationMatrix": DOWN}


def _point(pos, color, radius, bright, intensity=20000):
    return {"class": "PointLight", "position": pos, "color": color + [1], "radius": radius, "brightness": bright,
            "intensity": intensity, "castShadows": False, "attenuationRatio": [1, 0, 0], "isEnabled": False,
            "nightLight": "1"}


class _Grid:
    """Spacing check: is there already a light within r metres?"""
    def __init__(self, cell=20.0):
        self.c, self.g = cell, {}

    def near(self, x, y, r):
        cx, cy = int(x // self.c), int(y // self.c)
        k = int(r // self.c) + 1
        for gx in range(cx - k, cx + k + 1):
            for gy in range(cy - k, cy + k + 1):
                for (px, py) in self.g.get((gx, gy), ()):
                    if (px - x) ** 2 + (py - y) ** 2 < r * r:
                        return True
        return False

    def add(self, x, y):
        self.g.setdefault((int(x // self.c), int(y // self.c)), []).append((x, y))


class _Map:
    """The 1 m street map make_roads.py writes (8-bit RGB, filter 0 on every row)."""
    def __init__(self, path, grid):
        self.ok = False
        if not grid or not os.path.exists(path):
            return
        data = open(path, "rb").read()
        pos, idat, w = 8, [], None
        while pos < len(data):
            ln, = struct.unpack(">I", data[pos:pos + 4]); typ = data[pos + 4:pos + 8]
            body = data[pos + 8:pos + 8 + ln]
            if typ == b"IHDR":
                w, h = struct.unpack(">II", body[:8])
            elif typ == b"IDAT":
                idat.append(body)
            pos += 12 + ln
        self.px = zlib.decompress(b"".join(idat))
        self.w, self.h, self.g = w, h, grid
        self.ok = len(self.px) == h * (1 + 3 * w)

    def kind(self, x, y):
        g = self.g
        cx = int((x - g["x0"]) / g["res"]); cy = g["h"] - 1 - int((y - g["y0"]) / g["res"])
        if not (0 <= cx < self.w and 0 <= cy < self.h):
            return "out"
        i = cy * (1 + 3 * self.w) + 1 + 3 * cx
        r, gg, b = self.px[i], self.px[i + 1], self.px[i + 2]
        if (r, gg, b) == (52, 55, 62):
            return "road"
        if (r, gg, b) == (112, 115, 120):
            return "pavement"
        if 70 <= r <= 131 and 66 <= gg <= 122 and 62 <= b <= 108:
            return "building"
        return "open"


def _walk(nodes, gap, first):
    """Points every `gap` metres along a polyline: (x, y, z, dx, dy, width)."""
    out, carry = [], first
    for a, b in zip(nodes[:-1], nodes[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L < 1e-6:
            continue
        dx, dy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        t = carry
        while t < L:
            f = t / L
            out.append((a[0] + dx * t, a[1] + dy * t, a[2] + (b[2] - a[2]) * f, dx, dy, a[3] + (b[3] - a[3]) * f))
            t += gap
        carry = t - L
    return out


def build(metas, roads, grid, map_png):
    """Light objects (world coordinates, before the level offset) and a count per kind."""
    lights, count = [], {"beacon": 0, "signal": 0, "lamp_prop": 0, "street": 0, "shop": 0}
    taken = _Grid()
    signals = _Grid()
    for m in metas:
        for p in m.get("poles", []):
            mats = set(p["mats"]); lo, hi = p["lo"], p["hi"]
            x, y = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
            h = hi[2] - lo[2]
            if mats & BEACON_MATS:
                lights.append(_point([x, y, hi[2] - 0.3], [1.0, 0.55, 0.12], 10, 0.8)); count["beacon"] += 1
            elif mats & SIGNAL_MATS and h > 3.0:
                if not signals.near(x, y, SIGNAL_GAP):
                    signals.add(x, y)
                    lights.append(_point([x, y, hi[2] - 0.5], [1.0, 0.18, 0.1], 8, 0.45, 12000)); count["signal"] += 1
            elif mats & LAMP_MATS and h > 4.5:
                lights.append(_spot([x, y, hi[2] - 0.4], [1.0, 0.86, 0.62], 38, 2.0, outer=160)); count["lamp_prop"] += 1
                taken.add(x, y)
    # street lamps along the roads, alternating sides, set back to the kerb
    side = 1
    for r in roads:
        gap = STREET_GAP.get(r.get("cls"))
        if not gap or len(r["nodes"]) < 2:
            continue
        for (x, y, z, dx, dy, w) in _walk(r["nodes"], gap, gap / 2):
            off = w / 2 + 1.2
            lx, ly = x - dy * off * side, y + dx * off * side
            side = -side
            if taken.near(lx, ly, gap * 0.6):
                continue
            taken.add(lx, ly)
            lights.append(_spot([round(lx, 2), round(ly, 2), round(z + 7.0, 2)], [1.0, 0.84, 0.6], 38, 2.0, outer=160))
            count["street"] += 1
    # warm glow where a building frontage faces the street (shop windows)
    mp = _Map(map_png, grid)
    if mp.ok:
        shops = _Grid()
        for r in roads:
            if r.get("cls") not in ("main", "street") or len(r["nodes"]) < 2:
                continue
            for (x, y, z, dx, dy, w) in _walk(r["nodes"], SHOP_GAP, SHOP_GAP / 3):
                for s in (1, -1):
                    nx, ny = -dy * s, dx * s
                    seen_pave = False
                    d = w / 2
                    while d < w / 2 + 12:
                        k = mp.kind(x + nx * d, y + ny * d)
                        if k == "pavement":
                            seen_pave = True
                        elif k == "building" and seen_pave:
                            bx, by = x + nx * (d - 1.0), y + ny * (d - 1.0)
                            if not shops.near(bx, by, SHOP_GAP * 0.6):
                                shops.add(bx, by)
                                lights.append(_point([round(bx, 2), round(by, 2), round(z + 2.6, 2)],
                                                     [1.0, 0.74, 0.45], 14, 0.6, 15000))
                                count["shop"] += 1
                            break
                        elif k not in ("road", "pavement"):
                            break
                        d += 0.7
    return lights, count
