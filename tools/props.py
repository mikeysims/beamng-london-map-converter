"""Street props that become moveable BeamNG objects (lamp posts, bollards, railings, cones).

The rip stores every prop copy as its own mesh, baked into world space, but the copies of one design
share their vertex order, so each copy's position and turn can be solved exactly from the design's
reference mesh (props_scan.py). props_mod.py writes the props mod: one BeamNG prop per design, with a
node-and-beam frame that bends and snaps off its base. With the "Real physics" prop setting the map
leaves these copies out of its chunks and places static stand-ins instead; a script in the map
swaps the ones near the player for the moveable props (getawayLondon/props.lua).

A design is recognised by its texture(s) and vertex count. Plain Python only.
"""
import re

# id, what it is, (texture material ids, vertex count), family, mass (kg), break-off force (N), tier
#   pole:   lamp posts and bollards, anchored at the foot, bend and snap off
#   panel:  railing panels, anchored at both ends of the foot
#   free:   loose objects that just sit on the ground (cones)
# tier: the lowest "Real physics" level that makes the design moveable
#   1: bollards and cones   2: also the smaller lamp posts and railings   3: also the big street lamps
# Below its tier a big street lamp stays solid and the rest are drive-through.
KINDS = [
    ("gl_lamp_modern",   "Street lamp (arm)",          (("gw_teg_16180_0",), 117), "pole",  350, 70000, 3),
    ("gl_lamp_double",   "Street lamp (double arm)",   (("gw_teg_16180_0",), 164), "pole",  400, 80000, 3),
    ("gl_lamp_heritage", "Heritage lamp post",         (("gw_teg_16180_0",), 142), "pole",  300, 60000, 2),
    ("gl_lamp_slim",     "Lamp post (slim)",           (("gw_teg_16180_0",), 154), "pole",  220, 50000, 2),
    ("gl_lamp_post",     "Lamp post",                  (("gw_teg_3691_0",), 89),   "pole",  250, 55000, 2),
    ("gl_lamp_triple",   "Lamp post (three lamps)",    (("gw_teg_3691_0",), 177),  "pole",  300, 60000, 2),
    ("gl_lamp_tall",     "Lamp post (tall)",           (("gw_teg_3691_0",), 153),  "pole",  320, 65000, 3),
    ("gl_bollard_iron",  "Bollard (cast iron)",        (("gw_teg_16180_0",), 51),  "pole",  150, 45000, 1),
    ("gl_bollard_granite", "Bollard (granite)",        (("gw_teg_8417_0",), 26),   "pole",  250, 70000, 1),
    ("gl_bollard_stone", "Bollard (stone)",            (("gw_teg_6803_0",), 29),   "pole",  200, 65000, 1),
    ("gl_keep_left",     "Keep-left bollard",          (("gw_teg_6431_0",), 65),   "pole",   25, 6000, 1),
    ("gl_railing_a",     "Pedestrian railing",         (("gw_teg_6893_0",), 33),   "panel",  35, 25000, 2),
    ("gl_railing_b",     "Pedestrian railing (tall)",  (("gw_teg_6893_0",), 53),   "panel",  40, 25000, 2),
    ("gl_railing_c",     "Railing panel",              (("gw_teg_6808_0",), 51),   "panel",  35, 25000, 2),
    ("gl_railing_d",     "Railing (long)",             (("gw_teg_19059_0",), 16),  "panel",  45, 30000, 2),
    ("gl_cone",          "Traffic cone",               (("gw_teg_17310_0",), 106), "free",    4, 0, 1),
]
BY_KEY = {k[2]: k for k in KINDS}
TIER = {k[0]: k[6] for k in KINDS}
PROP_MODES = ("solid", "passthrough", "physics1", "physics2", "physics3")
CONE_GAP = 6.0       # cones closer than this (m) to a kept cone are left out with Real physics
CHAIN = 3            # railing panels joined end to end become one prop of up to this many panels
BY_ID = {k[0]: k for k in KINDS}
N_SAMPLES = 12       # vertices per copy used to solve its placement
FIT_TOL = 0.03       # a copy fits its design if every sample lands within 3 cm


def level_of(mode):
    """Real physics level (0 = off) of a prop setting; plain "physics" (v1.4 builds) is level 3."""
    if mode == "physics":
        return 3
    return int(mode[-1]) if mode.startswith("physics") and mode[-1].isdigit() else 0


def base_kind(kid):
    """gl_railing_a_x3 -> gl_railing_a"""
    return re.sub(r"_x\d+$", "", kid)


def mat_id(name):
    """Same naming as convert_chunk.py: teg:16180:0.001 -> gw_teg_16180_0."""
    base = name.split(".")[0]
    return "gw_" + re.sub(r"[^A-Za-z0-9]+", "_", base).strip("_")


def key_of(mat_names, nverts):
    return (tuple(sorted({mat_id(m) for m in mat_names if m})), int(nverts))


def sample_idx(n):
    """Fixed vertex indices spread through a mesh of n vertices."""
    return sorted({round(i * (n - 1) / (N_SAMPLES - 1)) for i in range(N_SAMPLES)})
