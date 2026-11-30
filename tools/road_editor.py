"""AI road editor: a map of the traced street network in your web browser, for fixing it by hand.

Start it from the builder window (Edit AI roads), or:  python tools/road_editor.py
It serves a page on this computer only (127.0.0.1) and opens it in your browser. Saving writes
ai_roads.json in the project folder; the next build (or Apply road edits) puts it into the map.
Needs build/roads.json, so build the map once first.
"""
import os, re, sys, json, threading, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai_roads

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "road_editor.html")
MAP = os.path.join(ai_roads.ROOT, "build", "roads_map.png")
AERIAL = os.path.join(ai_roads.ROOT, "build", "aerial", "tiles")    # tools/render_aerial.py
PORT = 47615


class Server(ThreadingHTTPServer):
    # On Windows "reuse address" lets a second server bind a port that's already in use (an editor
    # left open from the builder), so requests go to whichever answers; refuse instead, and fall back.
    allow_reuse_address = os.name != "nt"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, separators=(",", ":")).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        try:
            if path == "/":
                self.send(200, open(PAGE, "rb").read(), "text/html; charset=utf-8")
            elif path == "/map.png":
                if not os.path.exists(MAP):
                    return self.send(404, {"error": "no map image yet"})
                self.send(200, open(MAP, "rb").read(), "image/png")
            elif path == "/api/roads":
                net, src = ai_roads.load()
                self.send(200, {"roads": net["roads"], "grid": net.get("grid"), "source": src,
                                "classes": ai_roads.CLASSES, "has_default": os.path.exists(ai_roads.DEFAULT)})
            elif path == "/aerial/index.json":
                f = os.path.join(AERIAL, "index.json")
                self.send(200, open(f, "rb").read() if os.path.exists(f) else b"{}")
            elif re.fullmatch(r"/aerial/[01]/-?\d+_-?\d+\.jpg", path):
                f = os.path.join(AERIAL, *path.split("/")[2:])
                if not os.path.exists(f):
                    return self.send(404, {"error": "no tile"})
                self.send(200, open(f, "rb").read(), "image/jpeg")
            elif path == "/api/generated":
                self.send(200, ai_roads.generated())
            elif path == "/api/default":
                d = ai_roads.shipped()
                self.send(200, d) if d else self.send(404, {"error": "no shipped network"})
            else:
                self.send(404, {"error": "not found"})
        except Exception as ex:
            self.send(500, {"error": str(ex)})

    def do_POST(self):
        if self.path != "/api/save":
            return self.send(404, {"error": "not found"})
        # only the editor page itself may save (blocks other web pages posting to this port)
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{self.headers.get('Host')}":
            return self.send(403, {"error": "forbidden"})
        try:
            n = int(self.headers.get("Content-Length", 0))
            net = json.loads(self.rfile.read(n))
            roads = net["roads"]
            for r in roads:
                assert isinstance(r["nodes"], list) and len(r["nodes"]) >= 2
                assert r.get("cls") in ai_roads.CLASSES
            grid = ai_roads.load()[0].get("grid")
            count = ai_roads.save({"roads": roads, "grid": grid})
            self.send(200, {"ok": True, "roads": count, "file": ai_roads.EDITED})
        except Exception as ex:
            self.send(400, {"error": f"not saved: {ex}"})


def start(open_browser=True):
    """Start the editor server in the background; returns its address."""
    if not any(os.path.exists(f) for f in (ai_roads.GENERATED, ai_roads.EDITED, ai_roads.DEFAULT)):
        raise RuntimeError("No road network yet. Build the map once first.")
    # A fixed port keeps the page's address the same between runs, so its unsaved-edits backup
    # (kept by the browser per address) is found again; fall back to any free port.
    try:
        srv = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        srv = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    if open_browser:
        webbrowser.open(url)
    return url


if __name__ == "__main__":
    try:
        url = start(open_browser="--no-browser" not in sys.argv)
    except RuntimeError as ex:
        sys.exit(str(ex))
    print("AI road editor running at", url, "  (Ctrl+C to stop)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
