"""Generate the BeamNG level files from the converted chunks.

Usage: python -I tools/build_level.py [--visible-collision] [spawnX spawnY]
Reads build/.../art/shapes/chunks/*.meta.json and writes materials, level objects and info.json.
"""
import json, os, sys, glob, math, uuid, shutil, subprocess, zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEVEL = "getaway_london"
LDIR = os.path.join(ROOT, "build", LEVEL, "levels", LEVEL)
CHUNKS = os.path.join(LDIR, "art", "shapes", "chunks")
VP = f"/levels/{LEVEL}/art/shapes/chunks"

args = [a for a in sys.argv[1:] if not a.startswith("--")]
COLLISION = "Visible Mesh" if "--visible-collision" in sys.argv else "Collision Mesh"
SPAWN_AT = (float(args[0]), float(args[1])) if len(args) >= 2 else (368.0, -171.0)

metas = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(CHUNKS, "*.meta.json")))]
if not metas:
    sys.exit("no converted chunks found")

# ------------------------------------------------------------------ materials
mats = {}
for m in metas:
    used = set(m.get("used_materials", m["materials"]))
    for k, v in m["materials"].items():
        if k in used or v.get("collision"):
            mats.setdefault(k, v)

# Textures ship as ready-made, mipmapped BC1/BC3 DDS so BeamNG has nothing to cook in-game.
# Sources: standalone (tiling) textures from the texture cache (upscaled copies win when present),
# atlases from build/atlases.
BLENDER = os.environ.get("GW_BLENDER") or shutil.which("blender") or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
TEXCACHE = os.path.join(ROOT, "build", "texcache")
TEXUP = os.path.join(ROOT, "build", "texcache_up")
if os.environ.get("GW_NO_HD") == "1":   # original PS2 textures only
    TEXUP = os.path.join(ROOT, "build", "_no_hd_")
ATLASES = os.path.join(ROOT, "build", "atlases")
TEXOUT = os.path.join(CHUNKS, "textures")
os.makedirs(TEXOUT, exist_ok=True)
# switching between HD and original textures: the DDS files are newer than either source, so
# throw them away when the mode changes
_mode = "orig" if os.environ.get("GW_NO_HD") == "1" else "hd"
_stamp = os.path.join(TEXOUT, ".texmode")
if (open(_stamp).read().strip() if os.path.exists(_stamp) else "hd") != _mode:
    for _f in os.listdir(TEXOUT):
        os.remove(os.path.join(TEXOUT, _f))
open(_stamp, "w").write(_mode)
ALPHA_REF = 100


def dds_name(png):
    return png[:-4] + ".dds"


def opacity_name(png):
    return png.replace(".color.png", "") + ".opacity.data.dds"


def needs_opacity(v):
    return bool(v.get("alpha_cut") or v.get("alpha_blend"))


sources = {}   # dds file name -> [source png, alpha ref, opacity dds name or ""]
upscaled = 0
for v in mats.values():
    f = v.get("texture")
    if not f or v.get("collision"):
        continue
    if v.get("atlas"):
        src = os.path.join(ATLASES, f)
    else:
        up = os.path.join(TEXUP, f)
        src = up if os.path.exists(up) else os.path.join(TEXCACHE, f)
    ref = ALPHA_REF if v.get("alpha_cut") else 0
    if dds_name(f) not in sources:
        upscaled += src.startswith(TEXUP)
        sources[dds_name(f)] = [src, 0, ""]
    e = sources[dds_name(f)]
    e[1] = max(e[1], ref)
    if needs_opacity(v):
        e[2] = opacity_name(f)
# Night facade glow (tools/build_glow.py): a glow map per facade texture, or per atlas page holding
# facade textures, black except on the facades: floodlit stone and lit windows. Facades come from tools/survey_facades.py:
# textures that sit almost entirely on upright faces.
GLOWDIR = os.path.join(ROOT, "build", "glow")
FACADE_STATS = os.path.join(ROOT, "build", "facades.json")
GLOW_NITS = float(os.environ.get("GW_GLOW_NITS", "200"))
NIGHT_AMB = float(os.environ.get("GW_NIGHT_AMBIENT", "1"))     # night sky glow and ambient light
facade = set()
facade_high = {}   # facade texture -> share of its wall area more than 3 m up (upper floors glow less)
if os.path.exists(FACADE_STATS):
    for k, (tot, vert, high) in json.load(open(FACADE_STATS)).items():
        if tot >= 20 and vert >= 0.8 * tot:
            facade.add("gw_" + k.replace(":", "_"))
            facade_high["gw_" + k.replace(":", "_")] = round(high / vert, 3) if vert else 0.5
# Floodlit landmarks: texture -> (glow colour, which parts glow, brightness in nits). The London Eye's
# wheel (white steel; its red band stays dark) glows cool blue-white, its capsules warm white.
FEATURES = {"gw_teg_7582_0": ([0.55, 0.72, 1.0], "bright", 900),
            "gw_teg_7584_0": ([1.0, 0.92, 0.8], "all", 700)}
# The Palace of Westminster floodlit gold, and Big Ben's clock faces lit warm white (10217 is the
# clock stage and belfry). Textures found by where they sit in the rip; all are used only there.
PALACE_GOLD = [1.0, 0.72, 0.36]
FEATURES["gw_teg_10217_0"] = (PALACE_GOLD, "clock", 400)
for _t in (10218, 10219, 10214, 10220, 10210, 10213, 17791, 17792, 17793, 17794, 17795, 17796,
           17694, 17695, 17263, 18074, 18075):
    FEATURES["gw_teg_%d_0" % _t] = (PALACE_GOLD, "flood", 400)
glow_for = {}      # colour texture file -> glow png file name
glow_nits = {}     # colour texture file -> brightness, when not GLOW_NITS
if facade or FEATURES:
    os.makedirs(GLOWDIR, exist_ok=True)
    atlas_rects, atlas_size = {}, {}
    for m in metas:
        for page in m.get("atlases", {}).values():
            atlas_rects.setdefault(page["file"], {}).update(page["rects"])
            atlas_size[page["file"]] = page["size"]
    gjobs = []
    stamp = max(os.path.getmtime(FACADE_STATS) if os.path.exists(FACADE_STATS) else 0,
                os.path.getmtime(os.path.join(ROOT, "tools", "build_glow.py")))
    for name, v in mats.items():
        f = v.get("texture")
        if not f or v.get("collision") or f in glow_for:
            continue
        if name in FEATURES and not v.get("atlas"):
            tint, mode, nits = FEATURES[name]
            up = os.path.join(TEXUP, f)
            src = up if os.path.exists(up) else os.path.join(TEXCACHE, f)
            if not os.path.exists(src):
                continue
            gname = f.replace(".color.png", "_glow.color.png")
            glow_for[f], glow_nits[f] = gname, nits
            out_png = os.path.join(GLOWDIR, gname)
            jstamp = os.path.getmtime(os.path.join(ROOT, "tools", "build_glow.py"))
            if not os.path.exists(out_png) or os.path.getmtime(out_png) < max(jstamp, os.path.getmtime(src)):
                gjobs.append({"src": src, "out": out_png, "tint": tint, "mode": mode})
            continue
        if v.get("alpha_cut") or v.get("alpha_blend"):
            continue                  # see-through textures (trees, railings, fences) never glow
        if v.get("atlas"):
            # facades, and floodlit landmarks packed into atlases (their colour and mode ride along)
            rects = [list(r) + [zlib.crc32(t.encode()) & 0xFFFF, facade_high.get(t, 0.5)]
                     + (list(FEATURES[t][:2]) if t in FEATURES else [])
                     for t, r in atlas_rects.get(f, {}).items() if t in facade or t in FEATURES]
            src, size = os.path.join(ATLASES, f), atlas_size.get(f)
        else:
            rects = None if name in facade else []
            up = os.path.join(TEXUP, f)
            src, size = (up if os.path.exists(up) else os.path.join(TEXCACHE, f)), None
        if rects == [] or not os.path.exists(src):
            continue
        gname = f.replace(".color.png", "_glow.color.png")
        glow_for[f] = gname
        out_png = os.path.join(GLOWDIR, gname)
        if not os.path.exists(out_png) or os.path.getmtime(out_png) < max(stamp, os.path.getmtime(src)):
            gjobs.append({"src": src, "out": out_png, "rects": rects, "size": size, "seed": zlib.crc32(name.encode()) & 0xFFFF,
                          "high": facade_high.get(name, 0.5)})
    if gjobs:
        N = 6
        procs = []
        for k in range(N):
            part = gjobs[k::N]
            if not part:
                continue
            jf = os.path.join(GLOWDIR, f"jobs{k}.json")
            json.dump(part, open(jf, "w"))
            procs.append(subprocess.Popen([BLENDER, "-b", "--factory-startup", "--python",
                                           os.path.join(ROOT, "tools", "build_glow.py"), "--", jf],
                                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
        for p_ in procs:
            o_ = p_.communicate()[0]
            if "GLOW_OK" not in o_:
                sys.exit("window glow maps failed: " + o_[-2000:])
    for f, gname in glow_for.items():
        sources[dds_name(gname)] = [os.path.join(GLOWDIR, gname), 0, ""]
print(f"window glow: {len(facade)} facade textures, {len(glow_for)} glow maps")

wanted = set(sources) | {e[2] for e in sources.values() if e[2]}
for f in os.listdir(TEXOUT):
    if f not in wanted and f != ".texmode":
        os.remove(os.path.join(TEXOUT, f))   # stale output from an earlier build


def stale(path, src):
    return not os.path.exists(path) or os.path.getmtime(path) < os.path.getmtime(src)


jobs = [(src, os.path.join(TEXOUT, d), ref, os.path.join(TEXOUT, op) if op else "")
        for d, (src, ref, op) in sorted(sources.items())
        if stale(os.path.join(TEXOUT, d), src) or (op and stale(os.path.join(TEXOUT, op), src))]
if jobs:
    jdir = os.path.join(ROOT, "build", "ddsjobs")
    os.makedirs(jdir, exist_ok=True)
    N = 6
    procs = []
    for k in range(N):
        part = jobs[k::N]
        if not part:
            continue
        jf = os.path.join(jdir, f"jobs{k}.txt")
        with open(jf, "w") as fh:
            fh.writelines(f"{a}\t{b}\t{c}\t{d}\n" for a, b, c, d in part)
        procs.append(subprocess.Popen([BLENDER, "-b", "--factory-startup", "--python",
                                       os.path.join(ROOT, "tools", "make_dds.py"), "--", jf],
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
    for p in procs:
        outp = p.communicate()[0]
        if "DDS_OK" not in outp:
            sys.exit("DDS encoding failed:\n" + outp[-2000:])
print(f"textures: {len(sources)} DDS ({len(jobs)} encoded now, {upscaled} from upscaled sources)")

ground_types = {"gw_col_floor": "ASPHALT", "gw_col_wall": "CONCRETE", "gw_col_line": "METAL", "gw_col_box": "CONCRETE"}
out = {}
for name, v in sorted(mats.items()):
    if v.get("collision"):
        out[name] = {"name": name, "mapTo": name, "class": "Material", "persistentId": str(uuid.uuid5(uuid.NAMESPACE_DNS, name)),
                     "Stages": [{"baseColorFactor": [0.5, 0.5, 0.5, 1]}, {}, {}, {}],
                     "groundType": ground_types.get(name, "ASPHALT"), "version": 1.5}
        continue
    st = {"vertColor": True, "roughnessFactor": 0.95, "metallicFactor": 0}
    if v.get("texture"):
        st["baseColorMap"] = f"{VP}/textures/{dds_name(v['texture'])}"
        if needs_opacity(v):
            st["opacityMap"] = f"{VP}/textures/{opacity_name(v['texture'])}"
    else:
        st["baseColorFactor"] = [0.6, 0.6, 0.6, 1]
    if v.get("texture") in glow_for:          # lit windows, shown only at night (see the City statics)
        st.update({"emissive": True, "instanceEmissive": True, "emissiveFactor": [1, 1, 1],
                   "emissiveIntensityNits": glow_nits.get(v["texture"], GLOW_NITS),
                   "emissiveMap": f"{VP}/textures/{dds_name(glow_for[v['texture']])}"})
    mat = {"name": name, "mapTo": name, "class": "Material", "persistentId": str(uuid.uuid5(uuid.NAMESPACE_DNS, name)),
           "Stages": [st, {}, {}, {}], "version": 1.5, "materialTag0": "getaway"}
    if v.get("double_sided"):
        mat["doubleSided"] = True
    if v.get("alpha_cut"):
        mat["alphaTest"] = True
        mat["alphaRef"] = 100
    elif v.get("alpha_blend"):
        mat["translucent"] = True
        mat["translucentBlendOp"] = "LerpAlpha"
        mat["translucentZWrite"] = False
    out[name] = mat
out["gw_ai_invisible"] = {"name": "gw_ai_invisible", "mapTo": "gw_ai_invisible", "class": "Material",
                          "persistentId": str(uuid.uuid5(uuid.NAMESPACE_DNS, "gw_ai_invisible")),
                          "Stages": [{"baseColorFactor": [1, 1, 1, 0], "opacityFactor": 0}, {}, {}, {}],
                          "alphaTest": True, "alphaRef": 255, "translucent": True,
                          "translucentBlendOp": "LerpAlpha", "translucentZWrite": False, "version": 1.5}
out["gw_ground"] = {"name": "gw_ground", "mapTo": "gw_ground", "class": "Material",
                    "persistentId": str(uuid.uuid5(uuid.NAMESPACE_DNS, "gw_ground")),
                    "Stages": [{"baseColorFactor": [0.22, 0.22, 0.22, 1], "roughnessFactor": 1}, {}, {}, {}],
                    "groundType": "ASPHALT", "version": 1.5}
json.dump(out, open(os.path.join(CHUNKS, "main.materials.json"), "w"), indent=1)

# ------------------------------------------------------------------ spawn point
cands = [c for m in metas for c in m["spawn_candidates"]]
near = [c for c in cands if math.hypot(c[0] - SPAWN_AT[0], c[1] - SPAWN_AT[1]) < 150]
if not near:
    near = sorted(cands, key=lambda c: math.hypot(c[0] - SPAWN_AT[0], c[1] - SPAWN_AT[1]))[:50]
# candidates are already filtered to open sky; take the biggest flat patch (a wide street/junction)
def pick(x, y, r=250):
    pool = [c for c in cands if math.hypot(c[0] - x, c[1] - y) < r] or            sorted(cands, key=lambda c: math.hypot(c[0] - x, c[1] - y))[:30]
    c = max(pool, key=lambda c: c[3])
    return [c[0], c[1], round(c[2] + 0.8, 2)]

spawn = pick(*SPAWN_AT, r=150)
# extra spawns spread over the map (x right/east, y up/north in BeamNG)
xs = [c[0] for c in cands]; ys = [c[1] for c in cands]
cx0, cx1, cy0, cy1 = min(xs), max(xs), min(ys), max(ys)
extra = {"West": (cx0 + (cx1 - cx0) * 0.12, (cy0 + cy1) / 2), "East": (cx0 + (cx1 - cx0) * 0.85, (cy0 + cy1) / 2),
         "North": ((cx0 + cx1) / 2, cy0 + (cy1 - cy0) * 0.8), "South": ((cx0 + cx1) / 2, cy0 + (cy1 - cy0) * 0.2)}
extra = {k: pick(*v) for k, v in extra.items()} if len(metas) > 50 else {}

WATER_Z = -3.2          # just below the lowest drivable floor (-2.9 m); fills gaps in the PS2 river sheets
ground_z = -6.0         # safety floor under everything (a car in a river gap sits in ~3 m of water)

# BeamNG's minimap/navigation assume a level roughly centred on the origin; the game's world is
# offset (about -2.9..+4.7 km east-west), so shift everything by OFFSET when writing the level.
bx0 = min(m["bbox_min"][0] for m in metas); bx1 = max(m["bbox_max"][0] for m in metas)
by0 = min(m["bbox_min"][1] for m in metas); by1 = max(m["bbox_max"][1] for m in metas)
OFFSET = [-round((bx0 + bx1) / 2 / 10) * 10, -round((by0 + by1) / 2 / 10) * 10, 0]
SIZE = int(2 ** math.ceil(math.log2(max(bx1 - bx0, by1 - by0))))


def sh(p):
    return [round(p[0] + OFFSET[0], 3), round(p[1] + OFFSET[1], 3)] + list(p[2:])


spawn = sh(spawn)
extra = {k: sh(v) for k, v in extra.items()}

# ------------------------------------------------------------------ level objects
main = os.path.join(LDIR, "main")
if os.path.isdir(main):
    shutil.rmtree(main)


def write_items(rel, objs):
    d = os.path.join(main, *rel)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "items.level.json"), "w") as f:
        for o in objs:
            f.write(json.dumps(o) + "\n")


def pid(s):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "getaway/" + s))


write_items([], [{"name": "MissionGroup", "class": "SimGroup", "persistentId": pid("mg"), "enabled": "1"}])
write_items(["MissionGroup"], [
    {"name": g, "class": "SimGroup", "persistentId": pid(g), "__parent": "MissionGroup"}
    for g in ("sky_and_sun", "PlayerDropPoints", "ground", "water", "City", "AIRoads", "NightLights", "BusStops", "StreetProps")])
write_items(["MissionGroup", "water"], [
    {"name": "thames", "class": "WaterPlane", "persistentId": pid("thames"), "__parent": "water",
     "position": [0, 0, WATER_Z], "baseColor": [62, 74, 58, 255], "underwaterColor": [60, 72, 55, 240],
     "clarity": 0.12, "cubemap": "BlueSkyCubemap", "depthGradientMax": 6,
     "depthGradientTex": "levels/Industrial/art/water/depthcolor_ramp.png",
     "rippleTex": "levels/Cliff/art/water/ripple3.dds", "foamTex": "core/art/water/foam.dds",
     "overallWaveMagnitude": 0.05, "overallRippleMagnitude": 0.6, "overallFoamOpacity": 0.5,
     "reflectivity": 0.45, "reflectTexSize": 512, "gridSize": 220, "gridElementSize": 0.8,
     "specularPower": 50, "viscosity": 0.001, "waterFogDensity": 0.35, "wetDarkening": 0.3, "wetDepth": 0.5,
     "fullReflect": False}])

# Invisible decal roads along the street centrelines: BeamNG builds its navgraph (minimap,
# navigation, AI traffic) from drivable DecalRoads. The hand-edited network (ai_roads.json, from
# the road editor) wins over the traced one; each road's class sets how much the AI prefers it.
sys.path.insert(0, os.path.join(ROOT, "tools"))
import ai_roads
net, road_src = ai_roads.load()
roads = [r for r in ai_roads.fill_heights(net)["roads"] if len(r["nodes"]) >= 2]
write_items(["MissionGroup", "AIRoads"], [
    dict({"name": f"airoad_{i}", "class": "DecalRoad", "persistentId": pid(f"airoad{i}"), "__parent": "AIRoads",
          "position": sh(r["nodes"][0][:3]), "improvedSpline": True, "overObjects": True,
          "material": "gw_ai_invisible", "nodes": [sh(n) for n in r["nodes"]], "breakAngle": 3,
          "textureLength": 5, "renderPriority": 10}, **ai_roads.decal_props(r))
    for i, r in enumerate(roads)])
print("ai roads", len(roads), "from", {"edited": "your road editor edits", "default": "the shipped hand-corrected network"}.get(road_src, "the traced network"))

# Bus routes (tools/bus_routes.json, laid out by tools/bus_routes.py): stop triggers, buslines and
# the bus scenario BeamNG's bus mode needs; they show up as Bus Route missions in freeroam.
import bus_routes
bus_plans = bus_routes.plan(roads)
write_items(["MissionGroup", "BusStops"], bus_routes.write_level(
    LDIR, bus_plans, sh, pid, LEVEL, os.path.join(LDIR, "getaway_london_preview.png")))
print("bus routes", len(bus_plans), "(both directions),", sum(len(p["stops"]) for p in bus_plans), "stops")

# Night lighting (tools/night_lights.py): lamps, beacons, signals and shop-window glow, all tagged
# nightLight so BeamNG switches them on at dusk and off at dawn.
import night_lights
lights, lcount = night_lights.build(metas, roads, net.get("grid"), os.path.join(ROOT, "build", "roads_map.png"))
write_items(["MissionGroup", "NightLights"], [
    dict(l, name=f"nl_{i}", persistentId=pid(f"nl{i}"), __parent="NightLights", position=sh(l["position"]))
    for i, l in enumerate(lights)])
print("night lights", len(lights), lcount)
write_items(["MissionGroup", "sky_and_sun"], [
    {"name": "theLevelInfo", "class": "LevelInfo", "persistentId": pid("li"), "__parent": "sky_and_sun",
     "canvasClearColor": [0.6, 0.7, 0.8, 1], "fogAtmosphereHeight": 400, "fogColor": [0.62, 0.66, 0.72, 1],
     "fogDensity": 0.0006, "globalEnviromentMap": "BNG_Sky_02_cubemap", "gravity": -9.81, "visibleDistance": 1500},
    {"name": "sunsky", "class": "ScatterSky", "persistentId": pid("sky"), "__parent": "sky_and_sun",
     "position": [0, 0, 100], "azimuth": 200, "brightness": 1, "shadowDistance": 800, "shadowSoftness": 0.2,
     "texSize": 2048,
     "ambientScaleGradientFile": "art/sky_gradients/default/gradient_ambient.png",
     "colorizeGradientFile": "art/sky_gradients/default/gradient_colorize.png",
     "fogScaleGradientFile": "art/sky_gradients/default/gradient_fog.png",
     "sunScaleGradientFile": "art/sky_gradients/default/gradient_sunscale.png",
     # Night, set up like BeamNG's own night city (glow_city): no night gradient files, which would
     # override these colours, and no night cubemap, so the sky itself shows nightColor: a deep
     # dusk navy, which also lights the streets dimly between the sodium-orange lamps, with a warm
     # haze low down (the fog) from street and building light. GW_NIGHT_AMBIENT scales it (1 = default).
     "useNightCubemap": False,
     "nightColor": [round(NIGHT_AMB * c, 3) for c in (0.14, 0.18, 0.30)] + [1],
     "nightFogColor": [round(NIGHT_AMB * c, 3) for c in (0.42, 0.30, 0.20)] + [1],
     "moonEnabled": True, "moonMat": "Moon_Glow_Mat", "moonScale": 0.05, "moonLightColor": [0.55, 0.6, 0.75, 1]},
    {"name": "tod", "class": "TimeOfDay", "persistentId": pid("tod"), "__parent": "sky_and_sun",
     "position": [0, 0, 0], "axisTilt": 23, "dayLength": 1200, "play": False, "startTime": 0.15, "time": 0.15},
])
write_items(["MissionGroup", "PlayerDropPoints"], [
    {"name": "spawn_city", "class": "SpawnSphere", "persistentId": pid("spawn"), "__parent": "PlayerDropPoints",
     "position": spawn, "dataBlock": "SpawnSphereMarker", "enabled": "1", "radius": 1, "sphereWeight": "1",
     "rotationMatrix": [1, 0, 0, 0, 1, 0, 0, 0, 1], "spawnClass": "Player"}] + [
    {"name": f"spawn_{k.lower()}", "class": "SpawnSphere", "persistentId": pid("spawn" + k), "__parent": "PlayerDropPoints",
     "position": p, "dataBlock": "SpawnSphereMarker", "enabled": "1", "radius": 1, "sphereWeight": "1",
     "rotationMatrix": [1, 0, 0, 0, 1, 0, 0, 0, 1], "spawnClass": "Player"} for k, p in extra.items()])
write_items(["MissionGroup", "ground"], [
    {"name": "safety_ground", "class": "GroundPlane", "persistentId": pid("gp"), "__parent": "ground",
     "position": [0, 0, ground_z], "material": "gw_ground", "squareSize": 128, "scaleU": 64, "scaleV": 64}])
write_items(["MissionGroup", "City"], [
    {"name": m["name"], "class": "TSStatic", "persistentId": pid(m["name"]), "__parent": "City",
     "position": sh(m["origin"]), "shapeName": f"{VP}/{m['name']}.dae",
     "collisionType": COLLISION, "decalType": COLLISION,
     # BeamNG sets instanceColor to nightEmissiveColor at night and back to black by day; the
     # window-glow materials (instanceEmissive) multiply their glow by it
     "instanceColor": [0, 0, 0, 1], "nightEmissive": "1", "nightEmissiveColor": "1 1 1"}
    for m in metas])

# ------------------------------------------------------------------ street props
# With a "Real physics" prop level (GW_PROP_MODE=physics1..3) the lamp posts, bollards, railings and
# cones props_mod.py placed, up to that level's tier (props.py), are left out of the chunks. Each
# place gets a static stand-in (gwp_<n>, no collision), and getaway_props.json lists them for the
# script that swaps in the moveable props near the player (tools/mod/lua/ge/extensions/getawayLondon/props.lua).
PROP_MODE = os.environ.get("GW_PROP_MODE", "physics1")
PROP_LEVEL = 3 if PROP_MODE == "physics" else int(PROP_MODE[-1]) if PROP_MODE.startswith("physics") and PROP_MODE[-1:].isdigit() else 0
PROPS = os.path.join(ROOT, "build", "props")
PSHAPES = os.path.join(LDIR, "art", "shapes", "props")
PJSON = os.path.join(LDIR, "getaway_props.json")
shutil.rmtree(PSHAPES, ignore_errors=True)
if os.path.exists(PJSON):
    os.remove(PJSON)
nprops = 0
if PROP_LEVEL and os.path.exists(os.path.join(PROPS, "placements.json")):
    pl = json.load(open(os.path.join(PROPS, "placements.json")))
    shutil.copytree(os.path.join(PROPS, "shapes"), PSHAPES)
    PVP = f"/levels/{LEVEL}/art/shapes/props"
    pm = {}
    for f in glob.glob(os.path.join(PSHAPES, "*.materials.json")):
        for k, m in json.load(open(f)).items():
            for st in m["Stages"]:
                if "baseColorMap" in st:
                    st["baseColorMap"] = f"{PVP}/{st['baseColorMap']}"
            m["persistentId"] = str(uuid.uuid5(uuid.NAMESPACE_DNS, k))
            pm[k] = m
        os.remove(f)
    json.dump(pm, open(os.path.join(PSHAPES, "main.materials.json"), "w"), indent=1)
    items, places = [], []
    tier = lambda k: pl["kinds"].get(k, {}).get("tier", 1)
    for i, (kid, x, y, z, yaw, _chunk, _obj) in enumerate((c for c in pl["copies"] if tier(c[0]) <= PROP_LEVEL), 1):
        c, s_ = math.cos(yaw), math.sin(yaw)
        items.append({"name": f"gwp_{i}", "class": "TSStatic", "persistentId": pid(f"gwp{i}"), "__parent": "StreetProps",
                      "position": sh([x, y, z]), "rotationMatrix": [c, s_, 0, -s_, c, 0, 0, 0, 1],
                      "shapeName": f"{PVP}/{kid}.dae", "collisionType": "None", "decalType": "None"})
        places.append([kid] + sh([x, y, z]) + [yaw])
    write_items(["MissionGroup", "StreetProps"], items)
    json.dump({"kinds": {k: v for k, v in pl["kinds"].items() if tier(k) <= PROP_LEVEL}, "copies": places}, open(PJSON, "w"))
    nprops = len(places)
print(f"street props: {PROP_MODE}" + (f", {nprops} moveable" if nprops else ""))

# ------------------------------------------------------------------ info.json
info = {
    "title": "The Getaway: London",
    "description": "Central London converted from The Getaway (PS2) world geometry. Personal use only.",
    "previews": ["getaway_london_preview.png"],
    "size": [SIZE, SIZE],
    "biome": "City",
    "roads": "London streets",
    "suitablefor": "Exploring, city driving",
    "authors": "Converted locally",
    "isAuxiliary": False,
    "roadRules": {"rightHandDrive": True},
    "defaultSpawnPointName": "spawn_city",
    "spawnPoints": [{"translationId": "West End", "objectname": "spawn_city", "preview": "getaway_london_preview.png"}] + [
        {"translationId": f"{k} side", "objectname": f"spawn_{k.lower()}", "preview": "getaway_london_preview.png"} for k in extra],
}
json.dump(info, open(os.path.join(LDIR, "info.json"), "w"), indent=2)

# ------------------------------------------------------------------ game scripts
# tools/mod holds the mod's own Lua (London taxis in the AI traffic); copied as-is into the mod
MODSRC = os.path.join(ROOT, "tools", "mod")
for d, _, fs in os.walk(MODSRC):
    for f in fs:
        dst = os.path.join(ROOT, "build", LEVEL, os.path.relpath(os.path.join(d, f), MODSRC))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(d, f), dst)

tris = sum(m["visual_tris"] for m in metas)
print("offset", OFFSET, "size", SIZE, "extra spawns", extra)
print(f"chunks {len(metas)}  tris {tris}  materials {len(out)}  spawn {spawn}  ground_z {ground_z}  collision '{COLLISION}'")
