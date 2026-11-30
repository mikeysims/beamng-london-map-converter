"""The AI road network: road classes, automatic priorities, and the hand-edited copy.

build/roads.json   traced automatically by make_roads.py (rebuilt whenever the floors change)
ai_roads.json      your hand-edited network from the road editor (tools/road_editor.py). When it
                   exists, the level uses it instead of the traced one, so edits survive rebuilds.
tools/ai_roads_default.json
                   the hand-corrected network that ships with the builder (divided roads, one-way
                   streets, park paths removed). Used when you haven't saved your own.

Each road: {"nodes": [[x, y, z, width], ...], "cls": class, "oneWay": bool, "speed": mph or 0}.
A one-way road runs in node order (first node to last). speed 0 lets BeamNG pick a limit from
the road's width and curvature. Plain Python only, no numpy.
"""
import os, json, array

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GENERATED = os.path.join(ROOT, "build", "roads.json")
EDITED = os.path.join(ROOT, "ai_roads.json")
DEFAULT = os.path.join(ROOT, "tools", "ai_roads_default.json")
HEIGHTS = os.path.join(ROOT, "build", "roads_height.bin")
MPH = 0.44704

# class -> BeamNG drivability (how much the AI prefers the road when routing) and default speed (mph)
CLASSES = {
    "main":   {"label": "Main road",   "drivability": 1.0,  "speed": 30},
    "street": {"label": "Street",      "drivability": 0.7,  "speed": 30},
    "side":   {"label": "Side street", "drivability": 0.4,  "speed": 20},
    "alley":  {"label": "Alley / yard", "drivability": 0.15, "speed": 15},
}


def auto_class(r):
    """Pick a class from the traced carriageway width and whether the road dead-ends."""
    w = r.get("width", 8)
    if r.get("dead_end") and r.get("length", 999) < 80:
        return "alley"
    if w > 30:            # open plazas and car parks, not streets
        return "side"
    if w >= 16:           # about four lanes or more
        return "main"
    if w >= 10:
        return "street"
    return "alley" if r.get("dead_end") and w < 6.5 else "side"


def generated():
    """The traced network with automatic classes applied."""
    d = json.load(open(GENERATED))
    out = []
    for r in d["roads"]:
        if len(r["nodes"]) < 2:
            continue
        out.append({"nodes": r["nodes"], "cls": auto_class(r), "oneWay": bool(r.get("one_way")), "speed": 0})
    return {"roads": out, "grid": d.get("grid")}


def shipped():
    """The hand-corrected network that ships with the builder, or None."""
    if not os.path.exists(DEFAULT):
        return None
    d = json.load(open(DEFAULT))
    if os.path.exists(GENERATED):
        d["grid"] = json.load(open(GENERATED)).get("grid") or d.get("grid")
    return d


def load():
    """(network, source): your edited network, else the shipped one, else the traced one."""
    if os.path.exists(EDITED):
        d = json.load(open(EDITED))
        if os.path.exists(GENERATED):
            d.setdefault("grid", json.load(open(GENERATED)).get("grid"))
        return d, "edited"
    d = shipped()
    if d is not None:
        return d, "default"
    if os.path.exists(GENERATED):
        return generated(), "generated"
    return {"roads": [], "grid": None}, "none"


def decal_props(r):
    """BeamNG DecalRoad navgraph fields for one road."""
    c = CLASSES.get(r.get("cls"), CLASSES["street"])
    mph = r.get("speed") or c["speed"]
    return {"drivability": c["drivability"], "oneWay": bool(r.get("oneWay")), "flipDirection": False,
            "speedLimit": round(mph * MPH, 2) if mph else 0}


class Heights:
    """Floor heights on the 1 m grid make_roads.py writes, for road points added in the editor."""

    def __init__(self, grid):
        self.g = grid
        self.a = None
        if grid and os.path.exists(HEIGHTS):
            self.a = array.array("h")
            with open(HEIGHTS, "rb") as f:
                self.a.frombytes(f.read())
            if self.a.itemsize != 2 or len(self.a) != grid["w"] * grid["h"]:
                self.a = None

    def at(self, x, y, reach=4):
        if self.a is None:
            return None
        g = self.g
        cx, cy = int((x - g["x0"]) / g["res"]), int((y - g["y0"]) / g["res"])
        best = None
        for r in range(reach + 1):           # nearest floor cell, searching outwards
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if max(abs(dx), abs(dy)) != r:
                        continue
                    px, py = cx + dx, cy + dy
                    if 0 <= px < g["w"] and 0 <= py < g["h"]:
                        v = self.a[py * g["w"] + px]
                        if v != -32768 and (best is None or v > best):
                            best = v
            if best is not None:
                return best / 10.0 + 0.05
        return None


def fill_heights(net):
    """Give every node without a height (new or moved in the editor) one from the floor, or
    interpolate it from its neighbours along the road when there is no floor under it."""
    h = Heights(net.get("grid"))
    for r in net["roads"]:
        ns = r["nodes"]
        known0 = [i for i, n in enumerate(ns) if n[2] is not None]
        for i, n in enumerate(ns):
            if n[2] is None:
                g = h.at(n[0], n[1])
                # The height grid holds the TOP surface, so under a bridge it reads the deck. If it
                # jumps more than 2.5 m from the road's own known heights either side, this point is
                # in an underpass (or on a bridge over a lower road): keep to the road's own level.
                lo = max([k for k in known0 if k < i], default=None)
                hi = min([k for k in known0 if k > i], default=None)
                ref = [ns[k][2] for k in (lo, hi) if k is not None]
                if g is not None and ref and abs(g - sum(ref) / len(ref)) > 2.5:
                    g = None
                n[2] = g
        known = [i for i, n in enumerate(ns) if n[2] is not None]
        for i, n in enumerate(ns):
            if n[2] is None:
                if not known:
                    n[2] = 0.0
                    continue
                lo = max([k for k in known if k < i], default=None)
                hi = min([k for k in known if k > i], default=None)
                if lo is None or hi is None:
                    n[2] = ns[lo if hi is None else hi][2]
                else:
                    t = (i - lo) / (hi - lo)
                    n[2] = round(ns[lo][2] + (ns[hi][2] - ns[lo][2]) * t, 2)
    return net


def save(net):
    net = fill_heights(net)
    if os.path.exists(EDITED):
        os.replace(EDITED, EDITED[:-5] + ".bak.json")
    tmp = EDITED + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"version": 1, "roads": net["roads"]}, f, separators=(",", ":"))
    os.replace(tmp, EDITED)
    return len(net["roads"])
