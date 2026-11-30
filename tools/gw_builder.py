"""Getaway London map builder: a small window around tools/pipeline.py.

Start it with "Build Getaway London.bat" or:  python tools/gw_builder.py
Only needs Python (tkinter ships with the standard Windows installer) and Blender.
"""
import os, sys, json, queue, threading, time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pipeline as pl
import road_editor

SETTINGS = os.path.join(pl.ROOT, "builder_settings.json")
STEP_NAMES = [n for n, _ in pl.Pipeline.STEPS]


def load_settings():
    s = dict(pl.DEFAULTS)
    try:
        s.update(json.load(open(SETTINGS)))
    except (OSError, ValueError):
        pass
    if s.get("small_prop_collision") and "prop_mode" not in s:     # settings from before v1.4
        s["prop_mode"] = "solid"
    s.pop("small_prop_collision", None)
    if s.get("prop_mode") == "physics":                              # v1.4 test builds
        s["prop_mode"] = "physics3"
    if not s["blender"] or not os.path.exists(s["blender"]):
        s["blender"] = pl.find_blender()
    if not s["beamng"]:
        s["beamng"] = pl.find_beamng()
        if not s["beamng"]:      # no BeamNG here (a Mac, say): build only, copy the mod folder over
            s["install"] = False
    if not s["source"]:
        for c in ("download/thegetaway-world.zip", "thegetaway-world.zip"):
            if os.path.exists(os.path.join(pl.ROOT, c)):
                s["source"] = os.path.normpath(os.path.join(pl.ROOT, c))
                break
    if not s["pack"] and os.path.exists(os.path.join(pl.ROOT, "SCUS-97133.zip")):
        s["pack"] = os.path.join(pl.ROOT, "SCUS-97133.zip")
    return s


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Getaway London map builder")
        self.minsize(720, 560)
        self.s = load_settings()
        self.q = queue.Queue()
        self.job = None
        self.v = {}
        pad = {"padx": 8, "pady": 3}

        files = ttk.LabelFrame(self, text="Files")
        files.pack(fill="x", **pad)
        files.columnconfigure(1, weight=1)
        rows = [("source", "Map source", "thegetaway-world.zip, or a folder of big*.glb files", "zipdir"),
                ("pack", "HD texture pack (optional)", "PCSX2 replacement pack, e.g. SCUS-97133.zip", "zip"),
                ("blender", "Blender", "the Blender program, version 4.2 or newer", "exe"),
                ("beamng", "BeamNG user folder", "contains mods (usually ...BeamNG.drive/current). Leave empty on a Mac and untick Install", "dir")]
        for r, (key, label, hint, kind) in enumerate(rows):
            ttk.Label(files, text=label).grid(row=2 * r, column=0, sticky="w", padx=6)
            self.v[key] = tk.StringVar(value=self.s[key])
            ttk.Entry(files, textvariable=self.v[key]).grid(row=2 * r, column=1, sticky="ew", padx=4)
            ttk.Button(files, text="Browse...", command=lambda k=key, t=kind: self.browse(k, t)).grid(row=2 * r, column=2, padx=6)
            ttk.Label(files, text=hint, foreground="#777").grid(row=2 * r + 1, column=1, sticky="w", padx=4)

        opts = ttk.LabelFrame(self, text="Options")
        opts.pack(fill="x", **pad)
        checks = [("hd", "HD textures (texture pack where it matches, AI upscale for the rest)"),
                  ("upscale_rest", "AI-upscale textures the pack doesn't cover (needs a Vulkan GPU)"),
                  ("stingers", "Keep the police stingers (spike strips)"),
                  ("roadblocks", "Keep the red concrete road-block slabs"),
                  ("backdrop_cleanup", "Remove the PS2 river backdrop boards (recommended)"),
                  ("install", "Install into BeamNG and clear its cache for the map")]
        for r, (key, label) in enumerate(checks):
            self.v[key] = tk.BooleanVar(value=bool(self.s[key]))
            ttk.Checkbutton(opts, text=label, variable=self.v[key], command=self.sync).grid(row=r, column=0, columnspan=3, sticky="w", padx=6)
        self.upscale_cb = opts.grid_slaves(row=1, column=0)[0]
        # lamp posts, bollards, railings and cones: solid, drive-through, or moveable near you
        props = ttk.Frame(opts)
        props.grid(row=len(checks), column=0, columnspan=3, sticky="w", padx=6, pady=(2, 0))
        ttk.Label(props, text="Street props (lamp posts, bollards, railings, cones):").pack(side="left")
        self.v["prop_mode"] = tk.StringVar(value=self.s.get("prop_mode", "physics1"))
        for val, label in (("solid", "Solid"), ("passthrough", "Drive through"), ("physics1", "Physics 1"),
                           ("physics2", "Physics 2"), ("physics3", "Physics 3")):
            ttk.Radiobutton(props, text=label, value=val, variable=self.v["prop_mode"]).pack(side="left", padx=(8, 0))
        ttk.Label(opts, text="Physics: the props near you can be hit and knocked over. 1: bollards and cones (big lamps "
                             "solid, the rest drive-through). 2: also small lamp posts and railings. 3: everything. 2 and 3 are experimental and can be slow",
                  foreground="#777", wraplength=640, justify="left").grid(row=len(checks) + 1, column=0, columnspan=3, sticky="w", padx=26)
        checks = checks + [None, None]
        ttk.Label(opts, text="Parallel jobs").grid(row=len(checks), column=0, sticky="w", padx=6, pady=(4, 6))
        self.v["jobs"] = tk.IntVar(value=int(self.s["jobs"]))
        ttk.Spinbox(opts, from_=1, to=max(2, os.cpu_count() or 4), width=5, textvariable=self.v["jobs"]).grid(
            row=len(checks), column=1, sticky="w", pady=(4, 6))
        ttk.Label(opts, text="each job is one Blender process, about 1.5 GB of memory", foreground="#777").grid(
            row=len(checks), column=2, sticky="w", pady=(4, 6))

        run = ttk.Frame(self)
        run.pack(fill="x", **pad)
        self.btn = ttk.Button(run, text="Build map", command=self.start)
        self.btn.pack(side="left")
        self.cancel_btn = ttk.Button(run, text="Cancel", command=self.cancel, state="disabled")
        self.cancel_btn.pack(side="left", padx=6)
        self.apply_btn = ttk.Button(run, text="Apply road edits", command=lambda: self.start(only=("level", "install")))
        self.apply_btn.pack(side="right")
        ttk.Button(run, text="Edit AI roads", command=self.edit_roads).pack(side="right", padx=6)
        ttk.Button(run, text="Open mod folder", command=lambda: pl.open_folder(pl.MOD) if os.path.isdir(pl.MOD) else None).pack(side="right")
        self.status = ttk.Label(self, text="Ready. A first build takes about an hour; rebuilds after changing options 15-25 minutes.")
        self.status.pack(fill="x", **pad)
        self.bar = ttk.Progressbar(self, maximum=1000)
        self.bar.pack(fill="x", **pad)

        logf = ttk.Frame(self)
        logf.pack(fill="both", expand=True, **pad)
        self.logw = tk.Text(logf, height=12, wrap="word", state="disabled", font=("Consolas", 9))
        sb = ttk.Scrollbar(logf, command=self.logw.yview)
        self.logw.configure(yscrollcommand=sb.set)
        self.logw.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        self.sync()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self.poll)
        ttk.Label(self, text="Personal use only: the map is built from Sony's game assets, so don't share the result.",
                  foreground="#a33").pack(fill="x", padx=8, pady=(0, 6))

    # ------------------------------------------------------------ ui helpers
    def browse(self, key, kind):
        cur = self.v[key].get()
        start = os.path.dirname(cur) if cur else pl.ROOT
        if kind == "dir":
            p = filedialog.askdirectory(initialdir=cur or start)
        elif kind == "exe":
            p = filedialog.askopenfilename(initialdir=start, filetypes=[("blender.exe", "blender.exe"), ("Programs", "*.exe")] if pl.IS_WIN else [])
            if p and p.endswith(".app"):
                p = os.path.join(p, "Contents", "MacOS", "Blender")
        elif kind == "zip":
            p = filedialog.askopenfilename(initialdir=start, filetypes=[("Zip archive", "*.zip")])
        else:
            p = filedialog.askopenfilename(initialdir=start, filetypes=[("Zip archive", "*.zip"), ("All files", "*.*")])
            if not p and messagebox.askyesno("Map source", "Pick a folder of big*.glb files instead?"):
                p = filedialog.askdirectory(initialdir=start)
        if p:
            self.v[key].set(os.path.normpath(p))

    def sync(self):
        self.upscale_cb.configure(state="normal" if self.v["hd"].get() else "disabled")

    def opts(self):
        o = {k: v.get() for k, v in self.v.items()}
        o["jobs"] = max(1, int(o["jobs"] or 1))
        return o

    def log(self, msg):
        self.q.put(("log", msg))

    def progress(self, step, done, total):
        self.q.put(("prog", (step, done, total)))

    def write_log(self, msg):
        self.logw.configure(state="normal")
        self.logw.insert("end", time.strftime("%H:%M:%S  ") + msg + "\n")
        self.logw.see("end")
        self.logw.configure(state="disabled")
        os.makedirs(os.path.join(pl.ROOT, "logs"), exist_ok=True)
        with open(os.path.join(pl.ROOT, "logs", "builder.txt"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + msg + "\n")

    def poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self.write_log(val)
                elif kind == "prog":
                    step, d, t = val
                    i = STEP_NAMES.index(step) if step in STEP_NAMES else max(0, self.cur_step)
                    if step in STEP_NAMES:
                        self.cur_step = i
                    frac = (self.cur_step + (d / t if t else 0)) / len(STEP_NAMES)
                    self.bar["value"] = int(frac * 1000)
                    self.status.configure(text=f"Step {self.cur_step + 1} of {len(STEP_NAMES)}: {step}  {d}/{t}")
                elif kind == "end":
                    ok, msg = val
                    self.btn.configure(state="normal")
                    self.apply_btn.configure(state="normal")
                    self.cancel_btn.configure(state="disabled")
                    self.job = None
                    self.bar["value"] = 1000 if ok else self.bar["value"]
                    self.status.configure(text=msg)
                    self.write_log(msg)
                    if ok:
                        messagebox.showinfo("Getaway London", msg)
                    elif "cancelled" not in msg.lower():
                        messagebox.showerror("Getaway London", msg)
        except queue.Empty:
            pass
        self.after(150, self.poll)

    # ------------------------------------------------------------ AI road editor
    def edit_roads(self):
        try:
            if not getattr(self, "editor_url", None):
                self.editor_url = road_editor.start(open_browser=False)
            import webbrowser
            webbrowser.open(self.editor_url)
            self.write_log(f"AI road editor open in your browser at {self.editor_url} (keep this window open while editing). "
                           "After saving, press Apply road edits.")
        except Exception as ex:
            messagebox.showerror("Getaway London", str(ex))

    # ------------------------------------------------------------ build
    def start(self, only=None):
        o = self.opts()
        try:
            json.dump(o, open(SETTINGS, "w"), indent=1)
        except OSError:
            pass
        os.makedirs(os.path.join(pl.ROOT, "logs"), exist_ok=True)
        self.cur_step = 0
        self.bar["value"] = 0
        self.btn.configure(state="disabled")
        self.apply_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        if only:
            self.write_log("applying the AI road edits: rewriting the level files")
        else:
            self.write_log("build started: " + ", ".join(f"{k}={v}" for k, v in o.items() if not isinstance(v, str)))
        self.job = pl.Pipeline(o, log=self.log, progress=self.progress)

        def work():
            try:
                self.job.build(only)
                self.q.put(("end", (True, "Finished. Start BeamNG and pick 'The Getaway: London'.")))
            except pl.Cancelled:
                self.q.put(("end", (False, "Build cancelled.")))
            except Exception as ex:
                self.q.put(("end", (False, f"Build failed: {ex}\nPer-chunk logs are in the logs folder.")))
        threading.Thread(target=work, daemon=True).start()

    def cancel(self):
        if self.job:
            self.status.configure(text="Cancelling...")
            self.job.cancel()

    def on_close(self):
        if self.job and not messagebox.askyesno("Getaway London", "A build is running. Stop it and quit?"):
            return
        if self.job:
            self.job.cancel()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
