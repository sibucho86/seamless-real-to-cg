"""Light as a few soft lamps around the scene, and a quick drawing of the CG without Blender (for previews)."""
import hashlib
import os

import numpy as np

from .project import FINISH
from .raster import Camera, clip, draw
from .track import pixel_grid, table_points
from .util import read_json


SHARP = 10.0                                                            # lamps narrower than this (degrees) throw shadows in previews


def to_scene(up):
    """Rotation that turns the model so that `up` becomes +z (the scene Blender sees)."""
    z = np.asarray(up, float)
    x = np.cross([0, 1.0, 0] if abs(z[1]) < 0.9 else [1.0, 0, 0], z)
    if z[2] > 0.999999:
        return np.eye(3)
    x /= np.linalg.norm(x)
    return np.stack([x, np.cross(z, x), z])


def lamp_directions():
    """Lamps used for matching: around the horizon, half way up, high, and straight above. Unit vectors, z up."""
    out = []
    for el, n, a0 in ((12, 8, 0.0), (38, 8, 22.5), (64, 5, 0.0), (90, 1, 0.0)):
        for k in range(n):
            a, e = np.radians(a0 + 360.0 * k / n), np.radians(el)
            out.append([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    return np.array(out)


def env_image(dirs, rgb, sigma, ambient, w=256):
    """Equirectangular picture (linear RGB) of soft round lamps plus an even light from everywhere."""
    h = w // 2
    el = np.pi / 2 - (np.arange(h) + 0.5) / h * np.pi
    az = (0.5 - (np.arange(w) + 0.5) / w) * 2 * np.pi
    D = np.stack([np.cos(el)[:, None] * np.cos(az), np.cos(el)[:, None] * np.sin(az), np.repeat(np.sin(el)[:, None], w, 1)], -1)
    out = np.zeros((h, w, 3), np.float32) + np.asarray(ambient, np.float32)
    sigma = np.broadcast_to(np.asarray(sigma, float), (len(dirs),))
    for d, c, s in zip(dirs, rgb, sigma):
        if np.max(c) > 0:
            out += (np.exp((D @ d - 1) / np.radians(s) ** 2)[..., None] * np.asarray(c)).astype(np.float32)
    return out


def save_hdr(path, img):
    """Radiance .hdr file, uncompressed."""
    m = np.maximum(img.max(-1), 1e-32)
    e = np.ceil(np.log2(m * 256 / 255.99))
    s = np.where(m > 1e-30, np.exp2(8 - e), 0)
    b = np.zeros(img.shape[:2] + (4,), np.uint8)
    b[..., :3] = np.clip(img * s[..., None], 0, 255).astype(np.uint8)
    b[..., 3] = np.where(m > 1e-30, np.clip(e + 128, 0, 255), 0).astype(np.uint8)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y %d +X %d\n" % img.shape[:2])
        f.write(b.tobytes())


class ShadowMap:
    """Depth seen from a far lamp; tells which points it reaches."""

    def __init__(self, meshes, d, center, size, res=640, cull=True):
        self.d, D = np.asarray(d, float), 60.0 * size
        self.cam = Camera.look_at(center + self.d * D, center, [0, 0, 1.0], res * D / (1.04 * size), res, res)
        self.z = draw(self.cam, meshes, cull=cull).z
        self.pixel, self.size = 1.04 * size / res, size

    def lit(self, X, n, soft=0):
        """1 = reached, 0 = in shadow. X, n: N × 3 (world)."""
        c = np.clip(n @ self.d, 0, 1)
        uv, z = self.cam.project(X)
        bias = 0.0025 * self.size + self.pixel * np.minimum(np.sqrt(1 - c * c) / np.maximum(c, 0.05), 8)
        o = np.zeros(len(X), np.float32)
        steps = [(0, 0)] if not soft else [(-0.9 * soft, -0.4 * soft), (0.4 * soft, -0.9 * soft), (0.9 * soft, 0.4 * soft), (-0.4 * soft, 0.9 * soft), (0, 0)]
        bias = bias + 0.3 * soft * self.pixel
        for x, y in steps:
            i, j = np.round(uv[:, 0] + x).astype(int), np.round(uv[:, 1] + y).astype(int)
            m = (i >= 0) & (j >= 0) & (i < self.cam.w) & (j < self.cam.h)
            q = np.ones(len(X), bool)
            q[m] = z[m] <= self.z[j[m], i[m]] + bias[m]
            o += q
        return np.where(c > 0.02, o / len(steps), 0).astype(np.float32)


def mark(proj):
    """Fingerprint of everything the matched light depends on."""
    own = lambda f: read_json(os.path.join(proj.work, f)) if os.path.isfile(os.path.join(proj.work, f)) else {}
    A, look = own("align.json"), proj.c["look"]
    return hashlib.sha1(repr([[[A[k][q] for q in ("frame", "camera", "angles", "offsets")] for k in ("in", "out") if k in A], A.get("clip"), own("look.json"), proj.stamp(),
                              [(p.name, p.color.tolist(), p.finish) for p in proj.parts], look["table_color"], look["backdrop_color"], proj.c["align"]["exclude"], 2]).encode()).hexdigest()[:16]


def fresh(proj, path):
    """Was this light matched to the cuts, the shapes and the colours of now?"""
    return os.path.isfile(path) and read_json(path).get("mark") == mark(proj)


class Light:
    """What was matched to the footage (work/light.json from `build`, work/light_quick.json from `preview`), or a neutral studio when nothing has been matched yet."""

    def __init__(self, proj, neutral=False, final=False):
        self.S, self.exposure = to_scene(proj.up), np.ones(2)
        want = proj.c["look"]["light"]
        files = [] if neutral else [os.path.join(proj.work, f) for f in (("light.json",) if final else ("light.json", "light_quick.json"))]
        p = min((f for f in files if os.path.isfile(f)), key=lambda f: not fresh(proj, f), default=None)      # one that is up to date goes first
        self.source = None if p is None else os.path.basename(p)
        self.dirs = np.array([[-0.5, -0.55, 0.67], [0.75, -0.4, 0.53], [0.1, 0.7, 0.7]])
        self.dirs /= np.linalg.norm(self.dirs, axis=1, keepdims=True)
        self.rgb, self.sigma, self.ambient = np.array([[3.4] * 3, [1.0] * 3, [0.9] * 3]), np.array([14.0, 24.0, 24.0]), np.full(3, 0.30)
        self.table, self.colors, self.backdrop = np.array([0.42, 0.41, 0.40]), {}, np.array([0.45, 0.46, 0.47])
        if p:
            d = read_json(p)
            self.table, self.backdrop = np.array(d["table"]), np.array(d["backdrop"])
            self.colors = {k: np.array(v) for k, v in d["colors"].items()}
            if want != "studio":
                self.dirs, self.rgb, self.sigma = np.array(d["dirs"]), np.array(d["rgb"]), np.array(d["sigma"])
                self.ambient, self.exposure = np.array(d["ambient"]), np.array(d["exposure"])
                on = self.rgb.max(1) > 1e-3 * self.rgb.max()                 # most of the possible lamps are off
                self.dirs, self.rgb, self.sigma = self.dirs[on], self.rgb[on], self.sigma[on]

    def env(self):
        return env_image(self.dirs, self.rgb, self.sigma, self.ambient, 512)

    def color(self, part):
        return self.colors.get(part.name, part.color)

    def irradiance(self, n, lit=None):
        """Light that falls on a surface with normal n (stage axes), divided by pi: times albedo = what the camera sees.

        lit: {lamp number: 0 … 1 per point} for lamps whose shadow is known.
        """
        s2 = np.radians(self.sigma) ** 2
        c = np.maximum(n @ self.dirs.T.astype(n.dtype), 0)
        for l, m in (lit or {}).items():
            c[..., l] *= m
        return c @ (self.rgb * (2 * s2 * (1 - np.exp(-2 / s2)))[:, None]).astype(n.dtype) + self.ambient.astype(n.dtype) * (0.75 + 0.25 * n[..., 2:])

    def shadows(self, meshes, proj, cull, res=512):
        return {l: ShadowMap(meshes, self.dirs[l] @ self.S, proj.center, proj.size, res, cull)
                for l in np.nonzero((self.sigma < SHARP) & (self.rgb.max(1) > 0))[0]}


def backdrop(proj, light, X, s, colour):
    """Table colour near the machine, fading into a plain backdrop further away (same formula as in Blender). X, s: see table_points."""
    c = proj.center
    flat = X - c - ((X - c) @ proj.up)[..., None] * proj.up
    r = np.linalg.norm(flat, axis=-1) / proj.size
    m = np.where(np.isfinite(s), np.clip((r - 1.6) / (5.0 - 1.6), 0, 1), 1.0)
    m = m * m * (3 - 2 * m)
    return colour * (1 - m)[..., None] + light.backdrop * m[..., None]


def preview(plan, n, scale=0.5, light=None, over=1):
    """A quick linear picture of CG frame n: plain shading, and the shadow of the main lamp."""
    proj = plan.p
    light = light or Light(proj)
    cam = plan.camera(n).scaled(scale * over)
    vals = proj.axes.values(plan.at(n)) if any(p.morph for p in proj.parts) else None
    solid, glass, k, inner = [], [], int(round(n)), {}
    M = plan.pose(n)
    for i, p in enumerate(proj.parts):
        if plan.hide[k, i]:
            continue
        V, F = p.shape(vals) @ M[i, :3, :3].T + M[i, :3, 3], p.F
        if plan.cut[k, i] > -1e8:
            V, F = clip(V, F, plan.cut_dir[i], plan.cut[k, i])
            if p.closed:
                inner[i] = np.clip(light.color(p) * 0.8 + 0.10, 0, 1) * light.irradiance(-(light.S @ plan.cut_dir[i])[None])[0]
            if not len(F):
                continue
        (glass if plan.ghost[k, i] > 0.01 else solid).append((V, F, i))
    cull = np.asarray(proj.cull()) & (plan.cut[k] < -1e8)                # what is cut open shows its inside
    maps = light.shadows(solid, proj, cull)
    px = pixel_grid(cam.w, cam.h)
    X, s = table_points(proj, cam, px)
    near = np.isfinite(s) & (np.linalg.norm(X - proj.center, axis=-1) < 3 * proj.size)
    up = light.S @ proj.up
    flat = np.broadcast_to(light.table * light.irradiance(up), (cam.h, cam.w, 3)).copy()
    if maps and near.any():
        q = X[near]
        flat[near] = light.table * light.irradiance(np.broadcast_to(up, q.shape), {l: m.lit(q, np.broadcast_to(proj.up, q.shape), 1) for l, m in maps.items()})
    img = backdrop(proj, light, X, s, flat).astype(np.float32)
    col = np.array([light.color(p) * (1 - plan.tint[k, i, 3]) + plan.tint[k, i, :3] * plan.tint[k, i, 3] for i, p in enumerate(proj.parts)])
    f4 = lambda *a: [np.asarray(x, np.float32) for x in a]              # twice as fast, and exact enough for a picture
    gloss, col, R, S, eye = f4([FINISH[p.finish][0] for p in proj.parts], col, cam.R, light.S, cam.pos)
    dirs, rgb, s2 = f4(light.dirs, light.rgb * 0.035, np.radians(light.sigma) ** 2)

    def shade(ms, img):
        b = draw(cam, ms, cull=cull)
        m = b.part >= 0
        if not m.any():
            return b, img
        nw = b.normals(b.tri[m]) @ R
        d = cam.rays(px[m]).astype(np.float32)
        X = eye + d * b.z[m][:, None]
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        back = (nw * d).sum(1) > 0
        nw = np.where(back[:, None], -nw, nw)
        lit = {l: q.lit(X, nw, 1) for l, q in maps.items()}
        rf = (d - 2 * (d * nw).sum(1, keepdims=True) * nw) @ S.T
        wide = s2 + 0.5 * gloss[b.part[m]][:, None] ** 4
        lobe = np.exp((rf @ dirs.T - 1) / wide)
        for l, q in lit.items():
            lobe[:, l] *= q
        o = img.copy()
        o[m] = col[b.part[m]] * light.irradiance(nw @ S.T, lit) + (lobe * (s2 / wide)) @ rgb
        for i, c in inner.items():                                     # the inside, seen through the cut, looks solid
            o[m] = np.where((back & (b.part[m] == i))[:, None], c, o[m])
        return b, o

    front, img = shade(solid, img)
    stack = []
    for one in glass:                                                   # each see-through part for itself, or what stands behind another one is lost
        b, full = shade([one], img)
        m = (b.part >= 0) & (b.z <= front.z)
        stack.append((np.where(m, b.z, -np.inf), full, np.where(m, plan.ghost[k, one[2]] * (1 - 0.35 * (1 - np.abs(b.normal()[..., 2])) ** 2), 1.0).astype(np.float32)))
    if stack:
        z, full, a = (np.stack(q) for q in zip(*stack))
        for r in np.argsort(-z, axis=0):                                # the farthest one first
            w = np.take_along_axis(a, r[None], 0)[0][..., None]
            img = np.take_along_axis(full, r[None, ..., None], 0)[0] * (1 - w) + img * w
    if over > 1:
        h, w = img.shape[0] // over, img.shape[1] // over
        img = img[:h * over, :w * over].reshape(h, over, w, over, 3).mean((1, 3))
    return img.astype(np.float32)
