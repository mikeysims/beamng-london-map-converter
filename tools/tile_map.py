"""Top-down map of tile centres, as seen from above in Blender/BeamNG (x right, y = -game z up).
Usage: python -I tile_map.py index.json out.png [highlight chunk ids...]"""
import json, sys, zlib, struct

idx = json.load(open(sys.argv[1]))
out = sys.argv[2]
hl = {int(a) for a in sys.argv[3:]}
S = 6.0  # metres per pixel
pts = [(ch["big"], t["centre"][0], -t["centre"][1]) for ch in idx["chunks"] for t in ch["tiles"]]
x0 = min(p[1] for p in pts) - 60; x1 = max(p[1] for p in pts) + 60
y0 = min(p[2] for p in pts) - 60; y1 = max(p[2] for p in pts) + 60
W, H = int((x1 - x0) / S), int((y1 - y0) / S)
img = bytearray(b"\x18\x18\x1c" * W * H)

def dot(x, y, c, r):
    cx, cy = int((x - x0) / S), int((y1 - y) / S)
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            px, py = cx + dx, cy + dy
            if 0 <= px < W and 0 <= py < H:
                img[(py * W + px) * 3:(py * W + px) * 3 + 3] = bytes(c)

for b, x, y in pts:
    dot(x, y, (230, 80, 60) if b in hl else (150, 150, 160), 3)
# 1 km grid ticks along the edges
for gx in range(int(x0 // 1000) * 1000, int(x1) + 1, 1000):
    for yy in range(H):
        if yy % 6 < 2:
            px = int((gx - x0) / S)
            if 0 <= px < W:
                img[(yy * W + px) * 3:(yy * W + px) * 3 + 3] = b"\x40\x40\x60"

raw = b"".join(b"\x00" + bytes(img[r * W * 3:(r + 1) * W * 3]) for r in range(H))
def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
open(out, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
                       + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
print(W, H, "x", round(x0), round(x1), "y", round(y0), round(y1))
