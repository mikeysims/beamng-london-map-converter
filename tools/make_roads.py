"""Derive a road network (for BeamNG's minimap / AI navgraph) from the game's drivable floor.

Run with Blender's Python (needs numpy):
  blender -b --factory-startup --python tools/make_roads.py -- build/floors build/roads.json build/roads_debug.png

Steps: rasterise floor triangles at RES m/px -> close small gaps -> thin to a 1 px skeleton
(Zhang-Suen) -> trace into polylines between junctions -> prune short spurs -> simplify.
Each polyline point carries x, y, z and the local street width.
"""
import sys, os, glob, json, zlib, struct, math
import numpy as np

argv = sys.argv[sys.argv.index("--") + 1:]
FLOORS, OUT_JSON, OUT_PNG = argv[:3]
RES = 1.0          # metres per pixel
SPUR = 30.0        # remove dead-end branches shorter than this (m)
RDP_TOL = 1.5      # polyline simplification tolerance (m)
END_W = 6.0        # width at road ends (identical everywhere so junctions merge cleanly)

tris = np.concatenate([np.load(f).reshape(-1, 3, 3) for f in sorted(glob.glob(os.path.join(FLOORS, "*.npy")))])
# only roughly horizontal floor (no steep ramps' side faces etc.)
cr = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
nz = np.abs(cr[:, 2]) / np.maximum(np.linalg.norm(cr, axis=1), 1e-9)
tris = tris[nz > 0.85]
print("floor triangles", len(tris))

x0, y0 = tris[:, :, 0].min() - 10, tris[:, :, 1].min() - 10
x1, y1 = tris[:, :, 0].max() + 10, tris[:, :, 1].max() + 10
W, H = int((x1 - x0) / RES) + 1, int((y1 - y0) / RES) + 1
mask = np.zeros((H, W), bool)
zmap = np.full((H, W), -1e9, np.float32)

# ---------------------------------------------------------------- rasterise (pixel centres)
P = (tris[:, :, :2] - [x0, y0]) / RES - 0.5
for t, (a, b, c) in enumerate(P):
    lo = np.floor(np.minimum(np.minimum(a, b), c)).astype(int)
    hi = np.ceil(np.maximum(np.maximum(a, b), c)).astype(int)
    xs = np.arange(max(lo[0], 0), min(hi[0], W - 1) + 1)
    ys = np.arange(max(lo[1], 0), min(hi[1], H - 1) + 1)
    if len(xs) == 0 or len(ys) == 0:
        continue
    gx, gy = np.meshgrid(xs, ys)
    d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(d) < 1e-9:
        continue
    l1 = ((b[1] - c[1]) * (gx - c[0]) + (c[0] - b[0]) * (gy - c[1])) / d
    l2 = ((c[1] - a[1]) * (gx - c[0]) + (a[0] - c[0]) * (gy - c[1])) / d
    l3 = 1 - l1 - l2
    ins = (l1 >= -0.05) & (l2 >= -0.05) & (l3 >= -0.05)
    if not ins.any():
        continue
    z = l1 * tris[t, 0, 2] + l2 * tris[t, 1, 2] + l3 * tris[t, 2, 2]
    yy, xx = gy[ins], gx[ins]
    mask[yy, xx] = True
    zmap[yy, xx] = np.maximum(zmap[yy, xx], z[ins])
print("raster", W, H, "floor px", int(mask.sum()))


def shift(a, dy, dx):
    out = np.zeros_like(a)
    ys = slice(max(dy, 0), H + min(dy, 0)); yd = slice(max(-dy, 0), H + min(-dy, 0))
    xs = slice(max(dx, 0), W + min(dx, 0)); xd = slice(max(-dx, 0), W + min(-dx, 0))
    out[ys, xs] = a[yd, xd]
    return out


def dilate(a, n=1):
    for _ in range(n):
        a = a | shift(a, 1, 0) | shift(a, -1, 0) | shift(a, 0, 1) | shift(a, 0, -1)
    return a


def erode(a, n=1):
    for _ in range(n):
        a = a & shift(a, 1, 0) & shift(a, -1, 0) & shift(a, 0, 1) & shift(a, 0, -1)
    return a


# ---------------------------------------------------------------- carriageway only
# The floor includes pavements and plazas. Kerbs are height steps between neighbouring cells.
# The low side of a kerb is the gutter; propagate gutter heights across the floor and keep only
# cells within a few cm of the local gutter level (the roadway). Pavements/plazas sit a kerb higher.
KERB_LO, KERB_HI = 0.07, 0.45
GUTTER_REACH = 30          # cells; beyond this from any kerb a cell is kept as road
floor = mask.copy()
zc = np.where(floor, zmap, np.nan).astype(np.float32)


def shiftf(a, dy, dx):
    out = np.full_like(a, np.nan)
    ys = slice(max(dy, 0), H + min(dy, 0)); yd = slice(max(-dy, 0), H + min(-dy, 0))
    xs = slice(max(dx, 0), W + min(dx, 0)); xd = slice(max(-dx, 0), W + min(-dx, 0))
    out[ys, xs] = a[yd, xd]
    return out


gut = np.full((H, W), np.nan, np.float32)
steps = []
for dy, dx in ((0, 1), (1, 0), (0, -1), (-1, 0)):
    d = shiftf(zc, dy, dx) - zc
    low = floor & (d > KERB_LO) & (d < KERB_HI)
    gut[low] = zc[low]
    steps.append(d[low])
steps = np.concatenate(steps)
kh = np.percentile(steps, [10, 50, 90])
TOL = float(np.clip(kh[0] * 0.6, 0.04, 0.09))
print("kerb height p10/p50/p90", np.round(kh, 3), "tolerance", round(TOL, 3))

ref = gut.copy()
for _ in range(GUTTER_REACH):
    miss = np.isnan(ref) & floor
    if not miss.any():
        break
    for dy, dx in ((0, 1), (1, 0), (0, -1), (-1, 0)):
        nb = shiftf(ref, dy, dx)
        f = miss & np.isnan(ref) & ~np.isnan(nb)
        ref[f] = nb[f]
road = floor & (np.isnan(ref) | (zc <= ref + TOL))
print("road px", int(road.sum()), "of floor", int(floor.sum()))
mask = erode(dilate(road, 2), 2) & floor   # close cracks between floor pieces / across junction joints
mask = dilate(erode(mask, 1), 1)           # drop 1-cell slivers along kerbs

# fill z for closed pixels from neighbours
for _ in range(3):
    hole = mask & (zmap < -1e8)
    if not hole.any():
        break
    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nb = shift(zmap, dy, dx)
        zmap = np.where(hole & (nb > -1e8), nb, zmap)

# distance-to-edge (in px, 4-connected) for street width
dist = np.zeros((H, W), np.float32)
cur = mask.copy()
for i in range(1, 40):
    dist[cur] = i
    cur = erode(cur)
    if not cur.any():
        break

# ---------------------------------------------------------------- Zhang-Suen thinning
sk = mask.copy()
it = 0
while True:
    changed = False
    for step in (0, 1):
        p2, p3, p4 = shift(sk, 1, 0), shift(sk, 1, -1), shift(sk, 0, -1)
        p5, p6, p7 = shift(sk, -1, -1), shift(sk, -1, 0), shift(sk, -1, 1)
        p8, p9 = shift(sk, 0, 1), shift(sk, 1, 1)
        nbrs = [p2, p3, p4, p5, p6, p7, p8, p9]
        B = sum(n.astype(np.uint8) for n in nbrs)
        seq = nbrs + [p2]
        A = sum(((~seq[i]) & seq[i + 1]).astype(np.uint8) for i in range(8))
        if step == 0:
            c = ~(p2 & p4 & p6) & ~(p4 & p6 & p8)
        else:
            c = ~(p2 & p4 & p8) & ~(p2 & p6 & p8)
        rm = sk & (B >= 2) & (B <= 6) & (A == 1) & c
        if rm.any():
            sk &= ~rm
            changed = True
    it += 1
    if not changed:
        break
print("thinning iterations", it, "skeleton px", int(sk.sum()))

# ---------------------------------------------------------------- trace graph
pts = set(zip(*np.nonzero(sk)))
OFF = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


def nbs(p):
    return [(p[0] + dy, p[1] + dx) for dy, dx in OFF if (p[0] + dy, p[1] + dx) in pts]


deg = {p: len(nbs(p)) for p in pts}
junc = {p for p, d in deg.items() if d >= 3}
# cluster adjacent junction pixels into one node
cluster = {}
cid = 0
for p in junc:
    if p in cluster:
        continue
    stack = [p]; cluster[p] = cid
    while stack:
        q = stack.pop()
        for r in nbs(q):
            if r in junc and r not in cluster:
                cluster[r] = cid; stack.append(r)
    cid += 1
centre = {}
for p, c in cluster.items():
    centre.setdefault(c, []).append(p)
centre = {c: tuple(np.mean(v, axis=0)) for c, v in centre.items()}


def node_key(p):
    if p in cluster:
        return ("j", cluster[p])
    return ("e", p) if deg[p] <= 1 else None


edges = []
seen = set()
for start in list(junc) + [p for p, d in deg.items() if d <= 1]:
    for q in nbs(start):
        if q in junc and node_key(q) == node_key(start):
            continue
        if (start, q) in seen:
            continue
        path = [start, q]
        prev, cur_p = start, q
        seen.add((start, q))
        while node_key(cur_p) is None:
            nxt = [r for r in nbs(cur_p) if r != prev and r not in path[-3:]]
            if not nxt:
                break
            prev, cur_p = cur_p, nxt[0]
            path.append(cur_p)
            if len(path) > 200000:
                break
        seen.add((path[-1], path[-2]))
        a, b = node_key(path[0]), node_key(path[-1])
        if a is None or b is None or (a == b and len(path) < 5):
            continue
        edges.append([a, b, path])
print("raw edges", len(edges))

# prune short dead-end spurs (repeat: removing one can expose another)
for _ in range(4):
    cnt = {}
    for a, b, _p in edges:
        cnt[a] = cnt.get(a, 0) + 1; cnt[b] = cnt.get(b, 0) + 1
    keep = []
    for e in edges:
        a, b, p = e
        dead = (a[0] == "e" and cnt[a] == 1) or (b[0] == "e" and cnt[b] == 1)
        if dead and len(p) * RES < SPUR and not (cnt.get(a, 0) == 1 and cnt.get(b, 0) == 1 and len(p) * RES > 8):
            continue
        keep.append(e)
    if len(keep) == len(edges):
        break
    edges = keep
print("edges after pruning", len(edges))

# ---------------------------------------------------------------- traffic islands
# A kerbed island splits the carriageway, so the skeleton goes round both sides of it: a little
# loop that BeamNG treats like a roundabout (U-turns, a wrong-looking minimap). Collapse them:
#  1. junctions joined by a very short link merge into one (clusters at island corners);
#  2. two short roads between the same two junctions become one, down the middle;
#  3. short loops back to the same junction are dropped.
ISLAND_LINK = 15.0      # m
ISLAND_PAIR = 150.0     # m, longest road pair treated as going round an island
ISLAND_GAP = 30.0       # m, widest island


def plen(p):
    a = np.asarray(p, np.float64)
    return float(np.sum(np.linalg.norm(np.diff(a, axis=0), axis=1))) * RES if len(a) > 1 else 0.0


parent = {}
spread = {}        # group root -> [min row, min col, max row, max col] of its junction centres
def find(n):
    while parent.get(n, n) != n:
        parent[n] = parent.get(parent[n], parent[n]); n = parent[n]
    return n
def box(n):
    c = centre[n[1]]
    return spread.get(n, [c[0], c[1], c[0], c[1]])
for a, b, p in sorted(((a, b, p) for a, b, p in edges), key=lambda e: plen(e[2])):
    if a[0] == "j" and b[0] == "j" and a != b and plen(p) < ISLAND_LINK:
        ra, rb = find(a), find(b)
        if ra == rb:
            continue
        ba, bb_ = box(ra), box(rb)
        m = [min(ba[0], bb_[0]), min(ba[1], bb_[1]), max(ba[2], bb_[2]), max(ba[3], bb_[3])]
        if max(m[2] - m[0], m[3] - m[1]) * RES > ISLAND_LINK * 1.5:
            continue       # would chain junctions far apart into one: keep them separate
        parent[rb] = ra
        spread[ra] = m
groups = {}
for n in list(parent):
    groups.setdefault(find(n), set()).add(n)
for r, ms in groups.items():
    ms.add(r)
    centre[r[1]] = tuple(np.mean([centre[m[1]] for m in ms], axis=0))
edges = [[find(a), find(b), p] for a, b, p in edges]
edges = [e for e in edges if not (e[0] == e[1] and plen(e[2]) < ISLAND_LINK)]
merged_links = sum(len(ms) - 1 for ms in groups.values())


def resample(p, n):
    a = np.asarray(p, np.float64)
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(a, axis=0), axis=1))])
    t = np.linspace(0, s[-1], n)
    return np.stack([np.interp(t, s, a[:, 0]), np.interp(t, s, a[:, 1])], 1)


pairs_merged = loops_dropped = 0
for _ in range(10):
    by = {}
    for k, (a, b, p) in enumerate(edges):
        if a != b:
            by.setdefault(frozenset((a, b)), []).append(k)
    gone, changed = set(), False
    for key_, ks in by.items():
        ks = [k for k in ks if plen(edges[k][2]) < ISLAND_PAIR]
        if len(ks) < 2:
            continue
        k1, k2 = ks[:2]
        a, b, p1 = edges[k1]
        p2 = edges[k2][2] if edges[k2][0] == a else edges[k2][2][::-1]
        n = max(len(p1), len(p2), 2)
        r1, r2 = resample(p1, n), resample(p2, n)
        if np.max(np.linalg.norm(r1 - r2, axis=1)) * RES > ISLAND_GAP:
            continue
        edges[k1] = [a, b, [tuple(v) for v in (r1 + r2) / 2]]
        gone.add(k2); changed = True; pairs_merged += 1
    edges = [e for k, e in enumerate(edges) if k not in gone]
    if not changed:
        break
n0 = len(edges)
edges = [e for e in edges if not (e[0] == e[1] and plen(e[2]) < 80)]
loops_dropped = n0 - len(edges)
print("islands: junctions merged", merged_links, "road pairs merged", pairs_merged, "loops dropped", loops_dropped)

# Pruned spurs leave junctions with only two roads: join those roads into one, so each street is
# a single long road (fewer pieces to edit, and smoother AI paths).
for _ in range(200):
    inc = {}
    for k, (a, b, _p) in enumerate(edges):
        inc.setdefault(a, []).append(k)
        inc.setdefault(b, []).append(k)
    used, merged = set(), False
    for n, ks in inc.items():
        if len(ks) != 2 or ks[0] == ks[1] or ks[0] in used or ks[1] in used:
            continue
        e1, e2 = edges[ks[0]], edges[ks[1]]
        p1, s1 = (e1[2], e1[0]) if e1[1] == n else (e1[2][::-1], e1[1])
        p2, t2 = (e2[2], e2[1]) if e2[0] == n else (e2[2][::-1], e2[0])
        if s1 == n or t2 == n:
            continue
        edges[ks[0]] = [s1, t2, p1 + p2[1:]]
        edges[ks[1]] = None
        used.update(ks)
        merged = True
    edges = [e for e in edges if e]
    if not merged:
        break
print("edges after joining", len(edges))


def rdp(pts_xy, tol):
    if len(pts_xy) < 3:
        return list(range(len(pts_xy)))
    a, b = pts_xy[0], pts_xy[-1]
    ab = b - a
    n = np.linalg.norm(ab)
    if n < 1e-9:
        d = np.linalg.norm(pts_xy - a, axis=1)
    else:
        v = pts_xy - a
        d = np.abs(ab[0] * v[:, 1] - ab[1] * v[:, 0]) / n
    i = int(d.argmax())
    if d[i] > tol:
        l = rdp(pts_xy[:i + 1], tol); r = rdp(pts_xy[i:], tol)
        return l[:-1] + [k + i for k in r]
    return [0, len(pts_xy) - 1]


roads = []
dense = []        # each road's full traced line in world metres, for the divided-road check below
for a, b, path in edges:
    pix = [list(p) for p in path]
    if a[0] == "j":
        pix[0] = list(centre[a[1]])
    if b[0] == "j":
        pix[-1] = list(centre[b[1]])
    arr = np.array(pix, np.float64)
    xy = np.stack([x0 + (arr[:, 1] + 0.5) * RES, y0 + (arr[:, 0] + 0.5) * RES], 1)
    keep = rdp(xy, RDP_TOL)
    nodes = []
    for k in keep:
        py, px = int(round(path[k][0])), int(round(path[k][1]))
        z = float(zmap[py, px]) if zmap[py, px] > -1e8 else None
        # carriageway width; BeamNG merges navgraph nodes closer than their radius, so keep it
        # realistic, and give every end node the same width so junction ends join exactly
        w = END_W if k in (keep[0], keep[-1]) else float(np.clip(dist[py, px] * 2 * RES, 5, 16))
        nodes.append([round(float(xy[k, 0]), 2), round(float(xy[k, 1]), 2), z, round(w, 1)])
    zs = [n[2] for n in nodes if n[2] is not None]
    if not zs:
        continue
    for n in nodes:
        if n[2] is None:
            n[2] = zs[0]
        n[2] = round(n[2] + 0.05, 2)
    length = float(np.sum(np.linalg.norm(np.diff(xy, axis=0), axis=1)))
    # median carriageway width along the whole traced path (not just the kept nodes): the road
    # editor and build_level.py pick the road's priority and speed from it
    pw = [dist[int(round(p[0])), int(round(p[1]))] * 2 * RES for p in path[len(path) // 8: len(path) - len(path) // 8 or None]]
    roads.append({"nodes": nodes, "length": round(length, 1), "width": round(float(np.median(pw)) if pw else 6.0, 1),
                  "dead_end": a[0] == "e" or b[0] == "e"})
    dense.append(xy)

# ---------------------------------------------------------------- divided roads
# A road with a central reservation is traced as two lines, one per carriageway. Make each one-way
# and point it so traffic keeps left (the opposite carriageway on the driver's right), so the AI
# doesn't drive head-on or across the kerb. A line counts as a carriageway of a divided road when,
# for most of its length, another line runs alongside it 4-28 m away in the same direction.
DIV_MIN, DIV_MAX, DIV_SHARE, STEP = 4.0, 28.0, 0.6, 4.0
samp = []          # (road, x, y, dx, dy)
for ri, xy in enumerate(dense):
    if roads[ri]["length"] < 30:
        continue
    pts = resample(xy, max(2, int(roads[ri]["length"] / STEP) + 1))
    d = np.gradient(pts, axis=0)
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
    for (x, y), (dx, dy) in zip(pts[1:-1], d[1:-1]):   # skip the ends (junction approaches)
        samp.append((ri, x, y, dx, dy))
cellsz = DIV_MAX
gridc = {}
for k, (ri, x, y, dx, dy) in enumerate(samp):
    gridc.setdefault((int(x // cellsz), int(y // cellsz)), []).append(k)
votes = {}         # road -> [samples, matched, partner on right, partner on left]
for k, (ri, x, y, dx, dy) in enumerate(samp):
    v = votes.setdefault(ri, [0, 0, 0, 0]); v[0] += 1
    cx, cy = int(x // cellsz), int(y // cellsz)
    best = None
    for gx in (cx - 1, cx, cx + 1):
        for gy in (cy - 1, cy, cy + 1):
            for j in gridc.get((gx, gy), ()):
                rj, qx, qy, ex, ey = samp[j]
                if rj == ri:
                    continue
                ox, oy = qx - x, qy - y
                dd = math.hypot(ox, oy)
                if not (DIV_MIN <= dd <= DIV_MAX) or abs(dx * ex + dy * ey) < 0.9 or abs(ox * dx + oy * dy) > 0.35 * dd:
                    continue
                mx, my = int(((x + qx) / 2 - x0) / RES), int(((y + qy) / 2 - y0) / RES)
                if 0 <= my < H and 0 <= mx < W and road[my, mx]:
                    continue          # carriageway between them: one wide road, not two
                if best is None or dd < best[0]:
                    best = (dd, ox * dy - oy * dx)    # > 0: partner on the right of travel
    if best:
        v[1] += 1
        v[2 if best[1] > 0 else 3] += 1
divided = 0
for ri, (n, m, right, left) in votes.items():
    if n >= 4 and m >= DIV_SHARE * n:
        r = roads[ri]
        r["one_way"] = True
        if left > right:          # opposite carriageway on the left: we're facing the wrong way
            r["nodes"].reverse()
        divided += 1
print("divided-road carriageways made one-way", divided)

# A reservation too low for the kerb test leaves the carriageways joined, so the road is traced as
# ONE line down the reservation and the AI drives along its kerb. Spot those (the line's centre is
# off the carriageway while carriageway lies either side of it) and replace the line with two
# one-way lines, one per carriageway, keeping left. Their ends stay on the junctions.
ONEWAY_W = 7.5          # widest one-way carriageway the AI is given (two lanes)


def is_road(x, y):
    px, py = int((x - x0) / RES), int((y - y0) / RES)
    return 0 <= py < H and 0 <= px < W and bool(road[py, px])


def median_offset(xy, length):
    """(offset to each carriageway centre, carriageway width) if this line runs down a reservation."""
    pts = resample(xy, max(2, int(length / STEP) + 1))
    d = np.gradient(pts, axis=0)
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
    hits, total = [], 0
    for (x, y), (dx, dy) in list(zip(pts, d))[2:-2]:
        total += 1
        if is_road(x, y):
            continue
        nx, ny = -dy, dx
        for o in np.arange(1.0, 10.01, 0.5):
            if is_road(x + nx * o, y + ny * o) and is_road(x - nx * o, y - ny * o):
                far = o
                while far < o + 12 and is_road(x + nx * far, y + ny * far):
                    far += 0.5
                hits.append((o, far - o))
                break
    if total >= 5 and len(hits) >= 0.5 * total:
        a = np.median([h[0] for h in hits]); cw = np.median([h[1] for h in hits])
        return float(a + cw / 2), float(cw)
    return None


def split_dual(r, off, cw):
    """Two one-way copies of road r, off metres either side, travelling on the left."""
    ns = [list(n) for n in r["nodes"]]
    xy = np.array([[n[0], n[1]] for n in ns], np.float64)
    seg = np.linalg.norm(np.diff(xy, axis=0), axis=1)
    # short taper at each end: add a point 12 m in, so the lines leave the junction promptly
    for end in (0, 1):
        if seg.sum() > 30:
            i, j = (0, 1) if end == 0 else (len(ns) - 1, len(ns) - 2)
            L = float(np.linalg.norm(xy[j] - xy[i]))
            if L > 18:
                t = 12.0 / L
                p = [ns[i][k] + (ns[j][k] - ns[i][k]) * t for k in range(3)] + [ns[j][3]]
                ns.insert(1 if end == 0 else len(ns) - 1, p)
                xy = np.array([[n[0], n[1]] for n in ns], np.float64)
    w = float(np.clip(cw, 4.0, ONEWAY_W))
    out = []
    for side in (1, -1):
        q = []
        for i, n in enumerate(ns):
            if i in (0, len(ns) - 1):
                q.append(list(n)); continue
            a, b = xy[i] - xy[i - 1], xy[i + 1] - xy[i]
            a /= max(np.linalg.norm(a), 1e-9); b /= max(np.linalg.norm(b), 1e-9)
            t = a + b; t /= max(np.linalg.norm(t), 1e-9)
            nl = np.array([-t[1], t[0]])
            m = off / max(0.5, float(nl @ np.array([-a[1], a[0]])))   # keep the gap through bends
            q.append([round(n[0] + side * nl[0] * m, 2), round(n[1] + side * nl[1] * m, 2), n[2], round(w, 1)])
        if side == -1:
            q.reverse()          # the right-hand line runs the other way
        out.append(dict(r, nodes=q, one_way=True, width=round(w, 1)))
    return out


split_n = 0
new_roads = []
for ri, r in enumerate(roads):
    if not r.get("one_way") and r["length"] >= 40:
        m = median_offset(dense[ri], r["length"])
        if m:
            new_roads += split_dual(r, *m)
            split_n += 1
            continue
    if r.get("one_way"):
        for n in r["nodes"][1:-1]:
            n[3] = min(n[3], ONEWAY_W)
    new_roads.append(r)
roads = new_roads
print("single-line roads down a reservation split into two carriageways", split_n)

json.dump({"res": RES, "roads": roads,
           "grid": {"x0": float(x0), "y0": float(y0), "res": RES, "w": W, "h": H}}, open(OUT_JSON, "w"))
print("roads", len(roads), "total km", round(sum(r["length"] for r in roads) / 1000, 1))

# ---------------------------------------------------------------- road editor background + heights
# <out>_map.png: a 1 m/px street map, north up: carriageway, pavements/plazas, and buildings from the
# occupancy grids, shaded by height. <out>_height.bin: int16 decimetres of the floor height per 1 m
# cell (row 0 = y0, -32768 = no floor), so the editor can give new or moved road points a height.
def write_png(path, img):
    h, w = img.shape[:2]
    raw = b"".join(b"\x00" + img[i].tobytes() for i in range(h))
    def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    open(path, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                          + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


base = os.path.splitext(OUT_JSON)[0]
bg = np.zeros((H, W, 3), np.uint8)
bg[:] = (24, 30, 40)
occ_files = sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(FLOORS)), "occupancy", "*.npy")))
if occ_files:
    occ = np.concatenate([np.load(f) for f in occ_files]).reshape(-1, 4)
    OC = 5.0
    tall = np.zeros((H, W), np.float32)
    for cx, cy, z0_, z1_ in occ.tolist():
        if z1_ - z0_ < 3:
            continue
        px0 = int((cx * OC - x0) / RES); py0 = int((cy * OC - y0) / RES)
        sl = (slice(max(py0, 0), max(min(py0 + int(OC / RES), H), 0)), slice(max(px0, 0), max(min(px0 + int(OC / RES), W), 0)))
        tall[sl] = np.maximum(tall[sl], z1_ - z0_)
    b = tall > 0
    shade = np.clip(tall / 40.0, 0, 1)[..., None]
    bg[b] = (np.array([70, 66, 62]) + shade[b] * np.array([60, 55, 45])).astype(np.uint8)
bg[floor] = (112, 115, 120)
bg[road] = (52, 55, 62)
write_png(base + "_map.png", bg[::-1])
hz = np.where(floor & (zmap > -1e8), np.clip(np.round(zmap * 10), -32000, 32000), -32768).astype("<i2")
hz.tofile(base + "_height.bin")
print("editor map", W, H)

# ---------------------------------------------------------------- debug image (2 m/px, north up)
S = 2
img = np.zeros(mask[::S, ::S].shape + (3,), np.uint8)
img[mask[::S, ::S]] = (70, 70, 80)
for r in roads:
    n = np.array([[p[0], p[1]] for p in r["nodes"]])
    for (ax, ay), (bx, by) in zip(n[:-1], n[1:]):
        steps = int(max(abs(bx - ax), abs(by - ay)) / S) + 1
        for t in np.linspace(0, 1, steps + 1):
            px = int((ax + (bx - ax) * t - x0) / RES / S); py = int((ay + (by - ay) * t - y0) / RES / S)
            if 0 <= py < img.shape[0] and 0 <= px < img.shape[1]:
                img[py, px] = (240, 80, 60)
img = img[::-1]  # north up
h, w = img.shape[:2]
raw = b"".join(b"\x00" + img[i].tobytes() for i in range(h))
def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
open(OUT_PNG, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                          + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
print("ROADS_OK")
