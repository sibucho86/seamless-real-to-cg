"""Stick the real picture onto the 3D shapes.

At the seam the CG must look like the footage down to the last scratch. So every point of a part that the real camera
could see takes its colour from the real frame, and keeps it while the part turns and the camera starts to move.
Points the camera could not see have no photo; there the rendered material shows.
"""
import os

import numpy as np
from scipy.ndimage import binary_dilation, binary_erosion, maximum_filter

from .raster import Camera, draw, sample
from .track import exclude_mask, pixel_grid, table_points, world_points

SHIFT = ((-0.375, -0.125), (0.125, -0.375), (0.375, 0.125), (-0.125, 0.375))


def fill(img, mask):
    """Spread the colours under the mask over everything else, smoothly (pyramid push-pull)."""
    c, w = img * mask[..., None], mask.astype(np.float32)
    levels = []
    while min(w.shape) > 2:
        levels.append((c, w))
        h_, w_ = (w.shape[0] + 1) // 2 * 2, (w.shape[1] + 1) // 2 * 2
        pw = np.pad(w, ((0, h_ - w.shape[0]), (0, w_ - w.shape[1])), "edge")
        pc = np.pad(c, ((0, h_ - w.shape[0]), (0, w_ - w.shape[1]), (0, 0)), "edge")
        sw = pw[0::2, 0::2] + pw[1::2, 0::2] + pw[0::2, 1::2] + pw[1::2, 1::2]
        sc = pc[0::2, 0::2] + pc[1::2, 0::2] + pc[0::2, 1::2] + pc[1::2, 1::2]
        k = 1 / np.maximum(sw, 1.0)
        c, w = sc * k[..., None], np.minimum(sw, 1.0)
    c = c / np.maximum(w, 1e-6)[..., None]
    for c0, w0 in reversed(levels):                                     # back up: keep what is known, take the rest from below
        h, wd = w0.shape
        y, x = np.mgrid[:h, :wd]
        up = sample(c, (x + 0.5) / 2 - 0.5, (y + 0.5) / 2 - 0.5)
        c = c0 + up * (1 - w0)[..., None]
    return c


def cubic(img, x, y, block=16384):
    """Sharp (Catmull-Rom) look-up. img: H×W×3, x and y: N."""
    if len(x) > block:                                                  # small pieces stay in the fast memory of the processor
        return np.concatenate([cubic(img, x[i:i + block], y[i:i + block]) for i in range(0, len(x), block)])
    h, w = img.shape[:2]
    x, y = np.clip(x, 0, w - 1.001), np.clip(y, 0, h - 1.001)
    x0, y0 = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = (x - x0).astype(np.float32), (y - y0).astype(np.float32)

    def wt(t):
        return (((-0.5 * t + 1) * t - 0.5) * t, (1.5 * t - 2.5) * t * t + 1, ((-1.5 * t + 2) * t + 0.5) * t, (0.5 * t - 0.5) * t * t)

    wx, wy = [q[:, None] for q in wt(fx)], [q[:, None] for q in wt(fy)]
    F = img.reshape(-1, img.shape[-1])
    cols = [np.clip(x0 + i - 1, 0, w - 1) for i in range(4)]
    out = np.zeros((len(x), img.shape[-1]), np.float32)
    for j in range(4):
        yy = np.clip(y0 + j - 1, 0, h - 1) * w
        row = F.take(yy + cols[0], 0) * wx[0]
        for i in (1, 2, 3):
            row += F.take(yy + cols[i], 0) * wx[i]
        out += row * wy[j]
    return np.maximum(out, 0)


def _same_spot(X, A, B):
    """Points X on the triangles A (N × 3 corners × 3) -> the same spots on the triangles B, and the unit normals of B."""
    a, b, d = A[:, 1] - A[:, 0], A[:, 2] - A[:, 0], X - A[:, 0]
    aa, ab, bb, da, db = ((p * q).sum(1) for p, q in ((a, a), (a, b), (b, b), (d, a), (d, b)))
    k = np.maximum(aa * bb - ab * ab, 1e-30)
    s, t = ((bb * da - ab * db) / k)[:, None], ((aa * db - ab * da) / k)[:, None]
    p, q = B[:, 1] - B[:, 0], B[:, 2] - B[:, 0]
    n = np.cross(p, q)
    return B[:, 0] + p * s + q * t, n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-30)


class Photo:
    """The real picture at one seam, cut into one layer per part plus one for the table and everything behind it.

    Moving parts come from the aligned frame alone. Fixed parts, table and wall are gathered from several frames, so that
    what a moving part covers in one frame can be taken from another one.
    """

    def __init__(self, proj, clip, sol, trk, scale=1.0):
        self.proj = proj
        kr = sol["frame"]
        off = {k: np.array(v) for k, v in sol["offsets"].items()}
        self.cam = cam = Camera.from_json(sol["camera"]).scaled(scale)
        size = None if scale == 1 else (cam.w, cam.h)
        free, cull = dict(sol["angles"]), proj.cull()
        self.M = proj.matrices(free, off)
        now = proj.axes.values(free)
        self.bent = {i: (p.shape(now) @ self.M[i, :3, :3].T + self.M[i, :3, 3]).astype(np.float32) for i, p in enumerate(proj.parts) if p.morph}
        self.moves = mv = np.array(list(proj.moving) + [False])
        ms = proj.meshes(free, off)
        full = draw(cam, ms, cull=cull)
        rest = draw(cam, [m for m in ms if not mv[m[2]]], cull=cull)     # the scene as if the moving parts were not there
        X, kind, _ = world_points(proj, cam, rest)
        far = cam.pos + cam.rays(pixel_grid(cam.w, cam.h)) * 30 * proj.size      # the wall: simply far away
        P = np.where((kind == 0)[..., None], far, X).reshape(-1, 3)
        u1 = max(1.0, cam.w / 1920)
        shot, total, weight = None, np.zeros((len(P), 3), np.float32), np.zeros(len(P), np.float32)
        span = [k for k in trk["frames"] if abs(k - kr) <= max(6, len(trk["frames"]) // 3)]
        step = max(1, len(span) // 9)
        want = {k for k in span if (k - kr) % step == 0}
        for k, lin in zip(range(span[0], span[-1] + 1), clip.linears(span[0], span[-1] + 1, size)):
            if k not in want:
                continue
            j = trk["frames"].index(k)
            c = Camera.from_json(trk["cameras"][j]).scaled(scale) if k != kr else cam
            fr = dict(free, **{a: v[j] for a, v in trk["angles"].items()}) if k != kr else free
            b = full if k == kr else draw(c, proj.meshes(fr, {g: v[j] for g, v in trk["offsets"].items()}), cull=cull)
            hid = binary_dilation(mv[b.part], iterations=int(round(2 + 2 * u1))) if mv.any() else np.zeros((cam.h, cam.w), bool)
            x = self._bad(clip, k, cam)
            if x is not None:
                hid |= x
            if k == kr:
                shot, bad = lin, x
            uv, z = c.project(P)
            u, v = uv.T
            i = np.nonzero((z > 0) & (u >= 0) & (v >= 0) & (u <= c.w - 1) & (v <= c.h - 1))[0]
            yy, xx = np.round(v[i]).astype(int), np.round(u[i]).astype(int)
            i = i[~hid[yy, xx] & (z[i] <= b.z[yy, xx] * 1.004)]          # nothing in front of it, not even another fixed part
            g = trk["gain"][j] ** 3                                      # undo small exposure changes
            wk = np.float32(np.exp(-0.5 * ((k - kr) / 2.0) ** 2) + 1e-3)
            total[i] += (cubic if k == kr and scale == 1 else sample)(lin, u[i], v[i]) * (g * wk)
            weight[i] += wk
        seen = (weight > 0).reshape(cam.h, cam.w)
        mean = (total / np.maximum(weight, 1e-9)[:, None]).reshape(shot.shape)
        r = max(1, int(round(1.5 * u1)))
        on = rest.part >= 0
        good = seen & ~binary_dilation(on, iterations=2 * r + 1)         # keep off the edges: their pixels are mixed with the part
        self.back = fill(np.where(good[..., None], mean, 0), good) if good.any() else shot
        self.layers = {}
        zmax = lambda b: maximum_filter(np.where(np.isfinite(b.z), b.z, 0), 3)
        self.z, self.zr = zmax(full), zmax(rest)
        for i in range(len(proj.parts)):
            b, src = (full, shot) if mv[i] else (rest, mean)
            m = b.part == i
            if m.sum() < 12:
                continue
            core = binary_erosion(m, iterations=r)
            core = core if core.sum() > 0.25 * m.sum() else m
            dom = m
            if not mv[i]:
                # thin gaps (the rim of something that turned) are closed with the colours around them
                core, dom = core & seen, m & binary_dilation(seen, iterations=int(round(4 + 3 * u1)))
            elif bad is not None:
                core, dom = core & ~bad, m & ~bad
            if core.sum() < 8:
                continue
            y, x = np.nonzero(m)
            q = 6 * r + 8
            y0, y1, x0, x1 = max(0, y.min() - q), min(cam.h, y.max() + q + 1), max(0, x.min() - q), min(cam.w, x.max() + q + 1)
            s = (slice(y0, y1), slice(x0, x1))
            # inside the part: what was seen; a thin rim around it: the same colours carried outwards
            rim = binary_dilation(m, iterations=1) & ~m
            self.layers[i] = (x0, y0, fill(np.where(core[s][..., None], src[s], 0).astype(np.float32), core[s]),
                              (binary_dilation(dom, iterations=1) & (dom | rim))[s].astype(np.float32))

    def save(self, path):
        d = dict(back=self.back.astype(np.float16), z=self.z, zr=self.zr, M=self.M, cam=np.array([self.cam.f, self.cam.cx, self.cam.cy, self.cam.w, self.cam.h]),
                 R=self.cam.R, t=self.cam.t, ids=np.array(sorted(self.layers)))
        for i, x in self.bent.items():
            d["bent%d" % i] = x
        for i, (x0, y0, lay, dom) in self.layers.items():
            d["at%d" % i], d["lay%d" % i], d["dom%d" % i] = np.array([x0, y0]), lay.astype(np.float16), dom.astype(np.uint8)
        np.savez(path + ".part.npz", **d)
        os.replace(path + ".part.npz", path)

    @classmethod
    def load(cls, path, proj):
        o = cls.__new__(cls)
        with np.load(path, allow_pickle=False) as d:
            c = d["cam"]
            o.proj, o.moves = proj, np.array(list(proj.moving) + [False])
            o.cam = Camera(c[0], d["R"], d["t"], c[3], c[4], c[1], c[2])
            o.back, o.z, o.zr, o.M = d["back"].astype(np.float32), d["z"], d["zr"], d["M"]
            o.bent = {i: d["bent%d" % i] for i, p in enumerate(proj.parts) if p.morph}
            o.layers = {int(i): (int(d["at%d" % i][0]), int(d["at%d" % i][1]), d["lay%d" % i].astype(np.float32), d["dom%d" % i].astype(np.float32)) for i in d["ids"]}
        return o

    def _bad(self, clip, k, cam):
        b = exclude_mask(self.proj, clip, k)
        if b is None or cam.w == clip.w:
            return b
        y, x = np.mgrid[:cam.h, :cam.w]
        s = clip.w / cam.w
        return b[np.minimum((y * s).astype(int), clip.h - 1), np.minimum((x * s).astype(int), clip.w - 1)]

    def paint(self, views, ghost=None):
        """The photo on the parts, averaged over `views` = [(camera, poses, shapes or None), …]: moments inside one frame, or
        several times the same one. Each view is shifted by a part of a pixel, which makes smooth edges.

        Returns (colour, weight). weight = 1: take the photo; 0: this spot was never seen, show the rendered material.
        """
        proj, mid, N = self.proj, views[len(views) // 2][0], len(views)
        w_, h_ = mid.w, mid.h
        col, wt, empty = np.zeros((h_ * w_, 3), np.float32), np.zeros(h_ * w_, np.float32), np.zeros(h_ * w_, np.float32)
        for s, (cam, M, shapes) in enumerate(views):
            if N > 1:
                dx, dy = SHIFT[s % len(SHIFT)]
                cam = Camera(cam.f, cam.R, cam.t, cam.w, cam.h, cam.cx + dx, cam.cy + dy)
            ms, first, n = [], {}, 0
            for i, p in enumerate(proj.parts):
                if ghost is None or ghost[i] < 0.999:
                    first[i] = n, len(ms)                                # number of its first triangle
                    n += len(p.F)
                    ms.append(((shapes[i] if shapes else p.V) @ M[i, :3, :3].T + M[i, :3, 3], p.F, i))
            b = draw(cam, ms, cull=proj.cull())
            part, tri, zb = b.part.ravel(), b.tri.ravel(), b.z.ravel()
            empty += part < 0
            order = np.argsort(part, kind="stable")
            ends = np.searchsorted(part[order], np.arange(len(proj.parts) + 1))
            for i, (x0, y0, lay, dom) in self.layers.items():
                k = order[ends[i]:ends[i + 1]]
                if not len(k):
                    continue
                d = cam.rays(np.stack([k % w_, k // w_], 1).astype(float))
                X = cam.pos + d * zb[k][:, None]
                n = b.normals(tri[k]) @ cam.R                            # world normals, now and then
                if i in self.bent:                                       # a shape that changes: the same spot of the same triangle
                    f = proj.parts[i].F[tri[k] - first[i][0]]
                    Y, n0 = _same_spot(X, ms[first[i][1]][0][f], self.bent[i][f])
                else:
                    T = self.M[i] @ np.linalg.inv(M[i])                  # from "now" to the moment of the photo
                    Y, n0 = X @ T[:3, :3].T + T[:3, 3], n @ T[:3, :3].T
                uv, z = self.cam.project(Y)
                u, v = uv.T
                now = -(n * d).sum(1) / np.linalg.norm(d, axis=1)
                e = Y - self.cam.pos
                then = -(n0 * e).sum(1) / np.linalg.norm(e, axis=1)
                w = np.clip((then / np.maximum(now, 0.02) - 0.30) / 0.35, 0, 1) * (then > 0)
                ui, vi = np.round(u).astype(int), np.round(v).astype(int)
                j = np.nonzero((ui >= 0) & (vi >= 0) & (ui < self.cam.w) & (vi < self.cam.h) & (w > 0))[0]
                zz = self.z if self.moves[i] else self.zr
                j = j[z[j] <= zz[vi[j], ui[j]] * 1.004]
                lu, lv = u[j] - x0, v[j] - y0
                q = (lu >= 0) & (lv >= 0) & (lu <= lay.shape[1] - 1) & (lv <= lay.shape[0] - 1)
                j, lu, lv = j[q], lu[q], lv[q]
                if not len(j):
                    continue
                a = (w[j] * sample(dom, lu, lv)).astype(np.float32)
                if ghost is not None:
                    a *= np.float32(1 - min(1.0, ghost[i] * 1.5))
                col[k[j]] += cubic(lay, lu, lv) * a[:, None]
                wt[k[j]] += a
        col, wt, empty = col.reshape(h_, w_, 3) / N, wt.reshape(h_, w_) / N, empty.reshape(h_, w_) / N
        # everything that is not a part: there are no edges in it, so once is enough
        y, x = np.nonzero(empty > 0)
        if len(y):
            px = np.stack([x, y], 1).astype(float)
            X, s = table_points(proj, mid, px)
            far = ~np.isfinite(s)
            X[far] = mid.pos + mid.rays(px[far]) * 30 * proj.size
            uv, z = self.cam.project(X)
            u, v = uv.T
            e = 0.03 * self.cam.w                                        # a little past the border the last pixels are stretched
            edge = np.minimum(np.minimum(u, self.cam.w - 1 - u), np.minimum(v, self.cam.h - 1 - v))
            a = (np.clip(edge / e + 1, 0, 1) * (z > 0) * empty[y, x]).astype(np.float32)
            col[y, x] += cubic(self.back, u, v) * a[:, None]
            wt[y, x] += a
        return col / np.maximum(wt, 1e-6)[..., None], wt
