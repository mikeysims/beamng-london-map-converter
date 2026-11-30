"""Build the Getaway London BeamNG map from the original GLB rip.

Used by the window (tools/gw_builder.py) and also runnable on its own:
  python tools/pipeline.py --source thegetaway-world.zip [--pack SCUS-97133.zip] [--no-hd]
                           [--props solid|passthrough|physics1|physics2|physics3] [--no-stingers] [--no-roadblocks] [--no-backdrop-cleanup]
                           [--blender PATH] [--beamng PATH] [--jobs 6] [--no-install]

Needs Python 3.9+ and Blender 4.2 or newer (tested with 5.2). Everything else is in tools/.

Steps (each one skips itself when its output is already up to date):
  1 source      unpack big*.glb from the zip into source/
  2 occupancy   where the real city is (5 m grid per chunk)
  3 first pass  convert every chunk once: extracts textures, drivable floors, atlas candidates
  4 hd          HD textures: match the PCSX2 texture pack by content, AI-upscale the rest
  5 atlases     plan and paint the shared texture atlases
  6 props       moveable street props: find every lamp post, bollard, railing and cone, build the props mod
  7 convert     convert every chunk with the chosen options
  8 roads       AI / minimap road network from the drivable floor (hand edits: tools/road_editor.py)
  9 facades     which textures are building facades (lit windows at night)
 10 aerial      top-down road texture tiles for the road editor's overlay (once; about 10 minutes)
 11 level       BeamNG level files, DDS textures, night lights and window glow
 12 install     link the mod into BeamNG's mods folder and clear BeamNG's cache for the map
"""
import os, sys, glob, json, shutil, subprocess, threading, time, zipfile, argparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
BUILD = os.path.join(ROOT, "build")
SOURCE = os.path.join(ROOT, "source")
LEVEL = "getaway_london"
MOD = os.path.join(BUILD, LEVEL)
PROPS_MOD = os.path.join(BUILD, "getaway_props")      # the moveable street props (tools/props.py)
PROPS = os.path.join(BUILD, "props")
# street props: solid, drive-through, or moveable near you at three levels (tools/props.py tiers):
#   physics1 bollards and cones, physics2 also small lamp posts and railings, physics3 everything
PROP_MODES = ("solid", "passthrough", "physics1", "physics2", "physics3")
CHUNKS = os.path.join(MOD, "levels", LEVEL, "art", "shapes", "chunks")
TEXCACHE = os.path.join(BUILD, "texcache")
TEXUP = os.path.join(BUILD, "texcache_up")
IS_WIN, IS_MAC = os.name == "nt", sys.platform == "darwin"
ESRGAN_DIR = os.path.join(TOOLS, "realesrgan")
ESRGAN = os.path.join(ESRGAN_DIR, "realesrgan-ncnn-vulkan" + (".exe" if IS_WIN else ""))
# official Real-ESRGAN ncnn-vulkan build (BSD-3-Clause, by Xintao Wang), fetched on first use
ESRGAN_URL = ("https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-"
              + ("windows" if IS_WIN else "macos" if IS_MAC else "ubuntu") + ".zip")
NO_WINDOW = 0x08000000 if IS_WIN else 0   # CREATE_NO_WINDOW: no console flashing per Blender run

DEFAULTS = {
    "source": "", "pack": "", "blender": "", "beamng": "",
    "hd": True, "upscale_rest": True, "prop_mode": "physics1", "stingers": True, "roadblocks": True,
    "backdrop_cleanup": True, "jobs": max(1, min(6, (os.cpu_count() or 4) - 2)), "install": True,
}


class Cancelled(Exception):
    pass


HOME = os.path.expanduser("~")
STEAM_ROOTS = [os.path.join(HOME, p) for p in (".steam/steam", ".local/share/Steam",
                                                ".var/app/com.valvesoftware.Steam/data/Steam",
                                                "Library/Application Support/Steam")]


def find_blender():
    cands = []
    if IS_WIN:
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
            if base:
                cands += glob.glob(os.path.join(base, "Blender Foundation", "Blender*", "blender.exe"))
                cands += glob.glob(os.path.join(base, "Steam", "steamapps", "common", "Blender", "blender.exe"))
    elif IS_MAC:
        for apps in ("/Applications", os.path.join(HOME, "Applications")):
            cands += glob.glob(os.path.join(apps, "Blender*.app", "Contents", "MacOS", "Blender"))
    else:
        cands += glob.glob(os.path.join(HOME, "blender*", "blender")) + glob.glob("/opt/blender*/blender")
        cands += [p for p in ("/snap/bin/blender",) if os.path.exists(p)]
    for s in STEAM_ROOTS:
        cands += glob.glob(os.path.join(s, "steamapps", "common", "Blender", "blender"))
        cands += glob.glob(os.path.join(s, "steamapps", "common", "Blender", "Blender.app", "Contents", "MacOS", "Blender"))
    cands += [p for p in (shutil.which("blender"),) if p]

    def ver(p):
        import re
        m = re.search(r"[Bb]lender[ -]?(\d+)\.(\d+)", p)
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    cands = sorted(set(cands), key=ver, reverse=True)
    return cands[0] if cands else ""


def find_beamng():
    """BeamNG's user folder (the one holding mods/). Windows, native Linux, or Steam Proton on Linux.
    BeamNG has no macOS version: build there with install off and copy build/getaway_london over."""
    bases = []
    if IS_WIN:
        bases.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "BeamNG", "BeamNG.drive"))
    elif not IS_MAC:
        bases.append(os.path.join(HOME, ".local", "share", "BeamNG", "BeamNG.drive"))
        bases.append(os.path.join(HOME, ".local", "share", "BeamNG.drive"))
        for s in STEAM_ROOTS:
            bases.append(os.path.join(s, "steamapps", "compatdata", "284160", "pfx", "drive_c", "users",
                                      "steamuser", "AppData", "Local", "BeamNG", "BeamNG.drive"))
    for base in bases:
        cur = os.path.join(base, "current")
        if os.path.isdir(cur):
            return cur
        vers = sorted(glob.glob(os.path.join(base, "[0-9]*")))
        if vers:
            return vers[-1]
    return ""


def open_folder(path):
    if IS_WIN:
        os.startfile(path)
    else:
        subprocess.Popen(["open" if IS_MAC else "xdg-open", path])


def fetch_esrgan(log):
    """Download the official Real-ESRGAN ncnn-vulkan build for this OS into tools/realesrgan."""
    import urllib.request, io
    log(f"hd textures: downloading Real-ESRGAN (about 45 MB) from {ESRGAN_URL}")
    data = urllib.request.urlopen(ESRGAN_URL, timeout=120).read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [m.filename for m in z.infolist() if not m.filename.endswith("/")]
        tops = {n.split("/", 1)[0] for n in names}
        strip = len(tops) == 1 and all("/" in n for n in names)   # zip with one top-level folder
        for m in z.infolist():
            name = m.filename.split("/", 1)[1] if strip and "/" in m.filename else m.filename
            if name.endswith("/") or not name or name.endswith((".mp4", ".jpg", ".png")):
                continue
            out = os.path.join(ESRGAN_DIR, name)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as f:
                f.write(z.read(m))
    if not IS_WIN and os.path.exists(ESRGAN):
        os.chmod(ESRGAN, 0o755)
    return os.path.exists(ESRGAN)


class Pipeline:
    def __init__(self, opts, log=print, progress=None):
        self.o = dict(DEFAULTS, **opts)
        if "prop_mode" not in opts and opts.get("small_prop_collision"):   # settings from before v1.4
            self.o["prop_mode"] = "solid"
        if self.o["prop_mode"] == "physics":                                # settings from v1.4 test builds
            self.o["prop_mode"] = "physics3"
        if self.o["prop_mode"] not in PROP_MODES:
            self.o["prop_mode"] = "physics1"
        self.log = log
        self.progress = progress or (lambda step, done, total: None)
        self.cancelled = False
        self.procs = []
        self.lock = threading.Lock()
        os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)

    # ------------------------------------------------------------ helpers
    def cancel(self):
        self.cancelled = True
        with self.lock:
            for p in self.procs:
                try:
                    p.kill()
                except OSError:
                    pass

    def check(self):
        if self.cancelled:
            raise Cancelled()

    def env(self, **extra):
        e = dict(os.environ)
        e["GW_BLENDER"] = self.o["blender"]
        e["GW_NO_HD"] = "0" if self.o["hd"] else "1"
        e["GW_SMALL_PROP"] = "0" if self.o["prop_mode"] == "solid" else "1.5"
        e["GW_PROP_MODE"] = self.o["prop_mode"]
        e["GW_NO_STINGERS"] = "0" if self.o["stingers"] else "1"
        e["GW_NO_ROADBLOCKS"] = "0" if self.o["roadblocks"] else "1"
        e["GW_BACKDROP"] = "1" if self.o["backdrop_cleanup"] else "0"
        e.update(extra)
        return e

    def run(self, args, env=None, logfile=None, ok_marker=None):
        """Run one command; return its output. Raise on failure (missing ok_marker / exit code)."""
        self.check()
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             errors="replace", env=env or self.env(), cwd=ROOT, creationflags=NO_WINDOW)
        with self.lock:
            self.procs.append(p)
        out = p.communicate()[0]
        with self.lock:
            self.procs.remove(p)
        self.check()
        if logfile:
            with open(logfile, "w", encoding="utf-8") as f:
                f.write(out)
        if (ok_marker and ok_marker not in out) or (not ok_marker and p.returncode):
            tail = "\n".join(out.strip().splitlines()[-12:])
            raise RuntimeError(f"{os.path.basename(args[-1]) if args else ''} failed:\n{tail}")
        return out

    def blender(self, script, *args, **kw):
        return self.run([self.o["blender"], "-b", "--factory-startup", "-P", os.path.join(TOOLS, script), "--", *args], **kw)

    def parallel(self, step, items, fn):
        """fn(item) for every item on self.o['jobs'] threads; progress per finished item."""
        total, done, errors = len(items), [0], []
        self.progress(step, 0, total)
        it = iter(items)
        lk = threading.Lock()

        def worker():
            while not self.cancelled:
                with lk:
                    try:
                        x = next(it)
                    except StopIteration:
                        return
                try:
                    fn(x)
                except Cancelled:
                    return
                except Exception as ex:   # keep going; report all failures at the end
                    with lk:
                        errors.append(f"{x}: {ex}")
                with lk:
                    done[0] += 1
                    self.progress(step, done[0], total)
        ts = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, int(self.o["jobs"])))]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.check()
        if errors:
            raise RuntimeError(f"{len(errors)} of {total} failed in '{step}':\n" + "\n".join(errors[:5]))

    def chunks(self):
        return sorted((int(os.path.basename(f)[3:-4]) for f in glob.glob(os.path.join(SOURCE, "big*.glb"))))

    # ------------------------------------------------------------ steps
    def step_source(self):
        src = self.o["source"]
        have = len(glob.glob(os.path.join(SOURCE, "big*.glb")))
        os.makedirs(SOURCE, exist_ok=True)
        if not src:
            if have:
                self.log(f"source: using {have} chunks already in source/")
                return
            raise RuntimeError("Pick the map source (thegetaway-world.zip or a folder of big*.glb files).")
        if os.path.isdir(src):
            files = glob.glob(os.path.join(src, "big*.glb"))
            if not files:
                raise RuntimeError(f"No big*.glb files in {src}")
            if os.path.abspath(src) == SOURCE:
                return
            self.progress("source", 0, len(files))
            for i, f in enumerate(files):
                d = os.path.join(SOURCE, os.path.basename(f))
                if not os.path.exists(d) or os.path.getsize(d) != os.path.getsize(f):
                    shutil.copy2(f, d)
                self.progress("source", i + 1, len(files))
        else:
            with zipfile.ZipFile(src) as z:
                infos = [i for i in z.infolist() if i.filename.lower().endswith(".glb")]
                if not infos:
                    raise RuntimeError(f"No .glb files inside {src}")
                self.progress("source", 0, len(infos))
                for k, i in enumerate(infos):
                    self.check()
                    d = os.path.join(SOURCE, os.path.basename(i.filename))
                    if not os.path.exists(d) or os.path.getsize(d) != i.file_size:
                        with z.open(i) as fi, open(d, "wb") as fo:
                            shutil.copyfileobj(fi, fo, 1 << 20)
                    self.progress("source", k + 1, len(infos))
        self.log(f"source: {len(self.chunks())} chunks")

    def step_occupancy(self):
        od = os.path.join(BUILD, "occupancy")
        os.makedirs(od, exist_ok=True)
        todo = []
        script_t = os.path.getmtime(os.path.join(TOOLS, "export_occupancy.py"))   # rules changed: redo
        for n in self.chunks():
            g, o = os.path.join(SOURCE, f"big{n}.glb"), os.path.join(od, f"big{n}.npy")
            if not os.path.exists(o) or os.path.getmtime(o) < max(os.path.getmtime(g), script_t):
                todo.append(n)
        if not todo:
            self.log("occupancy: up to date")
            return
        self.log(f"occupancy: {len(todo)} chunks")
        self.parallel("occupancy", todo, lambda n: self.blender(
            "export_occupancy.py", os.path.join(SOURCE, f"big{n}.glb"), os.path.join(od, f"big{n}.npy"), ok_marker="OCC_OK"))

    def convert_all(self, step, env):
        os.makedirs(CHUNKS, exist_ok=True)
        logs = os.path.join(ROOT, "logs")
        self.parallel(step, self.chunks(), lambda n: self.blender(
            "convert_chunk.py", os.path.join(SOURCE, f"big{n}.glb"), CHUNKS, TEXCACHE, f"big{n}",
            env=env, logfile=os.path.join(logs, f"big{n}.log"), ok_marker="CHUNK_OK"))

    def step_first_pass(self):
        metas = glob.glob(os.path.join(CHUNKS, "*.meta.json"))
        floors = glob.glob(os.path.join(BUILD, "floors", "*.npy"))
        have_tex = os.path.isdir(TEXCACHE) and len(os.listdir(TEXCACHE)) > 0
        if len(metas) >= len(self.chunks()) and floors and have_tex:
            self.log("first pass: already done")
            return
        self.log("first pass: extracting textures and drivable floors (one-off)")
        self.convert_all("first pass", self.env())

    def step_hd(self):
        if not self.o["hd"]:
            self.log("hd textures: off (original PS2 textures)")
            return
        ours = sorted(f for f in os.listdir(TEXCACHE) if f.endswith(".png"))
        have = set(os.listdir(TEXUP)) if os.path.isdir(TEXUP) else set()
        missing = [f for f in ours if f not in have]
        if not missing:
            self.log(f"hd textures: {len(have)} ready")
            return
        os.makedirs(TEXUP, exist_ok=True)
        mdir = os.path.join(BUILD, "match")
        os.makedirs(mdir, exist_ok=True)
        pack_dir = os.path.join(BUILD, "pack")
        if self.o["pack"]:
            if len(glob.glob(os.path.join(pack_dir, "*.dds"))) < 1000:
                self.log("hd textures: unpacking the texture pack")
                os.makedirs(pack_dir, exist_ok=True)
                with zipfile.ZipFile(self.o["pack"]) as z:
                    infos = [i for i in z.infolist() if i.filename.lower().endswith(".dds")]
                    self.progress("unpack pack", 0, len(infos))
                    for k, i in enumerate(infos):
                        self.check()
                        d = os.path.join(pack_dir, os.path.basename(i.filename))
                        if not os.path.exists(d):
                            with z.open(i) as fi, open(d, "wb") as fo:
                                shutil.copyfileobj(fi, fo, 1 << 20)
                        if k % 200 == 0:
                            self.progress("unpack pack", k, len(infos))
            packs = sorted(glob.glob(os.path.join(pack_dir, "*.dds")))
            nparts = 6   # fixed, so fingerprints from an earlier run are reused
            parts = []
            for k in range(nparts):
                lst = os.path.join(mdir, f"pack_part{k:02d}")
                npz = lst + ".npz"
                parts.append((lst, npz))
                if not os.path.exists(npz):
                    with open(lst, "w", encoding="utf-8") as f:
                        f.write("\n".join(packs[k::nparts]))
            ol = os.path.join(mdir, "ours.txt")
            with open(ol, "w", encoding="utf-8") as f:
                f.write("\n".join(os.path.join(TEXCACHE, x) for x in missing))
            jobs = [(ol, os.path.join(mdir, "ours.npz"))] + [p for p in parts if not os.path.exists(p[1])]
            self.log(f"hd textures: fingerprinting {len(missing)} map textures and {len(packs)} pack textures")
            self.parallel("fingerprint", jobs, lambda j: self.blender("fingerprint.py", j[0], j[1], ok_marker="FP_OK"))
            self.log("hd textures: matching")
            self.progress("matching", 0, 1)
            self.blender("match_pack.py", os.path.join(mdir, "ours.npz"), os.path.join(mdir, "pack_part*.npz"),
                         TEXUP, os.path.join(mdir, "report.json"), "2", ok_marker="MATCH_OK")
            self.progress("matching", 1, 1)
        missing = [f for f in ours if not os.path.exists(os.path.join(TEXUP, f))]
        if missing and self.o["upscale_rest"]:
            if not os.path.exists(ESRGAN):
                try:
                    fetch_esrgan(self.log)
                except Exception as ex:
                    self.log(f"hd textures: couldn't download Real-ESRGAN ({ex})")
            if not os.path.exists(ESRGAN):
                self.log("hd textures: Real-ESRGAN not found in tools/realesrgan, skipping AI upscaling")
            else:
                ei, eo = os.path.join(BUILD, "esr_in"), os.path.join(BUILD, "esr_out")
                for d in (ei, eo):
                    shutil.rmtree(d, ignore_errors=True)
                    os.makedirs(d)
                for f in missing:
                    shutil.copy2(os.path.join(TEXCACHE, f), os.path.join(ei, f))
                self.log(f"hd textures: AI upscaling {len(missing)} textures (uses the GPU)")
                self.progress("ai upscale", 0, 1)
                self.run([ESRGAN, "-i", ei, "-o", eo, "-n", "realesrgan-x4plus", "-m",
                          os.path.join(TOOLS, "realesrgan", "models")])
                self.blender("esr_to_hd.py", TEXCACHE, eo, TEXUP, "2", ok_marker="ESRHD_OK")
                self.progress("ai upscale", 1, 1)
        n = len([f for f in ours if os.path.exists(os.path.join(TEXUP, f))])
        self.log(f"hd textures: {n} of {len(ours)} have an HD version")

    def step_atlases(self):
        self.log("atlases: planning")
        self.progress("atlases", 0, 2)
        self.log("  " + self.run([sys.executable, "-I", os.path.join(TOOLS, "global_layout.py")]).strip().splitlines()[-1])
        self.progress("atlases", 1, 2)
        self.log("atlases: painting pages")
        self.blender("compose_atlases.py", os.path.join(BUILD, "global_atlas.json"), os.path.join(BUILD, "atlases"),
                     ok_marker="COMPOSE_OK")
        self.progress("atlases", 2, 2)

    def atlas_gaps(self):
        """Atlas candidates in the chunk metas that the shared atlas plan doesn't cover."""
        try:
            rects = set(json.load(open(os.path.join(BUILD, "global_atlas.json")))["rects"])
        except (OSError, ValueError, KeyError):
            return None
        cand = set()
        for f in glob.glob(os.path.join(CHUNKS, "*.meta.json")):
            cand |= set(json.load(open(f)).get("atlas_candidates", {}))
        return len(cand - rects), len(cand)

    def step_props(self):
        """Moveable street props: find every copy of each design, build the props mod."""
        tools = [os.path.join(TOOLS, f) for f in ("props.py", "props_scan.py", "props_mod.py")]
        stamp = max(os.path.getmtime(f) for f in tools)
        scan = os.path.join(PROPS, "scan")
        done = os.path.join(PROPS, "placements.json")
        n = self.chunks()
        scanned = glob.glob(os.path.join(scan, "*.json"))
        scan_ok = len(scanned) >= len(n) and min(os.path.getmtime(f) for f in scanned) > max(os.path.getmtime(tools[0]), os.path.getmtime(tools[1]))
        if scan_ok and os.path.exists(done) and os.path.getmtime(done) > stamp and os.path.isdir(os.path.join(PROPS_MOD, "vehicles")):
            self.log("props: up to date")
            return
        if not scan_ok:
            self.log("props: finding lamp posts, bollards, railings and cones")
            shutil.rmtree(scan, ignore_errors=True)
            os.makedirs(scan, exist_ok=True)
            batches = [n[i:i + 12] for i in range(0, len(n), 12)]
            logs = os.path.join(ROOT, "logs")
            self.parallel("props", list(range(len(batches))), lambda b: self.blender(
                "props_scan.py", scan, *[os.path.join(SOURCE, f"big{k}.glb") for k in batches[b]],
                logfile=os.path.join(logs, f"props_scan{b}.log"), ok_marker="SCAN_OK"))
        out = self.blender("props_mod.py", scan, TEXCACHE, TEXUP, CHUNKS, PROPS, PROPS_MOD, ok_marker="PROPS_OK")
        for line in out.splitlines():
            if line.startswith("PROPS_OK"):
                self.log("  props: " + line[9:].split(";")[0] + " placed")

    def step_convert(self):
        self.log("convert: all chunks with the chosen options")
        self.convert_all("convert", self.env())
        gap = self.atlas_gaps()
        if gap and gap[0] > 50:
            # the plan was made from out-of-date chunk data: plan again from the fresh metas and redo
            self.log(f"  atlas plan missed {gap[0]} of {gap[1]} textures; re-planning and converting again")
            self.step_atlases()
            self.convert_all("convert", self.env())
        st = {"stingers_removed": 0, "roadblocks_removed": 0, "small_props_no_collision": 0, "ramp_props": 0}
        for f in glob.glob(os.path.join(CHUNKS, "*.meta.json")):
            m = json.load(open(f))
            for k in st:
                v = m.get(k, 0)
                st[k] += len(v) if isinstance(v, list) else int(v)
        self.log(f"  props without collision {st['small_props_no_collision']}, drivable ramps {st['ramp_props']}, "
                 f"stingers removed {st['stingers_removed']}, road blocks removed {st['roadblocks_removed']}")

    def step_roads(self):
        out = os.path.join(BUILD, "roads.json")
        floors = glob.glob(os.path.join(BUILD, "floors", "*.npy"))
        script_t = os.path.getmtime(os.path.join(TOOLS, "make_roads.py"))
        if (os.path.exists(out) and os.path.exists(os.path.join(BUILD, "roads_map.png"))
                and all(max(os.path.getmtime(f), script_t) < os.path.getmtime(out) for f in floors[:5] or [out])):
            self.log("roads: up to date")
            return
        self.log("roads: tracing the street network")
        self.progress("roads", 0, 1)
        self.run([self.o["blender"], "-b", "--factory-startup", "--python", os.path.join(TOOLS, "make_roads.py"), "--",
                  os.path.join(BUILD, "floors"), out, os.path.join(BUILD, "roads_debug.png")], ok_marker="ROADS_OK")
        self.progress("roads", 1, 1)

    def step_facades(self):
        """Which textures are building facades (for lit windows at night): one survey per chunk."""
        out = os.path.join(BUILD, "facades.json")
        sdir = os.path.join(BUILD, "facades")
        script_t = os.path.getmtime(os.path.join(TOOLS, "survey_facades.py"))
        if os.path.exists(out) and os.path.getmtime(out) > script_t:
            self.log("facades: up to date")
            return
        os.makedirs(sdir, exist_ok=True)
        todo = [n for n in self.chunks() if not os.path.exists(os.path.join(sdir, f"big{n}.json"))
                or os.path.getmtime(os.path.join(sdir, f"big{n}.json")) < script_t]
        self.log(f"facades: surveying {len(todo)} chunks")
        self.parallel("facades", todo, lambda n: self.blender(
            "survey_facades.py", os.path.join(sdir, f"big{n}.json"), os.path.join(SOURCE, f"big{n}.glb"),
            ok_marker="SURVEY_OK"))
        tot = {}
        for f in glob.glob(os.path.join(sdir, "big*.json")):
            for k, v in json.load(open(f)).items():
                a = tot.setdefault(k, [0.0, 0.0, 0.0])
                for i in range(3):
                    a[i] += v[i]
        json.dump({k: [round(x, 1) for x in v] for k, v in tot.items()}, open(out, "w"))

    def step_aerial(self):
        """Top-down road texture tiles for the AI road editor's overlay (tools/render_aerial.py)."""
        adir = os.path.join(BUILD, "aerial")
        parts, tiles = os.path.join(adir, "parts"), os.path.join(adir, "tiles")
        script_t = os.path.getmtime(os.path.join(TOOLS, "render_aerial.py"))
        done = os.path.join(adir, "rendered")          # one stamp file per rendered chunk
        os.makedirs(done, exist_ok=True)
        todo = [n for n in self.chunks() if not os.path.exists(os.path.join(done, f"big{n}"))
                or os.path.getmtime(os.path.join(done, f"big{n}")) < script_t]
        index = os.path.join(tiles, "index.json")
        if not todo and os.path.exists(index):
            self.log("aerial: up to date")
            return
        self.log(f"aerial: rendering {len(todo)} chunks from above for the road editor")

        def one(n):
            for f in glob.glob(os.path.join(parts, f"*__big{n}.png")):
                os.remove(f)
            self.blender("render_aerial.py", "render", parts, os.path.join(SOURCE, f"big{n}.glb"), ok_marker="AERIAL_OK")
            open(os.path.join(done, f"big{n}"), "w").close()
        self.parallel("aerial", todo, one)
        self.blender("render_aerial.py", "merge", parts, tiles, ok_marker="AERIAL_OK")

    def step_level(self):
        self.log("level: writing level files and DDS textures (first time takes a while)")
        self.progress("level", 0, 1)
        out = self.run([sys.executable, "-I", os.path.join(TOOLS, "build_level.py")])
        for line in out.strip().splitlines()[-3:]:
            self.log("  " + line)
        import re
        m = re.search(r"materials (\d+)", out)
        if m and int(m.group(1)) > 8000:
            raise RuntimeError(f"The level has {m.group(1)} materials, over BeamNG's limit of 8192 "
                               "(the texture atlases didn't cover enough textures). Run the build again.")
        self.progress("level", 1, 1)

    def step_install(self):
        if not self.o["install"]:
            self.log(f"install: skipped. The mod folder is {MOD}")
            return
        user = self.o["beamng"]
        if not user or not os.path.isdir(user):
            raise RuntimeError("BeamNG user folder not found. Set it, or untick 'Install into BeamNG'.")
        dest = os.path.join(user, "mods", "unpacked", LEVEL)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.exists(dest) and os.path.realpath(dest) != os.path.realpath(MOD):
            raise RuntimeError(f"{dest} already exists and is not this build. Remove it first.")
        if not os.path.exists(dest):
            if IS_WIN:   # a junction needs no admin rights, unlike a symlink
                ok = subprocess.run(["cmd", "/c", "mklink", "/J", dest, MOD], capture_output=True, text=True,
                                    creationflags=NO_WINDOW).returncode == 0
            else:
                try:
                    os.symlink(MOD, dest, target_is_directory=True)
                    ok = True
                except OSError:
                    ok = False
            if not ok:
                self.log("install: linking failed, copying instead (several GB)")
                shutil.copytree(MOD, dest)
        cache = os.path.join(user, "temp", "levels", LEVEL)
        shutil.rmtree(cache, ignore_errors=True)
        self.log(f"install: mod linked at {dest}; BeamNG cache for the map cleared")
        if os.path.isdir(os.path.join(PROPS_MOD, "vehicles")):
            self.link(PROPS_MOD, os.path.join(user, "mods", "unpacked", "getaway_props"))
            self.log("install: street props mod linked (Getaway London props in the vehicle list)")

    def link(self, src, dest):
        if os.path.exists(dest) and os.path.realpath(dest) != os.path.realpath(src):
            raise RuntimeError(f"{dest} already exists and is not this build. Remove it first.")
        if os.path.exists(dest):
            return
        if IS_WIN:
            ok = subprocess.run(["cmd", "/c", "mklink", "/J", dest, src], capture_output=True, text=True,
                                creationflags=NO_WINDOW).returncode == 0
        else:
            try:
                os.symlink(src, dest, target_is_directory=True)
                ok = True
            except OSError:
                ok = False
        if not ok:
            shutil.copytree(src, dest)

    STEPS = [("source", step_source), ("occupancy", step_occupancy), ("first pass", step_first_pass),
             ("hd textures", step_hd), ("atlases", step_atlases), ("props", step_props), ("convert", step_convert),
             ("roads", step_roads), ("facades", step_facades), ("aerial", step_aerial), ("level", step_level), ("install", step_install)]

    def build(self, only=None):
        """Run every step (each skips itself when up to date), or just the named ones."""
        if not only and (not self.o["blender"] or not os.path.exists(self.o["blender"])):
            raise RuntimeError("Blender not found. Install Blender 4.2 or newer, or point to blender.exe.")
        t0 = time.time()
        for name, fn in self.STEPS:
            if only and name not in only:
                continue
            self.check()
            fn(self)
        self.log(f"done in {(time.time() - t0) / 60:.0f} min")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", default="")
    ap.add_argument("--pack", default="")
    ap.add_argument("--blender", default=find_blender())
    ap.add_argument("--beamng", default=find_beamng())
    ap.add_argument("--jobs", type=int, default=DEFAULTS["jobs"])
    ap.add_argument("--no-hd", action="store_true")
    ap.add_argument("--no-upscale", action="store_true")
    ap.add_argument("--small-prop-collision", action="store_true", help="same as --props solid")
    ap.add_argument("--props", choices=PROP_MODES, default=None,
                    help="small street props: solid, passthrough, or moveable near you: physics1 (default) "
                         "(bollards, cones), physics2 (also small lamp posts, railings), physics3 (everything)")
    ap.add_argument("--no-stingers", action="store_true")
    ap.add_argument("--no-roadblocks", action="store_true")
    ap.add_argument("--no-backdrop-cleanup", action="store_true")
    ap.add_argument("--no-install", action="store_true")
    a = ap.parse_args()
    opts = {"source": a.source, "pack": a.pack, "blender": a.blender, "beamng": a.beamng, "jobs": a.jobs,
            "hd": not a.no_hd, "upscale_rest": not a.no_upscale, "prop_mode": a.props or ("solid" if a.small_prop_collision else "physics1"),
            "stingers": not a.no_stingers, "roadblocks": not a.no_roadblocks, "backdrop_cleanup": not a.no_backdrop_cleanup, "install": not a.no_install and bool(a.beamng)}

    def prog(step, d, t):
        print(f"\r[{step}] {d}/{t}   ", end="" if d < t else "\n", flush=True)
    try:
        Pipeline(opts, progress=prog).build()
    except (RuntimeError, Cancelled) as ex:
        sys.exit(f"\nFAILED: {ex}")


if __name__ == "__main__":
    main()
