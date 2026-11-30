"""Convert one Getaway GLB chunk into a BeamNG-ready Collada (.dae) shape.

Run with Blender (5.x has no built-in Collada exporter, so this writes DAE itself):
  blender -b --factory-startup -P convert_chunk.py -- <in.glb> <shape_dir> <texcache_dir> <chunk_name>

Writes:
  <shape_dir>/<chunk_name>.dae        visual meshes (detail 2) + Colmesh collision (detail -1)
  <shape_dir>/<chunk_name>.meta.json  origin, materials used, atlas layout, spawn candidates, stats
  <shape_dir>/textures/<chunk>_atlas_<group>.color.png   non-tiling textures packed per chunk
  <texcache_dir>/<material>.color.png every source texture (build_level copies the ones still used)
"""
import bpy, sys, os, re, json, glob
import numpy as np
from mathutils import Vector
from xml.sax.saxutils import escape

argv = sys.argv[sys.argv.index("--") + 1:]
SRC, SHAPE_DIR, TEX_DIR, NAME = argv[:4]
SRC, SHAPE_DIR, TEX_DIR = map(os.path.abspath, (SRC, SHAPE_DIR, TEX_DIR))
os.makedirs(SHAPE_DIR, exist_ok=True)
os.makedirs(TEX_DIR, exist_ok=True)
ATLAS_DIR = os.path.join(os.path.dirname(TEX_DIR), "atlases")   # PNG sources; build_level makes DDS
os.makedirs(ATLAS_DIR, exist_ok=True)

MAX_VERTS = 60000  # stay under 16-bit index limits per mesh
PAD = 4             # texel padding around each texture in an atlas
WATER_MATS = {"gw_teg_19263_0"}   # the PS2 Thames water sheet
FLOOR_MIN = -3.5    # lowest drivable floor is -2.9 m; anything entirely below this is reflection
CARD_MIN_AREA = 30.0   # vertical panels this big in riverside tiles are skyline-card candidates
CARD_RISE = 6.0        # ...if they rise this far above the nearby ground
CARD_WATER_NEAR = 40.0  # a board this close to the river sheet is tested against the water level
CARD_NEAR = 20.0       # ...and real city geometry lies within this distance (m)
OCC_CELL = 5.0         # cell size of build/occupancy grids
LANDMARK_MATS = {"gw_teg_7582_0", "gw_teg_7583_0", "gw_teg_7584_0",  # London Eye
                 "gw_teg_6626_0", "gw_teg_6627_0", "gw_teg_6628_0", "gw_teg_6629_0"}  # County Hall: its roof only exists in the backdrop
# Hungerford Bridge: the PS2 drew the river crossing as one wide flat slab on piers (river tile) plus
# a 60 m stub of it in the Embankment tile; from road level it reads as a grey slab, not a bridge.
# Both are removed (with the slab's dark strip on the water) and replaced by a generated truss
# bridge on the same line (NEW_HUNGERFORD). The truss over the Embankment road stays.
BACKDROP_DROP_MATS = {"gw_teg_19562_0", "gw_teg_19563_0", "gw_teg_19564_0", "gw_teg_19251_0"}
TILE_DROP_MATS = {"993": {"gw_teg_19562_0", "gw_teg_19563_0"}}   # the slab's stub in the city tile
NEW_HUNGERFORD = os.environ.get("GW_NEW_HUNGERFORD", "1") == "1"
BD_COVER = float(os.environ.get("GW_BD_COVER", "0.5"))  # backdrop pieces with this share of real city under them are dropped (0 = all)
CARD_AREA = 40.0    # triangles bigger than this keep collision even with see-through textures (skyline cards)
KERB_MAX = 0.6       # vertical collision faces up to this tall (m) are treated as kerbs (and reservations)
KERB_RAMP = 3.5      # ramp run per metre of kerb height (3.5 -> about 16 degrees)
COL_REACH = 6.0     # keep collision only within this many metres of a drivable floor
SMALL_PROP = float(os.environ.get("GW_SMALL_PROP", "1.5"))  # props narrower than this (m) get no collision
NO_STINGERS = os.environ.get("GW_NO_STINGERS") == "1"      # leave out the police stinger (spike strip) props
STINGER_MATS = ("teg:20470", "teg:20471")
NO_ROADBLOCKS = os.environ.get("GW_NO_ROADBLOCKS") == "1"  # leave out the red concrete road-block slabs
ROADBLOCK_MATS = ("teg:5863",)
REMOVE_MATS = (STINGER_MATS if NO_STINGERS else ()) + (ROADBLOCK_MATS if NO_ROADBLOCKS else ())
# "Real physics" street props (levels 1-3): the copies props_mod.py placed (build/props/drop.json,
# object -> tier) at or below the level leave the chunk; the level puts a static stand-in in each
# place and a script swaps in the moveable prop near you. Tier 0 (thinned-out cones) just goes.
# Above the level, big street lamps (tier 3) stay solid and the rest (tier 2) are drive-through.
_mode = os.environ.get("GW_PROP_MODE", "")
PROP_LEVEL = 3 if _mode == "physics" else int(_mode[-1]) if _mode.startswith("physics") and _mode[-1:].isdigit() else 0
MOVEABLE, PROP_TIER = set(), {}
if PROP_LEVEL:
    _drop = os.path.join(os.path.dirname(TEX_DIR), "props", "drop.json")
    if os.path.exists(_drop):
        _d = json.load(open(_drop)).get(NAME, {})
        if isinstance(_d, list):           # drop.json from before the levels
            _d = {o: 1 for o in _d}
        MOVEABLE = {o for o, t in _d.items() if t <= PROP_LEVEL}
        PROP_TIER = {o: t for o, t in _d.items() if t > PROP_LEVEL}

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=SRC)


def build_hungerford():
    """Generated Hungerford Bridge: deck with rail-track top, four lattice trusses, piers in the river.
    Follows the PS2 slab: starts at the Embankment truss, runs 343 m to the South Bank, 33 m wide."""
    import bmesh
    if not any(re.match(r"t993(\D|$)", o.name) for o in bpy.context.scene.objects):
        return
    M = {k: bpy.data.materials.get(f"teg:{k}:0") for k in ("19562", "19563", "19564")}
    if not all(M.values()):
        return
    P0 = np.array([905.0, -676.0]); U = np.array([0.924, -0.382]); W = np.array([0.382, 0.924])
    L, HW, ZT, ZB = 343.0, 16.5, 10.8, 9.4
    me = bpy.data.meshes.new("hb_newbridge")
    ob = bpy.data.objects.new("hb_newbridge", me)
    bpy.context.scene.collection.objects.link(ob)
    for k in ("19562", "19563", "19564"):
        me.materials.append(M[k])
    slot = {"19562": 0, "19563": 1, "19564": 2}
    bm = bmesh.new()
    uvl = bm.loops.layers.uv.new()

    def P(s, w, z):
        xy = P0 + s * U + w * W
        return (float(xy[0]), float(xy[1]), float(z))

    def quad(pts, uvs, m):
        f = bm.faces.new([bm.verts.new(p) for p in pts])
        f.material_index = slot[m]
        for lp, t in zip(f.loops, uvs):
            lp[uvl].uv = t

    def box(s0, s1, w0, w1, z0, z1, m, rep=4.0):
        # four sides and the top of an axis-aligned (bridge frame) box, textured per rep metres
        hs, hw = (s1 - s0) / rep, (w1 - w0) / rep
        hz = (z1 - z0) / rep
        for (a, b) in (((s0, w0), (s1, w0)), ((s1, w0), (s1, w1)), ((s1, w1), (s0, w1)), ((s0, w1), (s0, w0))):
            run = (abs(b[0] - a[0]) + abs(b[1] - a[1])) / rep
            quad([P(a[0], a[1], z0), P(b[0], b[1], z0), P(b[0], b[1], z1), P(a[0], a[1], z1)],
                 [(0, 0), (run, 0), (run, hz), (0, hz)], m)
        quad([P(s0, w0, z1), P(s1, w0, z1), P(s1, w1, z1), P(s0, w1, z1)], [(0, 0), (hs, 0), (hs, hw), (0, hw)], m)

    # deck: rail tracks on top (texture stripes run along v), girder sides and underside
    quad([P(0, -HW, ZT), P(L, -HW, ZT), P(L, HW, ZT), P(0, HW, ZT)],
         [(0, 0), (0, L / 8), (2 * HW / 4, L / 8), (2 * HW / 4, 0)], "19562")
    quad([P(0, -HW, ZB), P(0, HW, ZB), P(L, HW, ZB), P(L, -HW, ZB)],
         [(0, 0), (2 * HW / 6, 0), (2 * HW / 6, L / 6), (0, L / 6)], "19564")
    for w in (-HW, HW):
        quad([P(0, w, ZB), P(L, w, ZB), P(L, w, ZT), P(0, w, ZT)], [(0, 0), (L / 6, 0), (L / 6, 0.25), (0, 0.25)], "19564")
    # lattice trusses (see-through X-bracing with a walkway railing) along both edges and either
    # side of the middle tracks; texture repeats every 7 m
    for w in (-HW, -5.5, 5.5, HW):
        quad([P(0, w, ZT), P(L, w, ZT), P(L, w, ZT + 5.0), P(0, w, ZT + 5.0)], [(0, 0), (L / 7, 0), (L / 7, 1), (0, 1)], "19563")
    # piers: three columns per pier line with a cap beam under the deck
    for s in (62.0, 120.0, 175.0, 230.0, 287.0, 338.0):
        for w in (-14.5, 0.0, 14.5):
            box(s - 1.5, s + 1.5, w - 1.5, w + 1.5, -1.0, ZB - 1.0, "19564")
        box(s - 1.8, s + 1.8, -HW - 0.5, HW + 0.5, ZB - 1.0, ZB, "19564")
    bm.to_mesh(me)
    bm.free()


if NEW_HUNGERFORD:
    build_hungerford()
dg = bpy.context.evaluated_depsgraph_get()


def mat_id(name):
    base = name.split(".")[0]  # drop Blender's .001 duplicates
    return "gw_" + re.sub(r"[^A-Za-z0-9]+", "_", base).strip("_")


# ---------------------------------------------------------------- materials / textures
materials = {}
images = {}


def pow2(n):
    return max(16, 1 << (int(n) - 1).bit_length())


def material_info(mat):
    mid = mat_id(mat.name) if mat else "gw_default"
    if mid in materials:
        return mid
    info = {"texture": None, "alpha_cut": False, "alpha_blend": False, "double_sided": False}
    if mat:
        info["double_sided"] = not mat.use_backface_culling
        img = None
        if mat.use_nodes:
            for n in mat.node_tree.nodes:
                if n.type == "TEX_IMAGE" and n.image:
                    img = n.image
                    break
        if img and img.size[0] > 0:
            w, h = img.size
            if (pow2(w), pow2(h)) != (w, h):
                img.scale(pow2(w), pow2(h))        # BeamNG needs power-of-two, >= 16 px
            images[mid] = img
            fname = mid + ".color.png"
            path = os.path.join(TEX_DIR, fname)
            if not os.path.exists(path):
                img.filepath_raw = path
                img.file_format = "PNG"
                img.save()
            info["texture"] = fname
            if img.channels == 4:
                px = np.empty(img.size[0] * img.size[1] * 4, np.float32)
                img.pixels.foreach_get(px)
                a = px[3::4]
                low = float((a < 0.5).mean())
                mid_a = float(((a > 0.05) & (a < 0.95)).mean())
                info["alpha_low"] = round(low, 4)
                info["alpha_cut"] = low > 0.002
                info["alpha_blend"] = mid_a > 0.5 and low < 0.002
    materials[mid] = info
    return mid


# ---------------------------------------------------------------- geometry gathering
def gather(obj, want_attrs=True):
    """Return per-corner arrays for the object's triangles in world space."""
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    me.calc_loop_triangles()
    T = len(me.loop_triangles)
    if T == 0:
        ev.to_mesh_clear()
        return None
    tri_loops = np.empty(T * 3, np.int32)
    me.loop_triangles.foreach_get("loops", tri_loops)
    tri_mat = np.empty(T, np.int32)
    me.loop_triangles.foreach_get("material_index", tri_mat)

    V, L = len(me.vertices), len(me.loops)
    co = np.empty(V * 3, np.float32); me.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
    mw = np.array(obj.matrix_world, np.float32)
    co = co @ mw[:3, :3].T + mw[:3, 3]
    lv = np.empty(L, np.int32); me.loops.foreach_get("vertex_index", lv)

    out = {"pos": co[lv][tri_loops], "tri_mat": tri_mat}
    if want_attrs:
        nrm = np.empty(L * 3, np.float32)
        me.corner_normals.foreach_get("vector", nrm)
        nm = np.array(obj.matrix_world.to_3x3().inverted_safe().transposed(), np.float32)
        nrm = nrm.reshape(-1, 3) @ nm.T
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-8)
        out["nrm"] = nrm[tri_loops]

        uv = np.zeros((L, 2), np.float32)
        if me.uv_layers.active:
            tmp = np.empty(L * 2, np.float32); me.uv_layers.active.data.foreach_get("uv", tmp)
            uv = tmp.reshape(-1, 2)
        out["uv"] = uv[tri_loops]

        col = None
        ca = me.color_attributes.active_color or (me.color_attributes[0] if len(me.color_attributes) else None)
        if ca is not None:
            n = len(ca.data)
            tmp = np.empty(n * 4, np.float32); ca.data.foreach_get("color_srgb", tmp)
            tmp = tmp.reshape(-1, 4)
            col = tmp if ca.domain == "CORNER" else tmp[lv]
        out["col"] = col[tri_loops] if col is not None else None

        slots = [mat_id(s.material.name) if s.material else "gw_default" for s in obj.material_slots]
        for s in obj.material_slots:
            material_info(s.material)
        if not slots:
            slots = [material_info(None)]
        out["mat_names"] = slots
    ev.to_mesh_clear()
    return out


visual, collision = [], []
col_kinds = {}
stingers, roadblocks = set(), set()
if REMOVE_MATS:
    for o in bpy.context.scene.objects:
        if o.type == "MESH" and not o.name.endswith("_col") and re.fullmatch(r"o\d+", o.name):
            ms = [sl.material.name for sl in o.material_slots if sl.material]
            if any(m.startswith(STINGER_MATS) for m in ms) and NO_STINGERS:
                stingers.add(o.name)
            elif any(m.startswith(ROADBLOCK_MATS) for m in ms) and NO_ROADBLOCKS:
                roadblocks.add(o.name)
removed_props = stingers | roadblocks | MOVEABLE
for o in bpy.context.scene.objects:
    if o.type != "MESH":
        continue
    if removed_props and o.name.split("_")[0] in removed_props:
        continue
    if o.name.endswith("_col"):
        kind = o.name.rsplit("_", 3)
        col_kinds[o.name.split("_", 1)[1]] = col_kinds.get(o.name.split("_", 1)[1], 0) + 1
        if "characters" in o.name:  # pedestrian-only walls; cars should pass
            continue
        collision.append(o)
    else:
        visual.append(o)

# ---------------------------------------------------------------- visual: corners -> per material
corners = {"pos": [], "nrm": [], "uv": [], "col": [], "mat": [], "nocol": [], "river": []}

def is_small_prop(o):
    """Game props are objects named o<id>; bollards, posts, signs etc. are thin."""
    if not re.fullmatch(r"o\d+(_box\d+_all_col)?", o.name):
        return False
    t = PROP_TIER.get(o.name.split("_")[0])
    if t:                                  # a street prop that isn't moveable at this physics level
        return t < 3
    w = [o.matrix_world @ Vector(c) for c in o.bound_box]
    return max(max(p.x for p in w) - min(p.x for p in w), max(p.y for p in w) - min(p.y for p in w)) < SMALL_PROP

def tile_of(o):
    while o is not None:
        m = re.match(r"t(\d+)", o.name)
        if m:
            return m.group(1)
        o = o.parent
    return None


def lod_tiles(objs, water_prefix):
    """PS2 river/backdrop tiles: no pedestrian collision, and either the Thames water sheet,
    mirrored reflections deep below zero, or a footprint over 200 m. Compact visual-only tiles
    (Big Ben, rooftops, landmarks) are real and are not included."""
    info = {}
    for o in objs:
        t = tile_of(o)
        if t is None:
            continue
        d = info.setdefault(t, {"chars": False, "water": False, "lo": [1e9] * 3, "hi": [-1e9] * 3})
        if o.name.endswith("_wall_characters_col"):
            d["chars"] = True
        if o.name.endswith("_col"):
            continue
        if any(s.material and s.material.name.startswith(water_prefix) for s in o.material_slots):
            d["water"] = True
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            d["lo"] = [min(a, b) for a, b in zip(d["lo"], w)]; d["hi"] = [max(a, b) for a, b in zip(d["hi"], w)]
    def fp(d):
        return max(d["hi"][0] - d["lo"][0], d["hi"][1] - d["lo"][1])
    # Normally a tile with pedestrian collision is real city. A few giant river tiles have some (a
    # bridge, an embankment) but are mostly river sheet, mirrored reflections and skyline cut-outs:
    # treat those as river tiles too; their bridges and roads survive through the road/bridge rules.
    return {t for t, d in info.items() if
            (not d["chars"] and (d["water"] or d["lo"][2] < -10 or fp(d) > 200)) or
            (d["chars"] and d["water"] and d["lo"][2] < -20 and fp(d) > 300)}


# River/backdrop tiles draw the far bank and skyline for when the real tiles weren't loaded on the
# PS2; here everything is loaded, so their pieces that stand over the real city get dropped.
lod = lod_tiles([o for o in bpy.context.scene.objects if o.type == "MESH"], "teg:19263")
corners["bd"] = []; corners["obj"] = []
small_props = 0
has_col = False
for oi, o in enumerate(visual):
    g = gather(o)
    if g is None:
        continue
    t_mat = np.repeat(g["tri_mat"], 3)
    t_mat = np.clip(t_mat, 0, len(g["mat_names"]) - 1)
    names = np.array(g["mat_names"], dtype=object)[t_mat]
    corners["pos"].append(g["pos"]); corners["nrm"].append(g["nrm"]); corners["uv"].append(g["uv"])
    if g["col"] is not None:
        has_col = True
        corners["col"].append(g["col"])
    else:
        corners["col"].append(np.ones((len(g["pos"]), 4), np.float32))
    corners["mat"].append(names)
    sp = is_small_prop(o)
    small_props += sp
    corners["nocol"].append(np.full(len(g["pos"]) // 3, sp))
    corners["river"].append(np.full(len(g["pos"]) // 3, any(n in WATER_MATS for n in g["mat_names"])))
    corners["bd"].append(np.full(len(g["pos"]) // 3, tile_of(o) in lod))
    corners["obj"].append(np.full(len(g["pos"]) // 3, oi))

has_col = True  # always write colours (white where missing) so every material can use vertColor
pos = np.concatenate(corners["pos"]); nrm = np.concatenate(corners["nrm"])
uv = np.concatenate(corners["uv"]); col = np.concatenate(corners["col"])
mat = np.concatenate(corners["mat"])
nocol = np.concatenate(corners["nocol"])
river = np.concatenate(corners["river"])
backdrop = np.concatenate(corners["bd"])
tobj = np.concatenate(corners["obj"])

# ---------------------------------------------------------------- river water and reflections
# Each riverside tile carries its own Thames water sheet, at differing heights (-1.1 .. +1 m, some
# tilted up to 8 m), and fakes reflections with upside-down copies of buildings mirrored below it.
#  1. Drop water triangles that hang over drivable floor (from ANY chunk): those are the sheets
#     that cover roads. A BeamNG WaterPlane below the lowest road fills the resulting gaps.
#  2. Drop geometry lying entirely below the (remaining) water directly above it: the reflections.
#  3. Catch-all: nothing real lies below FLOOR_MIN.
from mathutils.bvhtree import BVHTree
tri_w = pos.reshape(-1, 3, 3)
tmat = mat[0::3]
is_water = np.array([m in WATER_MATS for m in tmat])
keep_t = np.ones(len(tri_w), bool)
if NEW_HUNGERFORD and TILE_DROP_MATS:
    vtile = np.array([tile_of(o) or "" for o in visual], dtype=object)
    for t_, ms_ in TILE_DROP_MATS.items():
        keep_t &= ~((vtile[tobj] == t_) & np.isin(tmat, list(ms_)))
water_dropped = 0
fl_files = sorted(glob.glob(os.path.join(os.path.dirname(TEX_DIR), "floors", "*.npy")))
if is_water.any() and fl_files:
    allf = np.concatenate([np.load(f).reshape(-1, 3) for f in fl_files])
    fb = BVHTree.FromPolygons(allf.tolist(), [(i, i + 1, i + 2) for i in range(0, len(allf), 3)], all_triangles=True)
    for i in np.where(is_water)[0]:
        t = tri_w[i]
        n = int(min(40, max(2, np.ceil(np.linalg.norm(t - np.roll(t, 1, 0), axis=1).max() / 6.0))))
        over_road = False
        for a in range(n + 1):
            for b in range(n + 1 - a):
                p = t[0] + (t[1] - t[0]) * (a / n) + (t[2] - t[0]) * (b / n)
                h = fb.ray_cast(Vector((p[0], p[1], p[2] + 0.3)), Vector((0, 0, -1)), 40.0)
                if h[0] is not None and h[0].z < p[2] - 0.05:
                    over_road = True
                    break
            if over_road:
                break
        if over_road:
            keep_t[i] = False
            water_dropped += 1
# The river backdrop tiles carry their own copy of the Thames, drawn at 6.5 m with sloped strips
# up to 13 m (above the Embankment road; the real river sheet is at about 1 m). It shows up as a
# flat grey slab beside Hungerford Bridge and along the South Bank. Drop backdrop water that is
# sloped or more than 3 m up; low, flat backdrop water (river beyond the real city) stays.
backdrop_water_dropped = 0
if os.environ.get("GW_BACKDROP", "1") != "0":
    wz = tri_w[:, :, 2]
    bad = is_water & backdrop & keep_t & ((wz.max(1) - wz.min(1) > 0.3) | (wz.max(1) > 3.0))
    keep_t &= ~bad
    backdrop_water_dropped = int(bad.sum())
reflection_tris = 0
wb = None
wcen = np.zeros((0, 2))
wkeep = np.where(is_water & keep_t)[0]
if len(wkeep):
    wv = tri_w[wkeep].reshape(-1, 3)
    wb = BVHTree.FromPolygons(wv.tolist(), [(i, i + 1, i + 2) for i in range(0, len(wv), 3)], all_triangles=True)
    wcen = tri_w[wkeep].mean(1)[:, :2]
    zmax = tri_w[:, :, 2].max(1)
    cand = np.where(~is_water & (zmax < 12.0))[0]
    for i in cand:
        c = tri_w[i].mean(0)
        h = wb.ray_cast(Vector((c[0], c[1], zmax[i] - 0.01)), Vector((0, 0, 1)), 200.0)
        if h[0] is not None and zmax[i] < h[0].z + 0.05:
            keep_t[i] = False
            reflection_tris += 1
# Far-bank skyline cards: riverside tiles draw the opposite bank as big flat panels, because on
# the PS2 the real buildings there weren't loaded. Here the whole city is, so the cards sit on top
# of it. Drop large vertical panels from riverside tiles that stand on land (not over water) and
# rise well above the nearby floor. Embankment walls/parapets (low) and bridge towers (over water) stay.
cards_removed = 0
card_dbg = {"cand": 0, "from_water": 0, "no_real_geometry": 0, "low": 0}
bd_dbg = {"pieces": 0, "pieces_dropped": 0, "tris": int(backdrop.sum()), "tris_dropped": 0}
occ_files = sorted(glob.glob(os.path.join(os.path.dirname(TEX_DIR), "occupancy", "*.npy")))
cell = {}
if (river.any() or backdrop.any()) and occ_files:
    occ = np.concatenate([np.load(f) for f in occ_files])
    for cx, cy, z0, z1 in occ.tolist():
        k = (int(cx), int(cy))
        v = cell.get(k)
        cell[k] = (min(v[0], z0), max(v[1], z1)) if v else (z0, z1)
# Backdrop pieces (connected parts of visual-only tiles) standing where the real city is get
# dropped whole, so no floating roofs or half buildings are left behind. Pieces beyond the real
# city (map edge, across open water) stay: there they are the only scenery.
dropped_dbg = []
if cell and backdrop.any() and os.environ.get("GW_BACKDROP", "1") != "0":   # GW_BACKDROP=0: keep the PS2 river backdrop as it was
    near = set()
    for (cx, cy) in cell:
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                near.add((cx + dx, cy + dy))
    bidx = np.where(backdrop & keep_t & ~is_water)[0]
    # Some river tiles carry a real, drivable road (London Bridge deck and its approaches): their
    # own floor collision. Pieces touching it are the road and its parapets, so they always stay.
    lod_floor = None
    fl = [gather(o, want_attrs=False) for o in collision if o.name.endswith("_floor_all_col") and tile_of(o) in lod]
    fl = [g["pos"] for g in fl if g is not None]
    if fl:
        fv = np.concatenate(fl)
        lod_floor = BVHTree.FromPolygons(fv.tolist(), [(i, i + 1, i + 2) for i in range(0, len(fv), 3)], all_triangles=True)
    if len(bidx):
        # connected pieces: triangles sharing a vertex (1 cm) within the same object
        vq = np.round(tri_w[bidx] * 100).astype(np.int64).reshape(-1, 3)
        vk = np.column_stack([np.repeat(tobj[bidx], 3), vq])
        _, vid = np.unique(vk, axis=0, return_inverse=True)
        vid = vid.reshape(-1, 3)
        lab = np.arange(vid.max() + 1)
        while True:
            tl = lab[vid].min(1)
            new = lab.copy()
            np.minimum.at(new, vid.ravel(), np.repeat(tl, 3))
            new = new[new]
            if np.array_equal(new, lab):
                break
            lab = new
        piece = lab[vid[:, 0]]
        raised_pending, bridge_pts = [], []   # rails/girders are kept only next to a real bridge structure
        tw = tri_w[bidx]
        samp = np.concatenate([tw, tw.mean(1, keepdims=True)], 1)  # corners + centroid
        cxy = np.floor(samp[:, :, :2] / OCC_CELL).astype(np.int64)
        for pc in np.unique(piece):
            sel = np.where(piece == pc)[0]
            cells = {tuple(c) for c in cxy[sel].reshape(-1, 2).tolist()}
            cov = sum(c in near for c in cells) / len(cells)
            bd_dbg["pieces"] += 1
            if cov < 0.5:
                bd_dbg["pieces_beyond_city"] = bd_dbg.get("pieces_beyond_city", 0) + 1
                bd_dbg["tris_beyond_city"] = bd_dbg.get("tris_beyond_city", 0) + len(sel)
                c0 = tw[sel].reshape(-1, 3)
                ext = c0.max(0) - c0.min(0)
                sv = np.linalg.svd(c0 - c0.mean(0), compute_uv=False) / np.sqrt(len(c0))
                pm = sorted({str(m) for m in tmat[bidx[sel]]})[:4]
                bd_dbg.setdefault("beyond_xy", []).append([round(float(c0[:, 0].mean()), 1), round(float(c0[:, 1].mean()), 1), len(sel), round(float(c0[:, 2].max()), 1),
                    round(float(c0[:, 2].min()), 1), [round(float(e), 1) for e in ext], [round(float(v), 2) for v in sv], tile_of(visual[int(tobj[bidx[sel][0]])]), pm])
            drop = cov >= BD_COVER
            if {str(m) for m in tmat[bidx[sel]]} & BACKDROP_DROP_MATS:
                keep_t[bidx[sel]] = False
                dropped_dbg.append(bidx[sel])
                bd_dbg["pieces_dropped"] += 1
                bd_dbg["tris_dropped"] += len(sel)
                continue
            if lod_floor is not None:
                # the road itself: most of the piece hugs the river tile's floor collision (a board
                # merely standing on it touches only along its bottom edge)
                c2 = tw[sel].reshape(-1, 3)
                c2 = c2[:: max(1, len(c2) // 60)]
                near_d = []
                for v in c2.tolist():
                    h = lod_floor.find_nearest(Vector(v), 6.0)
                    near_d.append(h[3] if h[0] is not None else 99.0)
                near_d = np.array(near_d)
                # on the road (a good share of it touching the surface) and nowhere higher than a parapet
                if (near_d < 0.4).mean() >= 0.4 and near_d.max() < 2.0:
                    bd_dbg["road_pieces_kept"] = bd_dbg.get("road_pieces_kept", 0) + 1
                    _c0 = tw[sel].reshape(-1, 3); bd_dbg.setdefault("kept_xy", []).append([round(float(_c0[:, 0].mean()), 1), round(float(_c0[:, 1].mean()), 1), len(sel), round(float(_c0[:, 2].min()), 1), round(float(_c0[:, 2].max()), 1), "road"])
                    continue
            if wb is not None and not drop:
                # bridges: mostly horizontal deck/arch faces spanning the water at bridge height
                tsel = tw[sel]
                # a bridge (or one span of it) runs out over open water: its middle is well away from
                # the real city. River boards and slabs lying alongside the embankment stay within a
                # stone's throw of it along their whole length.
                bxy = tsel.mean(1)[:, :2]
                ax = np.linalg.svd(bxy - bxy.mean(0), full_matrices=False)[2][0]
                proj = (bxy - bxy.mean(0)) @ ax
                span = float(np.ptp(proj))
                ends_ok = True
                if span > 20.0:
                    mid = bxy[np.abs(proj - (proj.min() + proj.max()) / 2) < 0.25 * span][:: 1][:40]
                    R = 4   # cells (20 m)

                    def by_city(x, y):
                        cx, cy = int(np.floor(x / OCC_CELL)), int(np.floor(y / OCC_CELL))
                        return any((cx + dx, cy + dy) in cell for dx in range(-R, R + 1) for dy in range(-R, R + 1))
                    if len(mid):
                        ends_ok = np.mean([by_city(x, y) for x, y in mid.tolist()]) < 0.7
                if not ends_ok:
                    bd_dbg["alongside_bank_dropped"] = bd_dbg.get("alongside_bank_dropped", 0) + 1
                cr = np.cross(tsel[:, 1] - tsel[:, 0], tsel[:, 2] - tsel[:, 0])
                ar = np.linalg.norm(cr, axis=1) / 2
                hz = np.abs(cr[:, 2]) > 0.7 * 2 * np.maximum(ar, 1e-9)
                # rails, girders, parapets: everything raised clear above open water at bridge height
                cen = tsel.mean(1)[:: max(1, len(tsel) // 40)]
                wz = []
                for v in cen.tolist():
                    h = wb.ray_cast(Vector(v), Vector((0, 0, -1)), 60.0)
                    if h[0] is not None:
                        wz.append(h[0].z)
                if os.environ.get("GW_DBG_PIECE"):
                    px, py = map(float, os.environ["GW_DBG_PIECE"].split(","))
                    cm = tsel.reshape(-1, 3).mean(0)
                    if abs(cm[0] - px) < float(os.environ.get("GW_DBG_R", "15")) and abs(cm[1] - py) < float(os.environ.get("GW_DBG_R", "15")):
                        print("DBGPIECE", len(sel), "cen", len(cen), "hits", len(wz), "wz", sorted(wz)[:3], sorted(wz)[-3:],
                              "z", float(tsel[:, :, 2].min()), float(tsel[:, :, 2].max()), "cov", cov, "ends_ok", ends_ok, "span", float(span), "hz", float(ar[hz].sum() / max(ar.sum(), 1e-9)))
                # the river sheet is split across chunks, so a long bridge may only be over this chunk's
                # part of it for a stretch: a sixth of its length over the water is enough
                # bridge faces: the side of a deck with its arches, standing in the river, up to ~20 m tall
                if ends_ok and len(wz) >= max(2, 0.5 * len(cen)) and span >= 20.0:
                    zf0, zf1 = float(tsel[:, :, 2].min()), float(tsel[:, :, 2].max())
                    w0f = float(np.median(wz))
                    if zf0 <= w0f + 1.5 and zf1 - zf0 < 20.0 and (ar.sum() == 0 or ar[hz].sum() < 0.3 * ar.sum()):
                        _c0 = tw[sel].reshape(-1, 3); bd_dbg.setdefault("kept_xy", []).append([round(float(_c0[:, 0].mean()), 1), round(float(_c0[:, 1].mean()), 1), len(sel), round(float(zf0), 1), round(float(zf1), 1), "face"])
                        raised_pending.append(sel)
                        continue
                if ends_ok and len(wz) >= max(2, 0.15 * len(cen)):
                    w0 = float(np.median(wz))
                    z0, z1 = float(tsel[:, :, 2].min()), float(tsel[:, :, 2].max())
                    # rails, girders, decks: low and long. Skyline boards stand tall.
                    if w0 + 3.0 < z0 < w0 + 12.0 and z1 < w0 + 30.0 and z1 - z0 < 8.0:   # decks/rails: <12 m up
                        bd_dbg["bridge_pieces_kept"] = bd_dbg.get("bridge_pieces_kept", 0) + 1
                        _c0 = tw[sel].reshape(-1, 3); bd_dbg.setdefault("kept_xy", []).append([round(float(_c0[:, 0].mean()), 1), round(float(_c0[:, 1].mean()), 1), len(sel), round(float(_c0[:, 2].min()), 1), round(float(_c0[:, 2].max()), 1), "rail"])
                        raised_pending.append(sel)
                        continue
                if ends_ok and ar.sum() > 0 and ar[hz].sum() >= 0.3 * ar.sum() and hz.sum() >= 2:
                    cen = tsel[hz].mean(1)
                    cen = cen[:: max(1, len(cen) // 40)]
                    over, dz = 0, []
                    for v in cen.tolist():
                        h = wb.ray_cast(Vector(v), Vector((0, 0, -1)), 60.0)
                        if h[0] is not None and v[2] - h[0].z > 2.0:
                            over += 1
                            dz.append(v[2] - h[0].z)
                    # decks sit a few metres above the river; anything higher is floating scenery
                    zr = float(tsel[:, :, 2].max() - tsel[:, :, 2].min())
                    # a deck with its arches is at most ~20 m from riverbed to parapet; taller is a skyline board
                    if over >= max(2, 0.25 * len(cen)) and float(np.median(dz)) < 20.0 and zr < 20.0:
                        bd_dbg["bridge_pieces_kept"] = bd_dbg.get("bridge_pieces_kept", 0) + 1
                        _c0 = tw[sel].reshape(-1, 3); bd_dbg.setdefault("kept_xy", []).append([round(float(_c0[:, 0].mean()), 1), round(float(_c0[:, 1].mean()), 1), len(sel), round(float(_c0[:, 2].min()), 1), round(float(_c0[:, 2].max()), 1), "bridge"])
                        bridge_pts.append(tsel.mean(1)[:, :2])
                        continue
            if not drop:
                # Beyond the real city the backdrop is the only scenery, but its big pieces are flat
                # silhouette boards and slabs that look broken up close. Keep only small details
                # (lamps, railings), ground-level paving, and the London Eye.
                c1 = tw[sel].reshape(-1, 3)
                e1 = c1.max(0) - c1.min(0)
                small = max(e1) <= 12.0 and c1[:, 2].min() < 10.0   # lamps, railings: on the ground, not left on a vanished roof
                ground = e1[2] < 1.0 and c1[:, 2].max() < 8.0
                landmark = bool({str(m) for m in tmat[bidx[sel]]} & LANDMARK_MATS)
                drop = not (small or ground or landmark)
                if not drop:
                    bd_dbg.setdefault("kept_xy", []).append([round(float(c1[:, 0].mean()), 1), round(float(c1[:, 1].mean()), 1), len(sel), round(float(c1[:, 2].min()), 1), round(float(c1[:, 2].max()), 1), "small" if small else "ground" if ground else "landmark"])
                if drop:
                    bd_dbg["boards_beyond_dropped"] = bd_dbg.get("boards_beyond_dropped", 0) + len(sel)
            roof_keep = None
            if drop and os.environ.get("GW_ROOFS") == "1":   # off: it left tree canopies and roof scraps floating
                # roofs: the playable tile often has only the walls and the backdrop tile the whole
                # building including its roof. Keep the backdrop's up-facing faces that sit on or above
                # the top of the real geometry in their cell: that is the missing roof, not a duplicate.
                tsel = tw[sel]
                cr = np.cross(tsel[:, 1] - tsel[:, 0], tsel[:, 2] - tsel[:, 0])
                ar = np.linalg.norm(cr, axis=1) / 2
                up = np.abs(cr[:, 2]) > 0.3 * 2 * np.maximum(ar, 1e-9)
                cc = np.floor(tsel.mean(1)[:, :2] / OCC_CELL).astype(np.int64).tolist()
                rz = np.array([cell.get(tuple(c), (0, 1e9))[1] for c in cc])
                tz = tsel[:, :, 2].min(1)
                roof_keep = up & (rz > 4.0) & (tz >= rz - 8.0) & (tz <= rz + 4.0) & (ar > 0.05)
                if roof_keep.any():
                    bd_dbg["roof_tris_kept"] = bd_dbg.get("roof_tris_kept", 0) + int(roof_keep.sum())
                else:
                    roof_keep = None
            if drop:
                dsel = sel if roof_keep is None else sel[~roof_keep]
                keep_t[bidx[dsel]] = False
                dropped_dbg.append(bidx[dsel])
                bd_dbg["pieces_dropped"] += 1
                bd_dbg["tris_dropped"] += len(sel)
        if raised_pending:
            bp = np.concatenate(bridge_pts) if bridge_pts else np.zeros((0, 2))
            for sel in raised_pending:
                c = tw[sel].mean(1)[:, :2]
                near_b = len(bp) and (np.linalg.norm(bp[None, :, :] - c[:: max(1, len(c) // 8), None, :], axis=2).min() < 15.0)
                if not near_b:
                    keep_t[bidx[sel]] = False
                    dropped_dbg.append(bidx[sel])
                    bd_dbg["rails_alone_dropped"] = bd_dbg.get("rails_alone_dropped", 0) + 1
if os.environ.get("GW_DEBUG_DROP"):
    # kept (non-water) and dropped backdrop triangles as two OBJ objects, in the GLB frame
    dpath = os.environ["GW_DEBUG_DROP"]
    with open(os.path.join(dpath, NAME + ".obj") if os.path.isdir(dpath) else dpath, "w") as fo:
        n, NL = 0, chr(10)
        dr = np.concatenate(dropped_dbg) if dropped_dbg else np.zeros(0, np.int64)
        kp = np.where(keep_t & ~is_water)[0]
        for name, ids in (("kept", kp), ("dropped", dr)):
            fo.write(f"o {name}{NL}")
            tp = tri_w[ids].reshape(-1, 3)
            fo.write("".join(f"v {a:.2f} {b:.2f} {c:.2f}{NL}" for a, b, c in tp.tolist()))
            fo.write("".join(f"f {n+k+1} {n+k+2} {n+k+3}{NL}" for k in range(0, len(tp), 3)))
            n += len(tp)
if river.any() and cell:
    crw = np.cross(tri_w[:, 1] - tri_w[:, 0], tri_w[:, 2] - tri_w[:, 0])
    arw = np.linalg.norm(crw, axis=1) / 2
    nzw = np.abs(crw[:, 2]) / np.maximum(2 * arw, 1e-9)
    zmx = tri_w[:, :, 2].max(1)
    R = int(np.ceil(CARD_NEAR / OCC_CELL))
    for i in np.where(river & ~backdrop & keep_t & ~is_water & (nzw < 0.3) & (arw >= CARD_MIN_AREA))[0]:
        card_dbg["cand"] += 1
        # Skyline boards rise straight out of the river: bottom edge at/below the water, top well
        # above it. Real riverside buildings stand on land; embankment walls are low.
        if len(wkeep):
            near = wb.find_nearest(Vector(tri_w[i].mean(0)), CARD_WATER_NEAR)
            if near[0] is not None:
                wz = near[0].z
                if tri_w[i, :, 2].min() < wz + 1.5 and zmx[i] > wz + 8.0:
                    keep_t[i] = False
                    cards_removed += 1
                    card_dbg["from_water"] += 1
                    continue
        # sample along the card's base: centroid and the three corners
        hits = []
        for p in list(tri_w[i]) + [tri_w[i].mean(0)]:
            cx, cy = int(np.floor(p[0] / OCC_CELL)), int(np.floor(p[1] / OCC_CELL))
            for dx in range(-R, R + 1):
                for dy in range(-R, R + 1):
                    v = cell.get((cx + dx, cy + dy))
                    if v:
                        hits.append(v[0])
        if not hits:
            card_dbg["no_real_geometry"] += 1      # edge of the map / mid-river: the card is the only scenery
            continue
        if zmx[i] - min(hits) <= CARD_RISE:
            card_dbg["low"] += 1                   # embankment walls, parapets
            continue
        keep_t[i] = False
        cards_removed += 1
deep = tri_w[:, :, 2].max(1) < FLOOR_MIN
reflection_tris += int((deep & keep_t).sum())
keep_t &= ~deep
keep_c = np.repeat(keep_t, 3)
pos, nrm, uv, col, mat = pos[keep_c], nrm[keep_c], uv[keep_c], col[keep_c], mat[keep_c]
nocol = nocol[keep_t]
tobj_k = tobj[keep_t]
river = river[keep_t]
backdrop = backdrop[keep_t]

if len(pos) == 0:   # the whole chunk was PS2 backdrop: nothing to place
    for ext in (".dae", ".meta.json"):
        if os.path.exists(os.path.join(SHAPE_DIR, NAME + ext)):
            os.remove(os.path.join(SHAPE_DIR, NAME + ext))
    print("CHUNK_OK", NAME, "empty (backdrop only)")
    sys.exit(0)
lo, hi = pos.min(0), pos.max(0)
origin = np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, 0.0], np.float32)
origin = np.round(origin, 2)
pos = pos - origin


def fmt(a, nd=4):
    return " ".join(f"{v:.{nd}f}".rstrip("0").rstrip(".") if v != 0 else "0" for v in a.ravel())


geoms = []  # (geom_id, xml)


def emit_geometry(gid, p, n, t, c, tri_mats):
    """p/n/t/c are per-corner arrays (3 per triangle); tri_mats one name per triangle."""
    parts = [p, n if n is not None else np.zeros_like(p)]
    if t is not None:
        parts.append(t)
    if c is not None:
        parts.append(c)
    key = np.round(np.hstack(parts), 5).astype(np.float32)
    uniq, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.ravel()
    U = len(uniq)
    off = 0
    P = uniq[:, off:off + 3]; off += 3
    N = uniq[:, off:off + 3]; off += 3
    TT = uniq[:, off:off + 2] if t is not None else None; off += 2 if t is not None else 0
    C = uniq[:, off:off + 4] if c is not None else None
    x = [f'<geometry id="{gid}" name="{gid}"><mesh>']

    def src(name, arr, params, nd):
        k = len(params)
        x.append(f'<source id="{gid}-{name}"><float_array id="{gid}-{name}-a" count="{len(arr) * k}">{fmt(arr, nd)}</float_array>'
                 f'<technique_common><accessor source="#{gid}-{name}-a" count="{len(arr)}" stride="{k}">'
                 + "".join(f'<param name="{q}" type="float"/>' for q in params) + "</accessor></technique_common></source>")

    src("pos", P, "XYZ", 3)
    if n is not None:
        src("nrm", N, "XYZ", 3)
    if TT is not None:
        src("uv", TT, "ST", 5)
    if C is not None:
        src("col", C, "RGBA", 3)
    x.append(f'<vertices id="{gid}-v"><input semantic="POSITION" source="#{gid}-pos"/></vertices>')
    tri_idx = inv.reshape(-1, 3)
    used = []
    for m in dict.fromkeys(tri_mats):
        sel = tri_idx[tri_mats == m]
        used.append(m)
        ins = f'<input semantic="VERTEX" source="#{gid}-v" offset="0"/>'
        if n is not None:
            ins += f'<input semantic="NORMAL" source="#{gid}-nrm" offset="0"/>'
        if TT is not None:
            ins += f'<input semantic="TEXCOORD" source="#{gid}-uv" offset="0" set="0"/>'
        if C is not None:
            ins += f'<input semantic="COLOR" source="#{gid}-col" offset="0" set="0"/>'
        x.append(f'<triangles material="{m}" count="{len(sel)}">{ins}<p>{" ".join(map(str, sel.ravel()))}</p></triangles>')
    x.append("</mesh></geometry>")
    geoms.append((gid, "".join(x), used, U))


def batches(tri_mat):
    """Split triangles (sorted by material) into runs of at most MAX_VERTS corners."""
    order = np.argsort(tri_mat, kind="stable")
    for s in range(0, len(order), MAX_VERTS // 3):
        yield order[s:s + MAX_VERTS // 3]


tri_mat = mat[0::3]
vis_nodes, col_nodes = [], []

# collision exclusions are decided on the source materials, before atlas renaming
cut = np.array([materials.get(m, {}).get("alpha_low", 0) > 0.15 for m in tri_mat])  # mostly see-through only
_t = pos.reshape(-1, 3, 3)
cut &= np.linalg.norm(np.cross(_t[:, 1] - _t[:, 0], _t[:, 2] - _t[:, 0]), axis=1) / 2 < CARD_AREA  # big flat cards stay solid
# Props you can drive up (skip ends, plank and trailer ramps): the game's box around them would be
# a wall at the foot of the slope, so they keep only their visible geometry as collision.
ramp_props = set()
skip_props = set()
SKIP_MAT = "gw_teg_3809"   # the builder's skip texture
poles = []        # tall thin props (lamp posts, traffic lights, beacons): build_level.py puts night lights on them
for o in visual:
    if not re.fullmatch(r"o\d+", o.name):
        continue
    _bb = [o.matrix_world @ Vector(c) for c in o.bound_box]
    _lo = [min(v[i] for v in _bb) for i in range(3)]; _hi = [max(v[i] for v in _bb) for i in range(3)]
    if 2.5 < _hi[2] - _lo[2] < 14 and max(_hi[0] - _lo[0], _hi[1] - _lo[1]) < 2.5:
        poles.append({"name": o.name, "mats": sorted({mat_id(s.material.name) for s in o.material_slots if s.material}),
                      "lo": [round(v, 2) for v in _lo], "hi": [round(v, 2) for v in _hi]})
    R = o.matrix_world.to_3x3()
    solid = [bool(sl.material) and not (materials.get(mat_id(sl.material.name), {}).get("alpha_cut")
                                        or materials.get(mat_id(sl.material.name), {}).get("alpha_blend"))
             for sl in o.material_slots] or [False]
    mw = o.matrix_world
    wz = [(mw @ v.co).z for v in o.data.vertices]
    base = min(wz) if wz else 0.0
    sl_area = 0.0
    for poly in o.data.polygons:
        if not solid[min(poly.material_index, len(solid) - 1)]:
            continue                            # foliage, railings: see-through, not drivable
        if min(wz[i] for i in poly.vertices) > base + 0.4:
            continue                            # a ramp starts on the ground (not a windscreen)
        n = (R @ poly.normal).normalized()
        if 0.7 < n.z < 0.985:                   # facing up, 10-45 degrees
            sl_area += poly.area * abs(R.determinant()) ** (2 / 3)
    if sl_area >= 1.0:
        ramp_props.add(o.name)
    if any(sl.material and mat_id(sl.material.name).startswith(SKIP_MAT) for sl in o.material_slots):
        ramp_props.add(o.name)          # skips: steep ends fail the slope test, but are always jumps
        skip_props.add(o.name)

# moveable lamp posts left the chunk, but still get their night lights (build_level.py)
for o in bpy.context.scene.objects:
    if o.type == "MESH" and o.name in MOVEABLE:
        _bb = [o.matrix_world @ Vector(c) for c in o.bound_box]
        _lo = [min(v[i] for v in _bb) for i in range(3)]; _hi = [max(v[i] for v in _bb) for i in range(3)]
        if 2.5 < _hi[2] - _lo[2] < 14 and max(_hi[0] - _lo[0], _hi[1] - _lo[1]) < 2.5:
            poles.append({"name": o.name, "mats": sorted({mat_id(s.material.name) for s in o.material_slots if s.material}),
                          "lo": [round(v, 2) for v in _lo], "hi": [round(v, 2) for v in _hi]})

cut |= nocol  # small props (bollards, poles, signs): drive-through, since static meshes cannot break
# On a ramp prop only the ramp itself is solid: drive up the plank and launch, rather than
# snagging on the skip's walls and contents or the trailer's side rails at the top.
ramp_idx = [k for k, o in enumerate(visual) if o.name in ramp_props]
if ramp_idx:
    _c = np.cross(_t[:, 1] - _t[:, 0], _t[:, 2] - _t[:, 0])
    _nz = np.abs(_c[:, 2]) / np.maximum(np.linalg.norm(_c, axis=1), 1e-9)
    on_ramp_prop = np.isin(tobj_k, ramp_idx)
    cut |= on_ramp_prop          # replaced below by one flat plane per ramp surface (+ curved lead-in)

# ---------------------------------------------------------------- atlases
# BeamNG has 8192 material slots; one material per PS2 texture would blow through that.
# Textures whose UVs stay inside 0..1 in this chunk are packed into per-chunk atlases.
tuv = uv.reshape(-1, 3, 2)
# PS2 meshes often use UVs offset by whole tiles (e.g. 3.1..3.9); shifting each triangle back by
# an integer is lossless and lets those textures join the atlas too.
suv = tuv - np.floor(tuv.min(1) + 0.02)[:, None, :]
tri_tiles = ((suv < -0.02) | (suv > 1.02)).any((1, 2))
# Textures used without tiling are candidates for the map-wide shared atlases planned by
# tools/global_layout.py (each texture stored once across the whole map). Their UVs are remapped
# into the shared page; anything not in the plan keeps its own (wrapping) texture.
atlases = {}
atlas_candidates = {}
for m in dict.fromkeys(tri_mat):
    info = materials.get(m, {})
    if m not in images or info.get("alpha_blend"):
        continue
    if tri_tiles[tri_mat == m].any():
        continue                                   # tiles: needs its own wrapping texture
    atlas_candidates[m] = "cut" if info.get("alpha_cut") else "opaque"

GL_PATH = os.path.join(os.path.dirname(TEX_DIR), "global_atlas.json")
GL = json.load(open(GL_PATH)) if os.path.exists(GL_PATH) else None
if GL:
    for m in atlas_candidates:
        r = GL["rects"].get(m)
        if not r:
            continue
        page = r["page"]
        W, H = GL["pages"][page]["size"]
        rx, ry, w, h = r["rect"]
        amat = "gw_gatlas_" + page
        materials[amat] = {"texture": f"gatlas_{page}.color.png", "atlas": True,
                           "alpha_cut": GL["pages"][page]["group"] == "cut", "alpha_blend": False, "double_sided": True}
        atlases.setdefault(page, {"material": amat, "file": f"gatlas_{page}.color.png", "size": [W, H], "rects": {}})["rects"][m] = r["rect"]
        ci = np.repeat(tri_mat == m, 3)
        uu = np.clip(suv.reshape(-1, 2)[ci], 0.0, 1.0)
        uv[ci] = np.stack([(rx + uu[:, 0] * w) / W, (ry + uu[:, 1] * h) / H], axis=1)
        mat[ci] = amat
    tri_mat = mat[0::3]
letters = "abcdefghijklmnopqrstuvwxyz"
def tag(i):
    return letters[i // 26 % 26] + letters[i % 26]

for i, sel in enumerate(batches(tri_mat)):
    ci = (sel[:, None] * 3 + np.arange(3)).ravel()
    emit_geometry(f"vis{tag(i)}", pos[ci], nrm[ci], uv[ci], col[ci] if has_col else None, tri_mat[sel])
    vis_nodes.append(len(geoms) - 1)

# ---------------------------------------------------------------- collision
# The game's own floor/wall/line collision is coarse and does not match the visuals (snags on
# ramps), so collision is the visible geometry itself, minus cut-out materials (foliage,
# railings), plus the game's prop boxes (lamp posts, bins, ...).
from mathutils.bvhtree import BVHTree

tri_pos = pos.reshape(-1, 3, 3)
vp = tri_pos[~cut]
e1, e2 = vp[:, 1] - vp[:, 0], vp[:, 2] - vp[:, 0]
cr = np.cross(e1, e2)
ln = np.linalg.norm(cr, axis=1)
good = ln > 1e-6                                   # drop degenerate triangles
vp, cr, ln = vp[good], cr[good], ln[good]
up = np.abs(cr[:, 2]) / ln > 0.6
cm = np.where(up, "gw_col_floor", "gw_col_wall").astype(object)

floor_game, boxes = [], []
kerbs_ramped = 0
for o in collision:
    g = gather(o, want_attrs=False)
    if g is None:
        continue
    if "_box" in o.name and not is_small_prop(o):
        if o.name.split("_")[0] in ramp_props:
            continue
        boxes.append(g["pos"] - origin)
    elif "_floor_" in o.name:
        floor_game.append(g["pos"] - origin)

if floor_game:  # world-space drivable floor triangles, used to derive the minimap/AI road network
    fdir = os.path.join(os.path.dirname(TEX_DIR), "floors")
    os.makedirs(fdir, exist_ok=True)
    np.save(os.path.join(fdir, NAME + ".npy"), (np.concatenate(floor_game) + origin).astype(np.float32))

# Only geometry a car can reach needs collision: drop roofs and upper facades, i.e. triangles
# whose lowest point is more than COL_REACH metres from any drivable floor of the game.
if floor_game:
    fv = np.concatenate(floor_game)
    fbvh = BVHTree.FromPolygons(fv.tolist(), [(i, i + 1, i + 2) for i in range(0, len(fv), 3)], all_triangles=True)
    low = vp[np.arange(len(vp)), vp[:, :, 2].argmin(1)]
    keep = np.array([fbvh.find_nearest(Vector(p), COL_REACH)[0] is not None for p in low.tolist()], bool)
    vp, cm = vp[keep], cm[keep]

    # Mountable kerbs: PS2 kerbs are sharp vertical steps that wreck BeamNG suspensions. Lean each
    # kerb face's collision into a shallow ramp on the road side (invisible; the visual kerb is
    # unchanged), so tyres roll up instead of hitting a wall.
    tz = vp[:, :, 2]
    span = tz.max(1) - tz.min(1)
    kerbs_ramped = 0
    for i in np.where((cm == "gw_col_wall") & (span > 0.03) & (span <= KERB_MAX))[0]:
        t = vp[i]
        n = np.cross(t[1] - t[0], t[2] - t[0])[:2]
        ln2 = float(np.hypot(n[0], n[1]))
        if ln2 < 1e-6:
            continue
        n = n / ln2
        zb = float(t[:, 2].min())
        c = t.mean(0)
        hits = []
        for s in (1.0, -1.0):
            h = fbvh.ray_cast(Vector((c[0] + s * n[0] * 0.5, c[1] + s * n[1] * 0.5, zb + 1.0)), Vector((0, 0, -1)), 3.0)
            hits.append(h[0].z if h[0] is not None else None)
        if hits[0] is None and hits[1] is None:
            # no walkable floor either side (central reservations often have none): the face
            # normal points away from the raised block, i.e. towards the road
            s = 1.0
        elif hits[1] is None or (hits[0] is not None and hits[0] < hits[1]):
            s = 1.0
        else:
            s = -1.0
        bottom = t[:, 2] < zb + 0.03
        if bottom.all() or not bottom.any():
            continue
        d = float(span[i]) * KERB_RAMP
        t[bottom, 0] += s * n[0] * d
        t[bottom, 1] += s * n[1] * d
        vp[i] = t
        cm[i] = "gw_col_floor"
        kerbs_ramped += 1
cps = [vp.reshape(-1, 3)]
cms = [cm]
for b in boxes:
    cps.append(b)
    cms.append(np.full(len(b) // 3, "gw_col_box", dtype=object))

# Ramp props collide only as one invisible hump each: it starts flat on the road, curves up to
# the ramp's top edge, runs flat across the prop (a skip's rim, a trailer bed) and comes down the far
# side (mirrored when that end is a ramp too). Drive over it slowly, or launch off the crest at
# speed. The prop itself (planks, rims, contents, rails) has no collision, so nothing can snag the
# car, and there's no edge to beach on or empty skip to drop into.
RAMP_EXIT = float(os.environ.get("GW_RAMP_EXIT", "0.5"))     # slope at the crest (about 27 degrees)
RAMP_WIDTH = float(os.environ.get("GW_RAMP_WIDTH", "3.0"))   # minimum hump width (m)
RAMP_MARGIN = 0.3    # hump top this much wider than the prop on each side
RAMP_SIDE = 1.0      # slope of the ramp's sides (45 degrees) down to the road
# skips stand on the pavement right beside the road: their hump hugs the skip (a car's wheels still
# fit on it), and its sides come down steeper and no further out than this, so cars driving past on
# the road don't clip the edge and flip
SKIP_WIDTH = float(os.environ.get("GW_SKIP_RAMP_WIDTH", "2.1"))
SKIP_MARGIN = 0.1
SKIP_SIDE = 2.0      # about 63 degrees
SKIP_FLARE = 0.4     # the sides reach at most this far out (m)
fillets = 0
ramp_info = {}
if ramp_idx:
    # the road under each hump: its ends must sit flush on the real ground, which is often sloped
    # or lower than the prop's own base (a skip on a pavement, a street on a hill); a hump started
    # at the prop's base height would stand up like a wall where it meets a lower road
    _gf = vp[cm == "gw_col_floor"].reshape(-1, 3)
    gbvh = BVHTree.FromPolygons(_gf.tolist(), [(i, i + 1, i + 2) for i in range(0, len(_gf), 3)],
                                all_triangles=True) if len(_gf) else None

    def ground_at(x, y, ztop, fallback):
        if gbvh is None:
            return fallback
        h = gbvh.ray_cast(Vector((float(x), float(y), ztop + 1.5)), Vector((0, 0, -1)), ztop + 1.5 - fallback + 4.0)
        return float(h[0].z) if h[0] is not None else fallback

    # walls a hump must not run into: buildings, railings, other props' boxes
    _wl = [vp[cm == "gw_col_wall"].reshape(-1, 3)] + [b.reshape(-1, 3) for b in boxes]
    _wl = np.concatenate(_wl) if sum(len(x) for x in _wl) else np.zeros((0, 3))
    wbvh = BVHTree.FromPolygons(_wl.tolist(), [(i, i + 1, i + 2) for i in range(0, len(_wl), 3)],
                                all_triangles=True) if len(_wl) else None

    under = np.zeros(len(vp), bool)
    for k in ramp_idx:
        ti = np.where((tobj_k == k) & (_nz > 0.7) & (_nz < 0.985))[0]
        allp = _t[tobj_k == k].reshape(-1, 3)
        if len(allp) == 0:
            continue
        base = float(allp[:, 2].min())
        nrm = _c[ti] / np.maximum(np.linalg.norm(_c[ti], axis=1, keepdims=True), 1e-9)
        nrm *= np.sign(nrm[:, 2:3])                          # all facing up
        used = np.zeros(len(ti), bool)
        ramps = []                                           # (uphill direction, top edge along it, height, run)
        for seed in np.argsort(-np.linalg.norm(_c[ti], axis=1)):   # biggest faces first
            if used[seed]:
                continue
            grp = (~used) & (nrm @ nrm[seed] > 0.98)              # one flat ramp surface
            used |= grp
            tp = _t[ti[grp]].reshape(-1, 3)
            if tp[:, 2].min() > base + 0.4:                       # must reach the road
                continue
            nn = nrm[grp].mean(0); nn /= np.linalg.norm(nn)
            gxy = -nn[:2] / nn[2]                                 # dz per metre in x, y
            slope = float(np.linalg.norm(gxy))
            if slope < 0.15:
                continue
            u = gxy / slope; w = np.array([-u[1], u[0]])
            # every face of this prop sloping the same way belongs to the same ramp (both planks)
            same = ((nrm[:, :2] @ u < 0) & (np.abs(nrm[:, :2] @ w) < 0.5 * np.linalg.norm(nrm[:, :2], axis=1) + 1e-6)
                    & (_t[ti][:, :, 2].min(1) <= base + 0.4))
            used |= same
            tp = _t[ti[same | grp]].reshape(-1, 3)
            sp, wp = tp[:, :2] @ u, tp[:, :2] @ w
            if (wp.max() - wp.min()) * (sp.max() - sp.min()) < 0.5:
                continue
            H = float(tp[:, 2].max()) - base
            if H < 0.2:
                continue
            ramps.append((u, float(sp.max()), H, max(2.0 * H / RAMP_EXIT, float(sp.max() - sp.min()))))
        if visual[k].name in skip_props:
            # a skip: hump along its length from its outline, up one end, flat over the top, down
            # the other, so it can be taken from either end and never dropped into
            xy = allp[:, :2]
            ev, evec = np.linalg.eigh(np.cov((xy - xy.mean(0)).T))
            u = evec[:, int(np.argmax(ev))]
            S = xy @ u
            H = float(allp[:, 2].max()) - base
            run = run_b = max(2.0 * H / RAMP_EXIT, 3.0)
            s_top, s_back = float(S.min()), float(S.max())
        elif ramps:
            u, s_top, H, run = max(ramps, key=lambda r: r[2])     # the main ramp sets the direction
            S = allp[:, :2] @ u
            opp = [r for r in ramps if float(r[0] @ u) < -0.8]
            if opp:                                              # far end is a ramp too: come down it
                s_back, run_b = max(-opp[0][1], s_top), opp[0][3]
            else:                                                # flat over the prop, then a gentle drop
                s_back, run_b = max(float(S.max()), s_top), max(1.5, H / 0.6)
        else:
            continue
        w = np.array([-u[1], u[0]])
        Wd = allp[:, :2] @ w
        is_skip = visual[k].name in skip_props
        margin, min_w = (SKIP_MARGIN, SKIP_WIDTH) if is_skip else (RAMP_MARGIN, RAMP_WIDTH)
        side_slope, flare = (SKIP_SIDE, SKIP_FLARE) if is_skip else (RAMP_SIDE, 1e9)
        w0 = float(Wd.min()) - margin; w1 = float(Wd.max()) + margin
        if w1 - w0 < min_w:
            wc = (w0 + w1) / 2; w0, w1 = wc - min_w / 2, wc + min_w / 2
        zt = base + H
        ws = list(np.linspace(w0, w1, max(3, int(np.ceil((w1 - w0) / 0.5)) + 1)))
        # the run follows the drop to the road at that end, and swings up to 32 degrees off the
        # prop's axis to miss a wall in the way (skips often stand at an angle beside a building);
        # with no room for a ramp in any direction, that end just ends
        mid_w = (w0 + w1) / 2
        rel = [wv - mid_w for wv in ws]
        ends = []
        pieces = [(s_top * u + mid_w * w, u, [(t, 1.0) for t in
                   list(np.arange(0.0, s_back - s_top - 0.25, 0.5)) + [max(s_back - s_top, 0.0)]])]
        for s0, out in ((s_top, -u), (s_back, u)):
            E = s0 * u + mid_w * w
            g_end = min(ground_at(*(s0 * u + wv * w), zt, base) for wv in (w0, w1))
            want = (max(2.0 * (zt - g_end) / RAMP_EXIT, 3.0) if visual[k].name in skip_props
                    else (run if s0 == s_top else run_b))
            best = None
            for ang in (0, 8, -8, 16, -16, 24, -24, 32, -32):
                a_ = np.radians(ang)
                d = np.array([out[0] * np.cos(a_) - out[1] * np.sin(a_), out[0] * np.sin(a_) + out[1] * np.cos(a_)])
                e = np.array([-d[1], d[0]])
                free = want
                if wbvh is not None:
                    # down the middle only: a pillar of the building beside it can clip the edge
                    for lat in (-0.6, 0.0, 0.6):
                        o = E + e * lat
                        hit = wbvh.ray_cast(Vector((float(o[0]), float(o[1]), g_end + 0.6)),
                                            Vector((float(d[0]), float(d[1]), 0.0)), want + 0.5)
                        # only a real wall stops a ramp (a building, rising well above the prop);
                        # planks and rubble baked into the street are cleared from under the hump
                        if hit[0] is not None and _wl[hit[2] * 3:hit[2] * 3 + 3, 2].max() > zt + 0.5:
                            free = min(free, hit[3] - 0.5)
                if best is None or free > best[0] + 0.5:
                    best = (free, d)
                if free >= want:
                    break
            free, d = best
            r = want if free >= want else (free if free >= 3.0 else 0.25)
            if r < 1.0:
                d = out
            ends.append([round(float(r), 1), int(round(np.degrees(np.arctan2(out[0] * d[1] - out[1] * d[0], out @ d))))])
            # rows from just inside the prop's end (overlapping the top, so a turned ramp leaves
            # no gap at its corner) out to the road: flat on the road, curving up to the top
            rows_ = [(-0.6, 1.0)] + [(r * (1 - j / 12), (j / 12) ** 2) for j in range(12, -1, -1)]
            pieces.append((E, d, rows_))
        tris = []
        for E, d, rows_ in pieces:
            e = np.array([-d[1], d[0]])
            # every point sits on the real ground under it, and the sides slope down to the road
            # instead of standing up as a wall: brushing the edge lifts a wheel, it doesn't stop the car
            grid = []
            for t, f in rows_:
                pts = []
                core = []
                for lv in rel:
                    q = E + d * t + e * lv
                    g = ground_at(*q, zt, base)
                    core.append(g - 0.03 + (zt + 0.03 - g) * f)
                    pts.append(np.r_[q, core[-1]])
                for side, i in ((-1, 0), (1, -1)):
                    q = E + d * t + e * rel[i]
                    # beside the prop itself the edge stands where you can see the prop's side
                    skirt = 0.05 if f >= 1.0 else min(max(core[i] - ground_at(*q, zt, base), 0.0) / side_slope,
                                                      flare) + 0.05
                    qo = q + e * side * skirt
                    p_ = np.r_[qo, min(ground_at(*qo, zt, base) - 0.03, core[i])]
                    pts = [p_] + pts if side < 0 else pts + [p_]
                grid.append(pts)
            # one-sided, every face pointing up (or outwards on the steep sides)
            for ra, rb in zip(grid[:-1], grid[1:]):
                for i in range(len(ra) - 1):
                    P = [ra[i], ra[i + 1], rb[i + 1], rb[i]]
                    for tri in ((P[0], P[1], P[2]), (P[0], P[2], P[3])):
                        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
                        ln_ = float(np.linalg.norm(n))
                        if ln_ < 1e-9:
                            continue
                        side_ = (sum(tri)[:2] / 3 - E) @ e
                        flip = n[2] < 0 if abs(n[2]) / ln_ > 0.2 else float(n[:2] @ e) * side_ < 0
                        tris += [tri[0], tri[2], tri[1]] if flip else list(tri)
            # nothing under the hump may poke through it: planks, rubble and kerbs inside its
            # footprint and no taller than the prop lose their collision (the hump is the surface)
            ts = [t for t, _ in rows_]
            _t2 = (vp[:, :, :2] - E) @ d; _l2 = (vp[:, :, :2] - E) @ e
            under |= ((_t2 >= min(ts) - 0.1) & (_t2 <= max(ts) + 0.1) & (_l2 >= rel[0] - 1.0) & (_l2 <= rel[-1] + 1.0)
                      & (vp[:, :, 2] <= zt + 0.3)).all(1)
        cps.append(np.array(tris, np.float32))
        cms.append(np.full(len(tris) // 3, "gw_col_floor", dtype=object))
        fillets += 1
        ramp_info[visual[k].name] = ends               # [run (m), turn (degrees)] at each end
    cps[0] = vp[~under].reshape(-1, 3)
    cms[0] = cm[~under]
cp = np.concatenate(cps); cmat = np.concatenate(cms)
col_tris = len(cmat)
for m in set(cmat):
    materials.setdefault(m, {"texture": None, "collision": True})
for i, sel in enumerate(batches(cmat)):
    ci = (sel[:, None] * 3 + np.arange(3)).ravel()
    emit_geometry(f"col{tag(i)}", cp[ci], None, None, None, cmat[sel])
    col_nodes.append(len(geoms) - 1)

# spawn candidates: large flat game-floor triangles that have open sky above them,
# with the height snapped to the visible road surface
spawn = []
if floor_game:
    fl = np.concatenate(floor_game).reshape(-1, 3, 3)
    a1, a2 = fl[:, 1] - fl[:, 0], fl[:, 2] - fl[:, 0]
    c2 = np.cross(a1, a2); area = np.linalg.norm(c2, axis=1) / 2
    nz = np.abs(c2[:, 2]) / np.maximum(np.linalg.norm(c2, axis=1), 1e-8)
    ok = np.where((nz > 0.98) & (area > 4))[0]
    top = ok[np.argsort(-area[ok])][:400]
    allv = tri_pos.reshape(-1, 3).tolist()
    bvh = BVHTree.FromPolygons(allv, [(i, i + 1, i + 2) for i in range(0, len(allv), 3)], all_triangles=True)
    for k in top:
        c = fl[k].mean(0)
        hit = bvh.ray_cast(Vector((c[0], c[1], c[2] + 3.0)), Vector((0, 0, -1)), 6.0)
        if hit[0] is None:
            continue
        z = hit[0].z
        if bvh.ray_cast(Vector((c[0], c[1], z + 0.3)), Vector((0, 0, 1)), 300.0)[0] is not None:
            continue                                       # roof / deck above: indoors or under a bridge
        spawn.append([round(float(c[0] + origin[0]), 2), round(float(c[1] + origin[1]), 2),
                      round(float(z), 2), round(float(area[k]), 1)])

# ---------------------------------------------------------------- write DAE
used_mats = sorted({m for g in geoms for m in g[2]})
x = ['<?xml version="1.0" encoding="utf-8"?>\n<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">',
     '<asset><contributor><authoring_tool>getaway convert_chunk.py</authoring_tool></contributor>'
     '<unit name="meter" meter="1"/><up_axis>Z_UP</up_axis></asset>', "<library_effects>"]
for m in used_mats:
    x.append(f'<effect id="{m}-fx"><profile_COMMON><technique sid="common"><lambert><diffuse><color>1 1 1 1</color></diffuse></lambert></technique></profile_COMMON></effect>')
x.append("</library_effects><library_materials>")
for m in used_mats:
    x.append(f'<material id="{m}" name="{m}"><instance_effect url="#{m}-fx"/></material>')
x.append("</library_materials><library_geometries>")
x += [g[1] for g in geoms]
x.append('</library_geometries><library_visual_scenes><visual_scene id="Scene" name="Scene">')


def node(name, gi):
    gid, _, used, _ = geoms[gi]
    bm = "".join(f'<instance_material symbol="{m}" target="#{m}"/>' for m in used)
    return (f'<node id="{name}" name="{name}" type="NODE"><instance_geometry url="#{gid}">'
            f'<bind_material><technique_common>{bm}</technique_common></bind_material></instance_geometry></node>')


x.append('<node id="base00" name="base00" type="NODE"><node id="start01" name="start01" type="NODE">')
for gi in vis_nodes:
    x.append(node(geoms[gi][0] + "2", gi))          # detail size 2: visible at all practical distances
for k, gi in enumerate(col_nodes):
    x.append(node(f"Colmesh{tag(k)}-1", gi))       # collision detail -1
x.append('</node><node id="detail2" name="detail2" type="NODE"/>')
if col_nodes:
    x.append('<node id="collision-1" name="collision-1" type="NODE"/>')
x.append('</node></visual_scene></library_visual_scenes><scene><instance_visual_scene url="#Scene"/></scene></COLLADA>\n')

if os.environ.get("GW_DEBUG_OBJ"):
    with open(os.environ["GW_DEBUG_OBJ"], "w") as fo:
        tp = (pos + origin).reshape(-1, 3)
        nl = chr(10)
        fo.write("".join(f"v {a:.2f} {b:.2f} {c:.2f}{nl}" for a, b, c in tp.tolist()))
        fo.write("".join(f"f {k+1} {k+2} {k+3}{nl}" for k in range(0, len(tp), 3)))
with open(os.path.join(SHAPE_DIR, NAME + ".dae"), "w", encoding="utf-8") as f:
    f.write("\n".join(x))

meta = {
    "name": NAME, "origin": [float(v) for v in origin],
    "bbox_min": [round(float(v), 2) for v in lo], "bbox_max": [round(float(v), 2) for v in hi],
    "visual_tris": int(len(tri_mat)), "collision_tris": int(col_tris),
    "vertex_colors": has_col, "small_props_no_collision": int(small_props), "moveable_props": len(MOVEABLE), "stingers_removed": len(stingers), "roadblocks_removed": len(roadblocks), "ramp_props": sorted(ramp_props), "skip_props": sorted(skip_props), "poles": poles, "ramp_fillets": fillets, "ramp_info": ramp_info, "reflection_tris_removed": reflection_tris, "water_tris_dropped": water_dropped, "backdrop_water_dropped": backdrop_water_dropped, "cards_removed": cards_removed, "card_dbg": card_dbg, "backdrop": bd_dbg, "kerbs_ramped": kerbs_ramped, "collision_kinds": col_kinds,
    "materials": materials, "used_materials": [m for m in used_mats if not m.startswith("gw_col_")],
    "atlases": atlases, "atlas_candidates": atlas_candidates, "spawn_candidates": spawn,
}
with open(os.path.join(SHAPE_DIR, NAME + ".meta.json"), "w") as f:
    json.dump(meta, f)
print("CHUNK_OK", NAME, "tris", len(tri_mat), "col", col_tris, "mats", len(used_mats),
      "atlased", sum(len(a["rects"]) for a in atlases.values()))
