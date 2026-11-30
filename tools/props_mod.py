"""Build the moveable street props from props_scan.py's results.

  blender -b --factory-startup -P props_mod.py -- <scan_dir> <texcache_dir> <texcache_up_dir> <chunk_meta_dir> <out_props_dir> <out_mod_dir>

For every design in props.KINDS:
  - picks the reference copy most other copies match, and puts it in its own frame (origin at the
    middle of its foot, railings lengthwise along x);
  - solves where every copy stands (position and turn) from its sample vertices; copies that don't
    match (scaled or stacked variants) stay part of the map;
  - writes a BeamNG prop into <out_mod_dir>/vehicles/<id>/: the mesh, a node-and-beam frame (poles
    bend and snap off their base, railing panels tear off at either end, cones are loose), textures,
    materials and info;
  - writes a static copy of the mesh for the map (<out_props_dir>/shapes/<id>.dae);
  - railing panels joined end to end become one prop of up to props.CHAIN panels (<id>_x2, <id>_x3),
    and rows of cones are thinned to one every props.CONE_GAP metres: fewer moveable props to run.
Also writes <out_props_dir>/placements.json (every prop: design, position, turn, chunk, objects) and
<out_props_dir>/drop.json (chunk -> {object: tier}: what leaves the map at each "Real physics" level;
tier 0 is a thinned-out cone, left out at every level).
Runs in Blender for its numpy; uses no Blender API.
"""
import os, sys, json, glob, math, shutil, itertools
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import props

FLT_MAX = "FLT_MAX"


# ------------------------------------------------------------------ geometry
def kabsch(A, B):
    """R, t, max error with B ~ R @ A + t (A, B: n x 3 corresponding points)."""
    ca, cb = A.mean(0), B.mean(0)
    H = (A - ca).T @ (B - cb)
    U, S, Vt = np.linalg.svd(H)
    d = np.sign(np.linalg.det(Vt.T @ U.T)) or 1.0
    R = Vt.T @ np.diag([1, 1, d]) @ U.T
    t = cb - R @ ca
    return R, t, float(np.abs(A @ R.T + t - B).max())


def rotz(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def frame(verts, family):
    """Origin (world) and yaw of the design's own frame for a reference copy."""
    v = np.asarray(verts)
    z0 = v[:, 2].min()
    foot = v[v[:, 2] < z0 + max(0.05, 0.03 * (v[:, 2].max() - z0))]
    if family == "panel":                       # lengthwise along x, centred on its footprint
        m = v[:, :2].mean(0)
        xy = v[:, :2] - m
        ax = np.linalg.eigh(xy.T @ xy)[1][:, -1]
        yaw = math.atan2(ax[1], ax[0])
        R2 = rotz(yaw)[:2, :2]
        loc = xy @ R2                            # world -> panel frame
        c = m + R2 @ ((loc.min(0) + loc.max(0)) / 2)
        return np.array([c[0], c[1], z0]), yaw
    c = (foot[:, :2].min(0) + foot[:, :2].max(0)) / 2
    return np.array([c[0], c[1], z0]), 0.0


# ------------------------------------------------------------------ DAE
def fmt(a, nd):
    return " ".join(f"{x:.{nd}f}" for x in np.asarray(a, np.float64).ravel())


def write_dae(path, tris, matname, node):
    """tris: [[mat, [x,y,z,u,v] x3], ...] in the design's frame; matname: texture mat -> material."""
    P, T, M = [], [], []
    for t in tris:
        M.append(matname[t[0]])
        for c in t[1:]:
            P.append(c[:3]); T.append(c[3:5])
    P, T = np.array(P, np.float64), np.array(T, np.float64)
    tri = P.reshape(-1, 3, 3)
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    N = np.repeat(n, 3, axis=0)
    gid = node + "-mesh"
    mats = list(dict.fromkeys(M))
    x = ['<?xml version="1.0" encoding="utf-8"?>\n<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">',
         '<asset><unit name="meter" meter="1"/><up_axis>Z_UP</up_axis></asset><library_effects>']
    x += [f'<effect id="{m}-fx"><profile_COMMON><technique sid="common"><lambert><diffuse><color>1 1 1 1</color></diffuse></lambert></technique></profile_COMMON></effect>' for m in mats]
    x.append("</library_effects><library_materials>")
    x += [f'<material id="{m}" name="{m}"><instance_effect url="#{m}-fx"/></material>' for m in mats]
    x.append(f'</library_materials><library_geometries><geometry id="{gid}" name="{node}"><mesh>')
    for name, arr, params, nd in (("pos", P, "XYZ", 4), ("nrm", N, "XYZ", 3), ("uv", T, "ST", 5)):
        x.append(f'<source id="{gid}-{name}"><float_array id="{gid}-{name}-a" count="{arr.size}">{fmt(arr, nd)}</float_array>'
                 f'<technique_common><accessor source="#{gid}-{name}-a" count="{len(arr)}" stride="{len(params)}">'
                 + "".join(f'<param name="{q}" type="float"/>' for q in params) + "</accessor></technique_common></source>")
    x.append(f'<vertices id="{gid}-v"><input semantic="POSITION" source="#{gid}-pos"/></vertices>')
    Ma = np.array(M)
    for m in mats:
        idx = np.where(Ma == m)[0]
        corners = (idx[:, None] * 3 + np.arange(3)).ravel()
        x.append(f'<triangles material="{m}" count="{len(idx)}"><input semantic="VERTEX" source="#{gid}-v" offset="0"/>'
                 f'<input semantic="NORMAL" source="#{gid}-nrm" offset="0"/><input semantic="TEXCOORD" source="#{gid}-uv" offset="0" set="0"/>'
                 f'<p>{" ".join(map(str, corners))}</p></triangles>')
    x.append('</mesh></geometry></library_geometries><library_visual_scenes><visual_scene id="Scene" name="Scene">')
    bm = "".join(f'<instance_material symbol="{m}" target="#{m}"/>' for m in mats)
    inst = f'<instance_geometry url="#{gid}"><bind_material><technique_common>{bm}</technique_common></bind_material></instance_geometry>'
    if "/" in node:   # static shape: base00/start01/<mesh><detail size>
        base, size = node.split("/")
        x.append(f'<node id="base00" name="base00" type="NODE"><node id="start01" name="start01" type="NODE">'
                 f'<node id="{base}{size}" name="{base}{size}" type="NODE">{inst}</node></node>'
                 f'<node id="detail{size}" name="detail{size}" type="NODE"/></node>')
    else:
        x.append(f'<node id="{node}" name="{node}" type="NODE">{inst}</node>')
    x.append('</visual_scene></library_visual_scenes><scene><instance_visual_scene url="#Scene"/></scene></COLLADA>\n')
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(x))


# ------------------------------------------------------------------ jbeam frames
class Frame:
    def __init__(self):
        self.nodes, self.beams, self.tris = [], [], []

    def node(self, name, x, y, z):
        self.nodes.append([name, round(float(x), 3), round(float(y), 3), round(float(z), 3)])
        return name

    def beam(self, a, b):
        if a != b:
            self.beams.append([a, b])

    def quad(self, a, b, c, d):
        self.tris += [[a, b, c], [a, c, d]]


def ring(f, tag, z, r, rx=None):
    rx = rx if rx is not None else r
    names = [f.node(f"{tag}_{i}", sx * rx, sy * r, z) for i, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1)))]
    for a, b in itertools.combinations(names, 2):
        f.beam(a, b)
    return names


def link(f, A, B):
    for a in A:
        for b in B:
            f.beam(a, b)


def side(f, A, B):
    for i in range(4):
        f.quad(A[i], A[(i + 1) % 4], B[(i + 1) % 4], B[i])


def pole_frame(V):
    """Lamp posts and bollards: square node rings up the column, arms out to the lamp heads."""
    H = float(V[:, 2].max())
    d = np.hypot(V[:, 0], V[:, 1])
    rb = float(np.clip(np.percentile(d[V[:, 2] < min(0.3, H * 0.3)], 90) if (V[:, 2] < min(0.3, H * 0.3)).any() else 0.15, 0.06, 0.45))
    col_r = max(0.35, rb * 1.4)
    col = V[d < col_r]
    zc = float(col[:, 2].max()) if len(col) else H
    if H < 2.0:
        zs = [0.04, H * 0.5, H * 0.95]
    else:
        n = max(3, int(math.ceil(zc / 1.3)) + 1)
        zs = [0.04, 0.5] + list(np.linspace(1.6, zc * 0.97, max(1, n - 2)))
    f = Frame()
    rings = []
    for i, z in enumerate(zs):
        band = col[np.abs(col[:, 2] - z) < 0.45]
        r = float(np.clip(np.percentile(np.hypot(band[:, 0], band[:, 1]), 80) if len(band) else rb, 0.035, 0.45))
        r = max(r / math.sqrt(2), 0.06)   # square ring inside the round post (not too thin to stand)
        rings.append(ring(f, f"r{i}", z, r))
        if i:
            link(f, rings[i - 1], rings[i])
            side(f, rings[i - 1], rings[i])
    # arms: mesh parts out past the column, grouped by direction, one node line to each tip
    out = V[d >= col_r]
    if len(out):
        ang = np.arctan2(out[:, 1], out[:, 0])
        for k, a0 in enumerate(np.unique(np.round(ang / (math.pi / 6)))):
            arm = out[np.round(ang / (math.pi / 6)) == a0]
            tip = arm[np.argmax(np.hypot(arm[:, 0], arm[:, 1]))]
            L = float(np.hypot(tip[0], tip[1]))
            za = float(arm[:, 2].mean())
            m = max(1, int(math.ceil(L / 0.9)))
            prev = None
            for j in range(1, m + 1):
                t = j / m
                nm = f.node(f"a{k}_{j}", tip[0] * t, tip[1] * t, zc + (za - zc) * t)
                # each arm node braced to the top ring (and the first one also to the ring below)
                for p in rings[-1] + (rings[-2] if prev is None else [prev]):
                    f.beam(p, nm)
                prev = nm
    return f, rings, rb




def panel_frame(V, joints=()):
    """Railing panels: node columns along the panel (about one a metre)."""
    x0, x1 = float(V[:, 0].min()), float(V[:, 0].max())
    dpt = max(float(V[:, 1].max() - V[:, 1].min()) / 2, 0.04)
    H = float(V[:, 2].max())
    n = max(2, int(math.ceil((x1 - x0) / 1.0)) + 1)
    f = Frame()
    cols = []
    for i, x in enumerate(np.linspace(x0 + 0.02, x1 - 0.02, n)):
        c = [f.node(f"c{i}_{j}", x, sy * dpt, z) for j, (sy, z) in enumerate(((1, 0.03), (-1, 0.03), (-1, H - 0.02), (1, H - 0.02)))]
        for a, b in itertools.combinations(c, 2):
            f.beam(a, b)
        if cols:
            link(f, cols[-1], c)
            p = cols[-1]
            f.quad(p[0], c[0], c[3], p[3]); f.quad(c[1], p[1], p[2], c[2])
        cols.append(c)
    return f, cols, (x0, x1, dpt, H)


def free_frame(V):
    """Cones: a square foot, a smaller waist and a tip."""
    H = float(V[:, 2].max())
    r = float(np.abs(V[V[:, 2] < 0.08][:, :2]).max()) if (V[:, 2] < 0.08).any() else 0.2
    f = Frame()
    a = ring(f, "b", 0.02, r * 0.9)
    b = ring(f, "m", H * 0.45, r * 0.4)
    t = f.node("tip", 0, 0, H * 0.97)
    link(f, a, b)
    side(f, a, b)
    for p in a + b:
        f.beam(p, t)
    for i in range(4):
        f.tris.append([b[i], b[(i + 1) % 4], t])
    return f, a, b, r, H


def add_refs(f, z0, z1, d, attach):
    """BeamNG's reference nodes, on the prop's own origin and axes (back = +y, left = +x), so the
    prop spawns exactly where its static stand-in stands, facing the same way."""
    # (half-way out, so they never land on a frame node: a zero-length beam is unstable)
    refs = [f.node("ref", 0, 0, z0), f.node("rback", 0, d * 0.5, z0), f.node("rleft", d * 0.5, 0, z0), f.node("rup", 0, 0, z1)]
    for r in refs:
        for a in attach:
            f.beam(r, a)
    return refs


def nearest(f, names, x, y, z, k):
    pos = {n[0]: n[1:4] for n in f.nodes}
    return sorted(names, key=lambda n: (pos[n][0] - x) ** 2 + (pos[n][1] - y) ** 2 + (pos[n][2] - z) ** 2)[:k]


DT = 0.0005          # BeamNG physics step (2 kHz)
MIN_NODE = {"pole": 2.5, "panel": 2.5, "free": 0.5}   # kg: lighter nodes would need too soft beams
MAX_SPRING = {"pole": 5000000, "panel": 3000000, "free": 300000}   # BeamNG's own street light: 4-5 MN/m


def jbeam(kid, label, family, mass, strength, V, joints=()):
    """The prop's jbeam part (a dict ready for json)."""
    if family == "pole":
        f, rings, rb = pole_frame(V)
        refs = add_refs(f, f.nodes[0][3], f.nodes[4][3], max(rb, 0.06), rings[0] + rings[1])
    elif family == "panel":
        f, cols, ext = panel_frame(V, joints)
        x0, x1, dpt, H = ext
        allc = [n for c in cols for n in c]
        refs = add_refs(f, 0.03, H - 0.02, max(dpt, 0.05), nearest(f, allc, 0, 0, H / 2, 8))
    else:
        f, a, b, r, H = free_frame(V)
        refs = add_refs(f, 0.02, H * 0.45, max(r * 0.5, 0.05), a + b)
    body = list(f.nodes)
    w = max(mass / max(1, len(body)), MIN_NODE[family])

    # anchors (poles and panels): nodes fixed to the world (as BeamNG's own bollard), joined to the
    # foot by beams that snap
    anchors, groups = [], []
    if family == "pole":
        ra = max(rb, 0.1) + 0.12
        for i, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
            anchors.append([f"base_{i}", round(sx * ra, 3), round(sy * ra, 3), 0.0])
        groups = [("pole_base", [a[0] for a in anchors], rings[0] + rings[1])]
    elif family == "panel":
        # a foot at each end and at every joint of a chained railing, each snaps on its own
        bottoms = [n for c in cols for n in c[:2]]
        for e, x in enumerate([x0] + list(joints) + [x1]):
            names = []
            for j, sy in enumerate((1, -1)):
                anchors.append([f"base_{e}_{j}", round(x, 3), round(sy * (dpt + 0.1), 3), 0.0])
                names.append(f"base_{e}_{j}")
            groups.append((f"foot_{e}", names, nearest(f, bottoms, x, 0, 0, 4)))

    # springs from the busiest node, so that no node is stiffer than a 2 kHz step can integrate
    deg = {}
    for a, b in f.beams:
        deg[a] = deg.get(a, 0) + 1; deg[b] = deg.get(b, 0) + 1
    for _, A, B in groups:
        for b in B:
            deg[b] = deg.get(b, 0) + len(A)
    dmax = max(deg.values())
    # (all a node's beams together at most m/dt^2: about one radian per step at their stiffest)
    spring = int(min(MAX_SPRING[family], w / DT ** 2 / dmax))
    damp = round(min(500, 0.5 * w / DT / dmax), 1)
    deform = {"pole": max(8000, strength * 0.35), "panel": 6000, "free": FLT_MAX}[family]

    rd = lambda n: n[3] < 0.1      # nodes at the foot: no ground collision (the foot may sit in a kerb)
    low, high = [n for n in body if rd(n)], [n for n in body if not rd(n)]
    nodes = [["id", "posX", "posY", "posZ"], {"nodeWeight": round(w, 3)}, {"frictionCoef": 0.6},
             {"nodeMaterial": "|NM_METAL" if family != "free" else "|NM_PLASTIC"}, {"selfCollision": False},
             {"group": "g_body"}, {"collision": True}] + high + [{"collision": family == "free"}] + low + [{"collision": True}, {"group": ""}]
    beams = [["id1:", "id2:"], {"beamType": "|NORMAL", "beamPrecompression": 1, "beamLongBound": 1, "beamShortBound": 1},
             {"beamSpring": spring, "beamDamp": damp}, {"beamDeform": deform, "beamStrength": FLT_MAX},
             {"deformLimitExpansion": 1.2}] + f.beams
    if anchors:
        nodes += [{"nodeWeight": 50}, {"collision": False}, {"selfCollision": False}, {"fixed": True}, {"group": "g_anchor"}] + anchors
        nodes += [{"group": ""}, {"fixed": False}, {"collision": True}]
        names = [a[0] for a in anchors]
        beams += [{"beamDeform": FLT_MAX, "beamStrength": FLT_MAX}]
        beams += [[a, b] for a, b in itertools.combinations(names, 2)]
        for g, A, B in groups:
            per = strength / max(1, len(A) * len(B))
            beams += [{"breakGroup": g}, {"beamDeform": FLT_MAX, "beamStrength": round(per, 1)}]
            beams += [[a, b] for a in A for b in B]
        beams += [{"breakGroup": ""}]
    beams += [{"beamDeform": FLT_MAX, "beamStrength": FLT_MAX}]
    tris = [["id1:", "id2:", "id3:"], {"groundModel": "metal"}] + f.tris
    Hm = float(V[:, 2].max())
    return {kid: {
        "information": {"authors": "Team Soho (The Getaway, PS2); built by the Getaway London map builder", "name": label},
        "slotType": "main",
        "refNodes": [["ref:", "back:", "left:", "up:"], refs],
        "cameraExternal": {"distance": max(3.0, Hm * 1.2, float(np.ptp(V[:, 0])) * 0.8), "distanceMin": 1,
                           "offset": {"x": 0, "y": 0, "z": Hm * 0.5}, "fov": 65},
        "flexbodies": [["mesh", "[group]:", "nonFlexMaterials"], [kid, ["g_body"]]],
        "nodes": nodes, "beams": beams, "triangles": tris,
    }}, spring


# ------------------------------------------------------------------ copies
def thin_cones(fits):
    """Rows of cones: keep one every CONE_GAP metres; the rest are left out with Real physics."""
    kept, gone = [], []
    for c in sorted(fits, key=lambda e: (round(e[2][0], 1), round(e[2][1], 1))):
        if any(math.hypot(c[2][0] - k[2][0], c[2][1] - k[2][1]) < props.CONE_GAP for k in kept):
            gone.append(c)
        else:
            kept.append(c)
    return kept, gone


def chains(fits, L):
    """Railing panels joined end to end, split into runs of up to props.CHAIN (in order along the run)."""
    P = [np.asarray(t, float) for _, _, t in fits]
    U = [np.array([math.cos(y), math.sin(y)]) for _, y, _ in fits]
    cell = {}
    for i, p in enumerate(P):
        cell.setdefault((int(p[0] // 4), int(p[1] // 4)), []).append(i)
    adj = {i: set() for i in range(len(P))}
    for i, p in enumerate(P):
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in cell.get((int(p[0] // 4) + dx, int(p[1] // 4) + dy), []):
                    if j <= i:
                        continue
                    d = P[j][:2] - p[:2]
                    if (abs(np.linalg.norm(d) - L) < 0.2 and abs(U[i][0] * d[1] - U[i][1] * d[0]) < 0.2
                            and U[i] @ U[j] > 0.995 and abs(P[j][2] - p[2]) < 0.12):
                        adj[i].add(j); adj[j].add(i)
    for i in adj:                      # junctions: cut
        if len(adj[i]) > 2:
            for j in adj[i]:
                adj[j].discard(i)
            adj[i] = set()
    seen, runs = set(), []
    # walk each run from one end (then any closed loops from anywhere)
    for start in sorted(adj, key=lambda i: len(adj[i])):
        if start in seen:
            continue
        run, prev, cur = [], None, start
        while cur is not None and cur not in seen:
            seen.add(cur); run.append(cur)
            nxt = [j for j in adj[cur] if j != prev and j not in seen]
            prev, cur = cur, (nxt[0] if nxt else None)
        runs.append(run)
    groups = []
    for run in runs:
        n, k = len(run), 0
        while k < n:
            left = n - k
            m = 2 if left == 4 and props.CHAIN == 3 else min(props.CHAIN, left)
            groups.append([fits[i] for i in run[k:k + m]])
            k += m
    return groups


# ------------------------------------------------------------------ main
class Out:
    def __init__(self, vdir, sdir, matinfo, texcache, texup):
        self.vdir, self.sdir, self.matinfo, self.texcache, self.texup = vdir, sdir, matinfo, texcache, texup

    def write(self, kid, label, family, mass, strength, tris, joints=()):
        """One prop design: the moveable prop (mod) and its static stand-in shape (map)."""
        texs = sorted({t[0] for t in tris})
        vd = os.path.join(self.vdir, kid)
        os.makedirs(vd, exist_ok=True)
        vmats, lmats, vmat_json, lmat_json = {}, {}, {}, {}
        for tx in texs:
            info = self.matinfo.get(tx, {})
            src = None
            if info.get("texture"):
                for base in (self.texup, self.texcache):
                    p = os.path.join(base, info["texture"])
                    if os.path.exists(p):
                        src = p
                        break
            tfile = f"{tx}.color.png"
            if src:
                shutil.copyfile(src, os.path.join(vd, tfile))
                shutil.copyfile(src, os.path.join(self.sdir, tfile))
            for (names, js, prefix, path) in ((vmats, vmat_json, f"gwp_{kid}_", f"/vehicles/{kid}/{tfile}"),
                                              (lmats, lmat_json, f"gwl_{kid}_", None)):
                nm = prefix + tx[3:]
                names[tx] = nm
                st = {"roughnessFactor": 0.85, "metallicFactor": 0}
                if src:
                    st["baseColorMap"] = path or tfile
                else:
                    st["baseColorFactor"] = [0.3, 0.3, 0.3, 1]
                m = {"name": nm, "mapTo": nm, "class": "Material", "Stages": [st, {}, {}, {}], "version": 1.5}
                if path:
                    m.update({"materialTag0": "beamng", "materialTag1": "vehicle"})
                if info.get("double_sided"):
                    m["doubleSided"] = True
                if info.get("alpha_cut") or info.get("alpha_blend"):
                    m["alphaTest"] = True
                    m["alphaRef"] = 100
                js[nm] = m
        write_dae(os.path.join(vd, f"{kid}.dae"), tris, vmats, kid)
        write_dae(os.path.join(self.sdir, f"{kid}.dae"), tris, lmats, f"{kid}/12")
        json.dump(vmat_json, open(os.path.join(vd, "main.materials.json"), "w"), indent=1)
        json.dump(lmat_json, open(os.path.join(self.sdir, f"{kid}.materials.json"), "w"), indent=1)
        V = np.array([c[:3] for t in tris for c in t[1:]])
        jb, spring = jbeam(kid, label, family, mass, strength, V, joints)
        with open(os.path.join(vd, f"{kid}.jbeam"), "w") as fj:
            json.dump(jb, fj, indent=1)
        json.dump({"format": 2, "model": kid, "mainPartName": kid, "parts": {}}, open(os.path.join(vd, "default.pc"), "w"))
        json.dump({"Name": label, "Brand": "Getaway London", "Author": "Team Soho (The Getaway, PS2)", "Type": "Prop",
                   "Body Style": "Prop", "default_pc": "default", "Region": "United Kingdom"},
                  open(os.path.join(vd, "info.json"), "w"), indent=1)
        json.dump({"Configuration": "Default"}, open(os.path.join(vd, "info_default.json"), "w"))
        return V, spring


def main(scan_dir, texcache, texup, meta_dir, out_props, out_mod):
    copies, meshes = {}, {}
    for fn in sorted(glob.glob(os.path.join(scan_dir, "*.json"))):
        chunk = os.path.splitext(os.path.basename(fn))[0]
        d = json.load(open(fn))
        for c in d["copies"]:
            c["chunk"] = chunk
            copies.setdefault(c["k"], []).append(c)
        for k, m in d["meshes"].items():
            meshes.setdefault(k, []).append(m)
    matinfo = {}
    for fn in glob.glob(os.path.join(meta_dir, "*.meta.json")):
        matinfo.update(json.load(open(fn)).get("materials", {}))

    vdir = os.path.join(out_mod, "vehicles")
    if os.path.isdir(vdir):
        shutil.rmtree(vdir)
    sdir = os.path.join(out_props, "shapes")
    if os.path.isdir(sdir):
        shutil.rmtree(sdir)
    os.makedirs(sdir, exist_ok=True)
    out = Out(vdir, sdir, matinfo, texcache, texup)
    placements, drop, kinds_out, summary = [], {}, {}, []
    for kid, label, key, family, mass, strength, tier in props.KINDS:
        cs, refs = copies.get(kid, []), meshes.get(kid, [])
        if not cs or not refs:
            continue
        # reference: the candidate mesh most copies match (tries a few)
        best = None
        for ref in refs[:6]:
            org, yaw = frame(ref["verts"], family)
            Rl = rotz(-yaw)
            loc = (np.asarray(ref["verts"]) - org) @ Rl.T
            S = loc[props.sample_idx(len(loc))]
            fits = []
            for c in cs:
                R, t, err = kabsch(S, np.asarray(c["s"]))
                if err <= props.FIT_TOL and R[2, 2] > 0.999:
                    fits.append((c, math.atan2(R[1, 0], R[0, 0]), t))
            if best is None or len(fits) > len(best[0]):
                best = (fits, ref, org, Rl, loc)
            if len(fits) > 0.9 * len(cs):
                break
        fits, ref, org, Rl, loc = best
        if not fits:
            continue
        # mesh in the design's frame
        tris = [[t[0]] + [list((np.asarray(c[:3]) - org) @ Rl.T) + c[3:5] for c in t[1:]] for t in ref["tris"]]
        V, spring = out.write(kid, label, family, mass, strength, tris)
        kinds_out[kid] = {"label": label, "family": family, "height": round(float(V[:, 2].max()), 2), "tier": tier}
        note = f"{kid} {len(fits)}/{len(cs)} k{spring // 1000}"

        groups = [[e] for e in fits]
        if family == "free":
            kept, gone = thin_cones(fits)
            groups = [[e] for e in kept]
            for c, _, _ in gone:
                drop.setdefault(c["chunk"], {})[c["o"]] = 0       # left out, no stand-in
            note += f" ({len(gone)} thinned)"
        elif family == "panel" and props.CHAIN > 1:
            L = float(np.ptp(V[:, 0]))
            groups = chains(fits, L)
            for k in sorted({len(g) for g in groups if len(g) > 1}):
                # a run of k panels as one prop, panels at -(k-1)/2 .. (k-1)/2 lengths along x
                gt = []
                for m in range(k):
                    dx = (m - (k - 1) / 2) * L
                    gt += [[t[0]] + [[c[0] + dx, c[1], c[2]] + c[3:5] for c in t[1:]] for t in tris]
                joints = [(m - (k - 1) / 2 + 0.5) * L for m in range(k - 1)]
                gk = f"{kid}_x{k}"
                _, sp = out.write(gk, f"{label} ({k} panels)", family, mass * k, strength, gt, joints)
                kinds_out[gk] = dict(kinds_out[kid], label=f"{label} ({k} panels)")
            note += f" -> {len(groups)} props"
        for g in groups:
            if len(g) == 1:
                c, yaw, t = g[0]
                gk, pos = kid, t
            else:
                # the run's own frame: x from its first panel to its last
                # panels in a run all face the same way; order them along the first one's +x
                yaw = g[0][1]
                u = np.array([math.cos(yaw), math.sin(yaw)])
                if (np.asarray(g[-1][2]) - np.asarray(g[0][2]))[:2] @ u < 0:
                    g = g[::-1]
                pos = np.mean([np.asarray(e[2]) for e in g], axis=0)
                gk = f"{kid}_x{len(g)}"
            placements.append([gk, round(float(pos[0]), 3), round(float(pos[1]), 3), round(float(pos[2]), 3),
                               round(yaw, 4), g[0][0]["chunk"], [e[0]["o"] for e in g]])
            for e in g:
                drop.setdefault(e[0]["chunk"], {})[e[0]["o"]] = tier
        summary.append(note)
    os.makedirs(out_props, exist_ok=True)
    json.dump({"kinds": kinds_out, "copies": placements}, open(os.path.join(out_props, "placements.json"), "w"))
    json.dump(drop, open(os.path.join(out_props, "drop.json"), "w"))
    with open(os.path.join(out_mod, "info.txt"), "w") as f:
        f.write("Getaway London street props, built from your own copy of The Getaway. Personal use only.\n")
    print("PROPS_OK", len(placements), "props;", ", ".join(summary))


if __name__ == "__main__":
    main(*sys.argv[sys.argv.index("--") + 1:][:6])
