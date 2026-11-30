"""Bus routes for BeamNG's bus mode (freeroam "Bus Route" missions), from tools/bus_routes.json.

Each route in bus_routes.json lists
  id, name, colour       route number (e.g. "15"), display name, line colour on the minimap
  via                    [x, y] points (world coordinates, like the road editor) the bus drives
                         through, in order; the path between them follows the AI road network,
                         keeping to one-way streets and the right carriageway of divided roads
  stops                  [{"name": ..., "at": [x, y]}, ...] in order. Each stop snaps onto the
                         route at the nearest point and moves to the kerb lane (left-hand traffic).
                         Leave out "stops" to get one every `spacing` metres instead.
  return_via, return_stops   the same for the return trip, when it takes other streets (one-way
                         streets); by default it runs back along `via` and `stops` reversed
  disabled               true leaves the route out
  directions             names shown on the bus for the outbound and return trips (optional)
  vehicle                {"model", "config"} (optional; the file's default otherwise)

Every route runs both ways: variant "a" outbound along `via`, variant "b" back along the same
points reversed, stopping at the same stops on the other side of the road.

BeamNG side (same as its own levels, e.g. west_coast_usa):
  levels/<level>/buslines/<level>.buslines.json   routes: tasklist of stop trigger names, spawn
  levels/<level>/scenarios/bus/*.json             the bus scenario template busMode missions need
  main/MissionGroup/BusStops                      a BeamNGTrigger (type "busstop") per stop

Run it on its own to check the routes without building the level:
  python -I tools/bus_routes.py            # print the routes and stops
  python -I tools/bus_routes.py --preview  # also draw build/bus_routes.png over the road map
Plain Python only, no numpy.
"""
import os, sys, json, math, heapq, zlib, struct

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "tools", "bus_routes.json")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import ai_roads

# how much the router dislikes each road class (1 = main road); buses stick to main roads
CLASS_COST = {"main": 1.0, "street": 1.4, "side": 3.0, "alley": 8.0}
JOIN = 4.0            # road ends this close together (or to another road's point) connect
BUS_HALF = 1.3        # half a bus's width
KERB_GAP = 0.9        # bus side to kerb when stopped
TRIGGER = [6.0, 20.0, 12.0]   # stop box: across the road, along it, height (bus must fit inside)


# ------------------------------------------------------------------ road graph
def split_at_ends(roads):
    """Copies of the roads with a node added wherever another road's end touches the middle of
    a segment (a road joined onto the side of another), so those connect too, as in BeamNG."""
    cell = {}
    for ri, r in enumerate(roads):
        ns = r["nodes"]
        for i in range(len(ns) - 1):
            a, b = ns[i], ns[i + 1]
            for cx in range(int(min(a[0], b[0]) // 20) - 1, int(max(a[0], b[0]) // 20) + 2):
                for cy in range(int(min(a[1], b[1]) // 20) - 1, int(max(a[1], b[1]) // 20) + 2):
                    cell.setdefault((cx, cy), []).append((ri, i))
    extra = {}
    for rj, r in enumerate(roads):
        for e in (r["nodes"][0], r["nodes"][-1]):
            for ri, i in cell.get((int(e[0] // 20), int(e[1] // 20)), ()):
                if ri == rj:
                    continue
                a, b = roads[ri]["nodes"][i], roads[ri]["nodes"][i + 1]
                L2 = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2 or 1e-9
                t = ((e[0] - a[0]) * (b[0] - a[0]) + (e[1] - a[1]) * (b[1] - a[1])) / L2
                reach = max(JOIN, min(8.0, (a[3] if len(a) > 3 and a[3] else 8) / 2))   # within the road's width
                if 0.02 < t < 0.98 and math.hypot(a[0] + t * (b[0] - a[0]) - e[0], a[1] + t * (b[1] - a[1]) - e[1]) <= reach \
                        and abs((a[2] or 0) + t * ((b[2] or 0) - (a[2] or 0)) - (e[2] or 0)) < 3:
                    extra.setdefault((ri, i), []).append((t, [e[0], e[1], e[2], a[3] if len(a) > 3 else 8]))
    out = []
    for ri, r in enumerate(roads):
        ns = []
        for i, n in enumerate(r["nodes"]):
            ns.append(n)
            ns.extend(p for _, p in sorted(extra.get((ri, i), []), key=lambda q: q[0]))
        out.append(dict(r, nodes=ns))
    return out


class Graph:
    def __init__(self, roads):
        roads = split_at_ends(roads)
        self.pts = []          # vertex -> (x, y, z)
        self.adj = {}          # vertex -> [(vertex, cost, length, road index)]
        self.roads = roads
        ids = []               # per road, the vertex of each node
        for ri, r in enumerate(roads):
            ids.append([])
            for n in r["nodes"]:
                ids[-1].append(len(self.pts))
                self.pts.append((n[0], n[1], n[2] or 0.0))
        parent = list(range(len(self.pts)))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        cell = {}
        for v, p in enumerate(self.pts):
            cell.setdefault((int(p[0] // JOIN), int(p[1] // JOIN)), []).append(v)
        ends = {i for row in ids for i in (row[0], row[-1])}
        for v in ends:
            x, y, z = self.pts[v]
            cx, cy = int(x // JOIN), int(y // JOIN)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for u in cell.get((cx + dx, cy + dy), ()):
                        q = self.pts[u]
                        if u != v and math.hypot(q[0] - x, q[1] - y) <= JOIN and abs(q[2] - z) < 3:
                            parent[find(u)] = find(v)
        self.vid = [find(v) for v in range(len(self.pts))]
        self.vroads = {}
        for ri, row in enumerate(ids):
            for i in row:
                self.vroads.setdefault(self.vid[i], set()).add(ri)
        self.road_width = []
        for ri, r in enumerate(roads):
            ws = sorted(n[3] for n in r["nodes"] if len(n) > 3 and n[3])
            self.road_width.append(ws[len(ws) // 2] if ws else 8.0)
            c = CLASS_COST.get(r.get("cls"), 2.0)
            row = [self.vid[i] for i in ids[ri]]
            for a, b in zip(row, row[1:]):
                if a == b:
                    continue
                pa, pb = self.pts[a], self.pts[b]
                L = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
                self.adj.setdefault(a, []).append((b, L * c, L, ri))
                if not r.get("oneWay"):
                    self.adj.setdefault(b, []).append((a, L * c, L, ri))
        self.live = sorted(set(self.adj) | {e[0] for es in self.adj.values() for e in es})
        self.degree = {}
        for a, es in self.adj.items():
            for b, *_ in es:
                self.degree[a] = self.degree.get(a, 0) + 1
                self.degree[b] = self.degree.get(b, 0) + 1

    def near(self, x, y, r=45.0, k=8):
        """The nearest vertex of each road within r (so both carriageways of a divided road count)."""
        best = {}
        for v in self.live:
            d = math.hypot(self.pts[v][0] - x, self.pts[v][1] - y)
            if d <= r:
                for ri in self.vroads[v]:
                    if ri not in best or d < best[ri][0]:
                        best[ri] = (d, v)
        out = sorted(set(best.values()))[:k]
        return out or sorted((math.hypot(self.pts[v][0] - x, self.pts[v][1] - y), v) for v in self.live)[:2]

    def dijkstra(self, sources, targets):
        """sources: {vertex: start cost}; targets: {vertex: extra cost}. Best (cost, path) or None."""
        dist, prev, heap = dict(sources), {}, [(c, v) for v, c in sources.items()]
        heapq.heapify(heap)
        best = None
        while heap:
            c, v = heapq.heappop(heap)
            if c > dist.get(v, 1e18) or (best and c >= best[0]):
                continue
            if v in targets and (best is None or c + targets[v] < best[0]):
                best = (c + targets[v], v)
            for u, w, _, _ in self.adj.get(v, ()):
                if c + w < dist.get(u, 1e18):
                    dist[u], prev[u] = c + w, v
                    heapq.heappush(heap, (c + w, u))
        if best is None:
            return None
        path, v = [best[1]], best[1]
        while v in prev and v not in sources:
            v = prev[v]
            path.append(v)
        return best[0], path[::-1]

    def edge(self, a, b):
        for u, _, L, ri in self.adj.get(a, ()):
            if u == b:
                return ri
        return None


def route_path(g, via):
    """Vertices of the route through the via points, or raises ValueError."""
    SNAP = 4.0      # cost per metre a via point lies off the road
    first = {v: d * SNAP for d, v in g.near(*via[0])}
    path = None
    for i, p in enumerate(via[1:], 1):
        tgt = {v: d * SNAP for d, v in g.near(*p)}
        res = g.dijkstra(first if path is None else {path[-1]: 0.0}, tgt)
        if res is None:
            raise ValueError(f"no road path to via point {i} {p} (one-way streets or a gap in the network?)")
        path = res[1] if path is None else path + res[1][1:]
    return path


# ------------------------------------------------------------------ along the path
class Line:
    """The route as a polyline with arc lengths, the road each segment lies on, and junctions."""

    def __init__(self, g, path):
        self.g = g
        self.p = [g.pts[v] for v in path]
        self.s = [0.0]
        for a, b in zip(self.p, self.p[1:]):
            self.s.append(self.s[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        self.road = [g.edge(a, b) for a, b in zip(path, path[1:])]
        self.junction_s = [self.s[i] for i, v in enumerate(path) if g.degree.get(v, 0) > 4]
        self.length = self.s[-1]

    def at(self, s):
        """(x, y, z, heading unit vector, road index) at arc length s."""
        s = min(max(s, 0.0), self.length)
        i = 0
        while i < len(self.s) - 2 and self.s[i + 1] < s:
            i += 1
        a, b = self.p[i], self.p[i + 1]
        L = (self.s[i + 1] - self.s[i]) or 1e-6
        t = (s - self.s[i]) / L
        fx, fy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t, (fx, fy), self.road[i])

    def project(self, x, y, s_min=0.0):
        """Arc length of the nearest point to (x, y) at or after s_min, and its distance."""
        best = (1e18, None)
        for i in range(len(self.p) - 1):
            if self.s[i + 1] < s_min:
                continue
            a, b = self.p[i], self.p[i + 1]
            L2 = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2 or 1e-9
            t = max(0.0, min(1.0, ((x - a[0]) * (b[0] - a[0]) + (y - a[1]) * (b[1] - a[1])) / L2))
            s = max(self.s[i] + t * math.sqrt(L2), s_min)
            q = self.at(s)
            d = math.hypot(q[0] - x, q[1] - y)
            if d < best[0] - 1e-6:
                best = (d, s)
        return best[1], best[0]

    def clear_of_junctions(self, s, gap=22.0):
        """Slide s forward (or back near the end) so the stop isn't in a junction."""
        for _ in range(12):
            j = [js for js in self.junction_s if abs(js - s) < gap]
            if not j:
                return s
            s = max(j) + gap if max(j) + gap < self.length - 30 else min(j) - gap
        return s

    def kerb(self, s):
        """Stop point in the kerb lane on the left of the direction of travel, and heading."""
        x, y, z, (fx, fy), ri = self.at(s)
        r = self.g.roads[ri] if ri is not None else {}
        w = self.g.road_width[ri] if ri is not None else 8.0
        lane = w / 2 - BUS_HALF - KERB_GAP                    # bus side a little off the kerb
        off = max(0.0, lane) if r.get("oneWay") else max(w / 4, lane)
        lx, ly = -fy, fx                                        # left of travel
        return (x + lx * off, y + ly * off, z, (fx, fy))


# ------------------------------------------------------------------ build
def load_config(path=CONFIG):
    return json.load(open(path)) if os.path.exists(path) else {"routes": []}


def plan(roads, cfg=None, log=print):
    """Lay out every route in both directions: list of dicts with stops and spawn, world coords."""
    cfg = cfg or load_config()
    g = Graph(roads)
    spacing = cfg.get("spacing", 400)
    out = []
    for r in cfg.get("routes", []):
        if r.get("disabled") or len(r.get("via", [])) < 2:
            continue
        dirs = r.get("directions") or [r["name"].split(" - ")[-1], r["name"].split(" - ")[0]]
        back = r.get("return_stops") or ((r.get("stops") or None) and r["stops"][::-1])
        for var, via, stops, dname in (("a", r["via"], r.get("stops"), dirs[0]),
                                       ("b", r.get("return_via") or r["via"][::-1], back, dirs[1])):
            try:
                line = Line(g, route_path(g, via))
            except ValueError as e:
                log(f"bus route {r['id']}{var}: {e}; skipped")
                continue
            placed, s_prev = [], 20.0
            if stops:
                for st in stops:
                    s, d = line.project(st["at"][0], st["at"][1], s_prev)
                    if s is None or d > 60:
                        log(f"bus route {r['id']}{var}: stop '{st['name']}' is {d:.0f} m off the route; skipped")
                        continue
                    s = line.clear_of_junctions(s)
                    if placed and s - placed[-1][1] < 60:
                        log(f"bus route {r['id']}{var}: stop '{st['name']}' too close to the previous one; skipped")
                        continue
                    placed.append((st["name"], s))
                    s_prev = s + 30
            else:
                s, k = 60.0, 1
                while s < line.length - 40:
                    s2 = line.clear_of_junctions(s)
                    if placed and s2 - placed[-1][1] < spacing / 2:
                        s += 40
                        continue
                    placed.append((f"{r['name']} {k}", s2))
                    s, k = s2 + spacing, k + 1
            if len(placed) < 2:
                log(f"bus route {r['id']}{var}: fewer than two stops; skipped")
                continue
            stops_out = []
            for name, s in placed:
                x, y, z, f = line.kerb(s)
                stops_out.append({"name": name, "pos": [round(x, 2), round(y, 2), round(z, 2)], "dir": [round(f[0], 4), round(f[1], 4)], "s": round(s)})
            sx, sy, sz, sf = line.kerb(max(0.0, placed[0][1] - 35))
            out.append({"id": str(r["id"]), "variance": var, "name": f"{r['id']} {dname}" if r.get("show_number", True) else dname,
                        "direction": dname, "color": r.get("colour", r.get("color", "#d42a1e")),
                        "vehicle": r.get("vehicle") or cfg.get("vehicle") or {"model": "citybus", "config": "base"},
                        "stops": stops_out, "spawn": {"pos": [round(sx, 2), round(sy, 2), round(sz + 0.5, 2)], "dir": list(sf)},
                        "path": [(round(p[0], 1), round(p[1], 1)) for p in line.p], "length": round(line.length)})
    return out


def heading_deg(f):
    """BeamNG spawn rotAngAxisF angle about z (degrees) for a vehicle facing f; vehicles face -y,
    Torque turns clockwise seen from above (matches the spawns in west_coast_usa's buslines)."""
    return round(math.degrees(math.atan2(-f[0], -f[1])) % 360, 3)


def level_files(plans, sh, pid, level):
    """(trigger objects for main/MissionGroup/BusStops, buslines json, scenario json).
    sh shifts world coordinates into level coordinates; pid makes persistent ids."""
    objs, routes = [], []
    for p in plans:
        tasks = []
        for i, st in enumerate(p["stops"]):
            name = f"gl_bs_{p['id']}{p['variance']}_{i + 1:02d}"
            fx, fy = st["dir"]
            pos = sh(st["pos"])
            pos[2] = round(pos[2] + TRIGGER[2] / 2 - 2, 2)
            # box axes: x across the road, y along it (busdriver reads column 1 as the stop's forward)
            objs.append({"name": name, "class": "BeamNGTrigger", "persistentId": pid("bus" + name), "__parent": "BusStops",
                         "position": pos, "rotationMatrix": [fy, fx, 0, -fx, fy, 0, 0, 0, 1], "scale": TRIGGER,
                         "luaFunction": "onBeamNGTrigger", "ticking": True, "triggerColor": [0, 133, 255, 45],
                         "triggerMode": "Contains", "triggerTestType": "Bounding box", "type": "busstop",
                         "stopName": st["name"]})
            tasks.append(name)
        sp = sh(p["spawn"]["pos"])
        routes.append({"routeID": p["id"], "variance": p["variance"], "name": p["name"], "direction": p["direction"],
                       "routeColor": p["color"], "vehicle": p["vehicle"], "tasklist": tasks,
                       "spawnLocation": {"pos": {"x": sp[0], "y": sp[1], "z": sp[2]},
                                         "rotAngAxisF": {"x": 0, "y": 0, "z": 1, "w": heading_deg(p["spawn"]["dir"])}},
                       "previews": ["bus_preview.png"]})
    buslines = {"version": 1, "routes": routes}
    scenario = [{"name": "bus_london", "description": "bus_london", "authors": "Getaway London builder",
                 "introType": "none", "difficulty": "22", "date": 1700000000, "restrictToCampaign": True,
                 "uilayout": "busRouteScenario",
                 "vehicles": {"scenario_player0": {"playerUsable": True, "startFocus": True}, "*": {"playerUsable": False}},
                 "radiusMultiplierAI": 2, "extensions": ["busdriver"],
                 "busdriver": {"routeID": routes[0]["routeID"] if routes else "1", "variance": "a",
                               "enablePassengers": True, "strictStop": True},
                 "statistics": {"disableEndUI": True}}]
    return objs, buslines, scenario


def write_level(ldir, plans, sh, pid, level, preview_png=None):
    """Write buslines/ and scenarios/bus/ under the level folder; returns the BusStops objects."""
    import shutil
    for sub in ("buslines", os.path.join("scenarios", "bus")):
        d = os.path.join(ldir, sub)
        if os.path.isdir(d):
            shutil.rmtree(d)
    objs, buslines, scenario = level_files(plans, sh, pid, level)
    if not plans:
        return objs
    bdir, sdir = os.path.join(ldir, "buslines"), os.path.join(ldir, "scenarios", "bus")
    os.makedirs(bdir); os.makedirs(sdir)
    json.dump(buslines, open(os.path.join(bdir, f"{level}.buslines.json"), "w"), indent=1)
    json.dump(scenario, open(os.path.join(sdir, "bus_london.json"), "w"), indent=1)
    with open(os.path.join(sdir, "bus_london.prefab"), "w") as f:     # empty, as in BeamNG's own levels
        f.write('//--- OBJECT WRITE BEGIN ---\n$ThisPrefab = new SimGroup() {\n   canSave = "1";\n'
                '   canSaveDynamicFields = "1";\n      groupPosition = "0.000000 0.000000 0.000000";\n\n};\n'
                '//--- OBJECT WRITE END ---\n')
    if preview_png and os.path.exists(preview_png):
        shutil.copyfile(preview_png, os.path.join(bdir, "bus_preview.png"))
    return objs


# ------------------------------------------------------------------ preview picture
def _png(path, w, h, rows):
    raw = b"".join(b"\x00" + bytes(r) for r in rows)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def preview(roads, plans, path, res=3.0):
    xs = [n[0] for r in roads for n in r["nodes"]]; ys = [n[1] for r in roads for n in r["nodes"]]
    x0, y1 = min(xs) - 20, max(ys) + 20
    W, H = int((max(xs) + 20 - x0) / res), int((y1 - (min(ys) - 20)) / res)
    img = [bytearray(b"\x18\x1c\x24" * W) for _ in range(H)]

    def dot(x, y, c, r=0):
        px, py = int((x - x0) / res), int((y1 - y) / res)
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if 0 <= px + dx < W and 0 <= py + dy < H:
                    img[py + dy][3 * (px + dx):3 * (px + dx) + 3] = bytes(c)

    def seg(a, b, c, r=0):
        n = int(math.hypot(b[0] - a[0], b[1] - a[1]) / res) + 1
        for k in range(n + 1):
            dot(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n, c, r)
    for r in roads:
        c = (150, 150, 160) if r.get("cls") == "main" else (80, 84, 95)
        for a, b in zip(r["nodes"], r["nodes"][1:]):
            seg(a, b, c)
    for x in range(-3000, 5001, 500):       # 500 m grid, the world axes brighter
        for y in range(-2500, 2501, 500):
            seg((x, y), (x + 500, y), (60, 60, 70) if x and y else (110, 70, 70))
            seg((x, y), (x, y + 500), (60, 60, 70) if x and y else (110, 70, 70))
    for p in plans:
        h = p["color"].lstrip("#")
        c = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
        for a, b in zip(p["path"], p["path"][1:]):
            seg(a, b, c, 1 if p["variance"] == "a" else 0)
        for st in p["stops"]:
            dot(st["pos"][0], st["pos"][1], (255, 255, 255), 3)
            dot(st["pos"][0], st["pos"][1], c, 1)
        dot(p["spawn"]["pos"][0], p["spawn"]["pos"][1], (255, 230, 0), 4)
    _png(path, W, H, img)


if __name__ == "__main__":
    net, src = ai_roads.load()
    roads = [r for r in ai_roads.fill_heights(net)["roads"] if len(r["nodes"]) >= 2]
    plans = plan(roads)
    for p in plans:
        print(f"{p['id']}{p['variance']} {p['name']}: {p['length']} m, {len(p['stops'])} stops")
        for st in p["stops"]:
            print(f"    {st['s']:5d} m  {st['name']:28s} {st['pos'][0]:8.1f} {st['pos'][1]:8.1f}")
    if "--preview" in sys.argv:
        out = os.path.join(ROOT, "build", "bus_routes.png")
        preview(roads, plans, out)
        print("wrote", out)
