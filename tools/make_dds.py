"""Encode PNG textures to mipmapped BC1/BC3 DDS so BeamNG has nothing to cook at load time.

Run with Blender's Python (numpy + PNG loading):
  blender -b --factory-startup --python tools/make_dds.py -- <jobs.txt>
jobs.txt: one job per line, tab-separated:  <src.png>  <dst.dds>  <alpha_ref or 0>
alpha_ref > 0 marks a cut-out texture: its mip levels keep the same alpha-test coverage, so
foliage and railings don't thin out and vanish with distance.
"""
import bpy, sys, os, struct
import numpy as np

jobs = [l.rstrip("\n").split("\t") for l in open(sys.argv[sys.argv.index("--") + 1]) if l.strip()]


def load_rgba(path):
    img = bpy.data.images.load(path, check_existing=False)
    w, h = img.size
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    ch = img.channels
    bpy.data.images.remove(img)
    px = px.reshape(h, w, 4)[::-1]          # Blender rows go bottom-up; DDS rows top-down
    if ch < 4:
        px[..., 3] = 1.0
    return np.clip(px * 255.0 + 0.5, 0, 255).astype(np.float32)


def downsample(a):
    h, w = a.shape[:2]
    if h > 1:
        a = (a[0::2] + a[1::2]) * 0.5 if h % 2 == 0 else a
    if w > 1:
        a = (a[:, 0::2] + a[:, 1::2]) * 0.5 if a.shape[1] % 2 == 0 else a
    return a


def coverage(alpha, ref):
    return float((alpha >= ref).mean())


def keep_coverage(alpha, ref, target):
    lo, hi = 0.0, 8.0
    for _ in range(14):
        mid = (lo + hi) / 2
        if coverage(np.clip(alpha * mid, 0, 255), ref) < target:
            lo = mid
        else:
            hi = mid
    return np.clip(alpha * hi, 0, 255)


def to_blocks(a):
    """(H,W,C) -> (by, bx, 16, C), padding by edge replication to multiples of 4."""
    h, w, c = a.shape
    ph, pw = (-h) % 4, (-w) % 4
    if ph or pw:
        a = np.pad(a, ((0, ph), (0, pw), (0, 0)), mode="edge")
    H, W = a.shape[:2]
    return a.reshape(H // 4, 4, W // 4, 4, c).transpose(0, 2, 1, 3, 4).reshape(H // 4, W // 4, 16, c)


def rgb565(c):
    c = np.clip(np.rint(c), 0, 255).astype(np.int32)
    return ((c[..., 0] * 31 + 127) // 255 << 11) | ((c[..., 1] * 63 + 127) // 255 << 5) | ((c[..., 2] * 31 + 127) // 255)


def unpack565(v):
    r = ((v >> 11) & 31) * 255.0 / 31; g = ((v >> 5) & 63) * 255.0 / 63; b = (v & 31) * 255.0 / 31
    return np.stack([r, g, b], -1)


def encode_color(blk):
    """blk (N,16,3) float -> (N,8) uint8 BC1 colour blocks, always 4-colour mode."""
    cen = blk - blk.mean(1, keepdims=True)
    cov = np.einsum("nki,nkj->nij", cen, cen)
    axis = np.ones((len(blk), 3), np.float32)                         # principal axis by power iteration
    for _ in range(6):
        axis = np.einsum("nij,nj->ni", cov, axis)
        axis /= np.maximum(np.linalg.norm(axis, axis=1, keepdims=True), 1e-6)
    proj = np.einsum("nki,ni->nk", cen, axis)
    e0 = blk[np.arange(len(blk)), proj.argmax(1)]
    e1 = blk[np.arange(len(blk)), proj.argmin(1)]
    c0, c1 = rgb565(e0), rgb565(e1)
    swap = c0 < c1
    c0, c1 = np.where(swap, c1, c0), np.where(swap, c0, c1)
    p0, p1 = unpack565(c0), unpack565(c1)
    pal = np.stack([p0, p1, (2 * p0 + p1) / 3, (p0 + 2 * p1) / 3], 1)  # (N,4,3)
    d = ((blk[:, :, None, :] - pal[:, None, :, :]) ** 2).sum(-1)        # (N,16,4)
    idx = d.argmin(-1).astype(np.uint32)
    idx[c0 == c1] = 0
    bits = (idx << (2 * np.arange(16, dtype=np.uint32))).sum(1).astype(np.uint32)
    out = np.zeros((len(blk), 8), np.uint8)
    out[:, 0] = c0 & 255; out[:, 1] = c0 >> 8; out[:, 2] = c1 & 255; out[:, 3] = c1 >> 8
    for k in range(4):
        out[:, 4 + k] = (bits >> (8 * k)) & 255
    return out


def encode_alpha(a):
    """a (N,16) float -> (N,8) uint8 BC3 alpha blocks (8-value mode)."""
    a0 = np.rint(a.max(1)).astype(np.int32); a1 = np.rint(a.min(1)).astype(np.int32)
    w = np.array([[7, 0], [0, 7], [6, 1], [5, 2], [4, 3], [3, 4], [2, 5], [1, 6]], np.float32) / 7
    pal = w[None, :, 0] * a0[:, None] + w[None, :, 1] * a1[:, None]     # (N,8)
    idx = np.abs(a[:, :, None] - pal[:, None, :]).argmin(-1).astype(np.uint64)
    idx[a0 == a1] = 0
    bits = (idx << (3 * np.arange(16, dtype=np.uint64))).sum(1)
    out = np.zeros((len(a), 8), np.uint8)
    out[:, 0] = a0; out[:, 1] = a1
    for k in range(6):
        out[:, 2 + k] = ((bits >> np.uint64(8 * k)) & np.uint64(255)).astype(np.uint8)
    return out


def write_dds(path, w, h, levels, fourcc):
    data = b"".join(levels)
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x20000 | 0x80000
    hdr = struct.pack("<4sIIIIIII44x", b"DDS ", 124, flags, h, w, len(levels[0]), 0, len(levels))
    pf = struct.pack("<II4sIIIII", 32, 0x4, fourcc, 0, 0, 0, 0, 0)
    caps = struct.pack("<IIII4x", 0x1000 | 0x8 | 0x400000, 0, 0, 0)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(hdr + pf + caps + data)
    os.replace(tmp, path)


done = 0
for job in jobs:
    src, dst, ref = job[:3]
    opacity_dst = job[3] if len(job) > 3 and job[3] else None   # BeamNG v1.5 reads opacity from a separate map
    ref = float(ref)
    a = load_rgba(src)
    h, w = a.shape[:2]
    has_alpha = bool((a[..., 3] < 250).any())
    fourcc = b"DXT5" if has_alpha else b"DXT1"
    target = coverage(a[..., 3], ref) if (ref > 0 and has_alpha) else None
    levels, olevels = [], []
    cur = a
    while True:
        lvl = cur.copy()
        if target is not None and levels:
            lvl[..., 3] = keep_coverage(lvl[..., 3], ref, target)
        b = to_blocks(lvl)
        n = b.shape[0] * b.shape[1]
        b = b.reshape(n, 16, 4)
        col = encode_color(b[:, :, :3])
        levels.append((np.concatenate([encode_alpha(b[:, :, 3]), col], 1) if has_alpha else col).tobytes())
        if opacity_dst:
            olevels.append(encode_color(np.repeat(b[:, :, 3:4], 3, axis=2)).tobytes())
        if cur.shape[0] == 1 and cur.shape[1] == 1:
            break
        cur = downsample(cur)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    write_dds(dst, w, h, levels, fourcc)
    if opacity_dst:
        write_dds(opacity_dst, w, h, olevels, b"DXT1")
    done += 1
print("DDS_OK", done)
