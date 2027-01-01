"""Follow the hand-held camera and the joints, frame by frame, around both seams.

The camera is found by laying the reference picture over the next one: every pixel of a fixed part or of the table has
a known place in space, so the match gives the full camera movement, including the parallax a 2D stabiliser cannot see.
"""
import multiprocessing
import os

import numpy as np
from scipy.ndimage import binary_dilation, gaussian_filter

from .color import perceptual
from .fit import Frame, Solver, affected, fair
from .footage import Clip
from .project import Project
from .raster import Camera, draw, sample
from .util import R2CError, polygon_mask


def table_points(proj, cam, px):
    """Where the view rays of the pixels (…, 2) hit the table, and the depth (inf = never, or too far away to matter)."""
    d, o = cam.rays(px), cam.pos
    if proj.table is None:
        return np.zeros(d.shape), np.full(d.shape[:-1], np.inf)
    dn = d @ proj.up
    with np.errstate(divide="ignore", invalid="ignore"):
        s = (proj.table - o @ proj.up) / dn
    s = np.where((dn < -1e-6) & (s > 0) & (s < 12 * proj.size), s, np.inf)
    return o + d * np.where(np.isfinite(s), s, 0)[..., None], s


def pixel_grid(w, h):
    y, x = np.mgrid[:h, :w]
    return np.stack([x, y], -1).astype(float)


def world_points(proj, cam, buf):
    """Every pixel: its place in the world, what it is (0 nothing, 1 fixed part, 2 moving part, 3 table), and how far away it is."""
    px = pixel_grid(cam.w, cam.h)
    T, s = table_points(proj, cam, px)
    on = np.isfinite(buf.z)
    X = np.where(on[..., None], cam.pos + cam.rays(px) * np.where(on, buf.z, 0)[..., None], T)
    mv = np.array(proj.moving + [False])
    kind = np.where(on, np.where(mv[buf.part], 2, 1), np.where(np.isfinite(s), 3, 0))
    return X, kind, np.where(on, buf.z, np.minimum(s, 100 * proj.size))


def depth_steps(z):
    """True next to places where the depth jumps. 1/z is linear on every flat surface, so slanted surfaces do not count."""
    q, a = np.where(np.isfinite(z), 1 / np.maximum(z, 1e-9), 0), np.zeros(z.shape)
    a[:, 1:-1] = np.abs(q[:, :-2] + q[:, 2:] - 2 * q[:, 1:-1])
    a[1:-1] = np.maximum(a[1:-1], np.abs(q[:-2] + q[2:] - 2 * q[1:-1]))
    return a > 0.03 * np.median(q)


def exclude_mask(proj, clip, k):
    """Hands and other things the 3D model does not have, from align.exclude: [{"poly": [[x, y], …], "from": s, "to": s}]."""
    t = k / float(clip.fps)
    polys = [e["poly"] for e in proj.c["align"]["exclude"] if (e["from"] is None or e["from"] - 1e-6 <= t) and (e["to"] is None or t <= e["to"] + 1e-6)]
    return polygon_mask(polys, clip.w, clip.h) if polys else None


class Reference:
    """Pixels of one well-aligned picture that can be recognised in other pictures."""

    def __init__(self, proj, cam, free, offsets, frame, bad=None, scales=(0.25, 0.5), count=24000):
        self.cam, self.data = cam, {}
        for s in scales:
            c = frame.camera(cam, s)
            b = draw(c, proj.meshes(free, offsets), cull=proj.cull())
            X, kind, z = world_points(proj, c, b)
            img = gaussian_filter(perceptual(frame.img[s]), (0.7, 0.7, 0))      # as soft as the pictures it is compared with
            r = 3 if s < 0.4 else 5
            ok = ((kind == 1) | (kind == 3)) & ~binary_dilation(kind == 2, iterations=r) & frame.ok[s]
            ok &= ~depth_steps(z)                                        # what lies behind such an edge slides along it
            ok[:3] = ok[-3:] = False
            ok[:, :3] = ok[:, -3:] = False
            g = np.sqrt((np.gradient(img, axis=0) ** 2 + np.gradient(img, axis=1) ** 2).sum(-1)) * ok
            n = int(count * (s / 0.5) ** 2) if s < 0.5 else count
            pick = np.zeros(g.shape, bool)
            gh, gw = max(1, c.h // 9), max(1, c.w // 16)
            for y in range(0, c.h, gh):                                 # strongest pixels of every region
                for x in range(0, c.w, gw):
                    q = g[y:y + gh, x:x + gw]
                    m = n // 144
                    th = np.partition(q.ravel(), max(0, q.size - m))[max(0, q.size - m)] if q.size else 0
                    pick[y:y + gh, x:x + gw] = (q >= max(th, 0.004)) & (q > 0)
            self.data[s] = (X[pick], img[pick])
        self.n = len(self.data[scales[-1]][0])

    def follow(self, frame, cam, cover=None, steps=8, sig_move=0.02, sig_zoom=0.003):
        """The camera of another picture, starting from a nearby guess. Returns (camera, share of pixels that agree, gain).

        cover: (camera, depth of what is in front, seen from there), to leave out pixels that are hidden in this picture.
        """
        gain, bias, f0, inl = 1.0, 0.0, self.cam.f, 0.0
        for s, (X, ref) in self.data.items():
            if len(X) < 200:
                continue
            img = gaussian_filter(perceptual(frame.img[s]), (0.7, 0.7, 0))
            gy, gx = np.gradient(img, axis=0), np.gradient(img, axis=1)
            ok = frame.ok[s]
            if cover:
                (u, v), z = cover[0].project(X)[0].T, cover[0].to_cam(X)[:, 2]
                i, j = (np.clip(np.nan_to_num(np.round(q), nan=0), 0, n - 1).astype(int) for q, n in ((v, cover[0].h), (u, cover[0].w)))
                seen = z < 1.015 * cover[1][i, j]
                X, ref = X[seen], ref[seen]
            for it in range(steps):
                c = frame.camera(cam, s)
                q = c.to_cam(X)
                z = np.maximum(q[:, 2], 1e-6)
                u, v = c.f * q[:, 0] / z + c.cx, c.f * q[:, 1] / z + c.cy
                m = (u > 1) & (u < c.w - 2) & (v > 1) & (v < c.h - 2) & (q[:, 2] > 0)
                m[m] &= ok[np.round(v[m]).astype(int), np.round(u[m]).astype(int)]
                if m.sum() < 100:
                    return cam, 0.0, 1.0
                q, z, u, v, r0 = q[m], z[m], u[m], v[m], ref[m]
                I, Gx, Gy = sample(img, u, v), sample(gx, u, v) * gain, sample(gy, u, v) * gain
                e = (r0 - (gain * I + bias))                             # N × 3
                o = np.zeros_like(z)
                du = np.stack([c.f / z, o, -c.f * q[:, 0] / z ** 2], 1)
                dv = np.stack([o, c.f / z, -c.f * q[:, 1] / z ** 2], 1)
                g = Gx[..., None] * du[:, None] + Gy[..., None] * dv[:, None]          # N 3 3
                J = np.concatenate([np.cross(q[:, None], g), g, (Gx * (u - c.cx)[:, None] + Gy * (v - c.cy)[:, None])[..., None],
                                    I[..., None], np.ones(I.shape + (1,))], -1)
                a = np.linalg.norm(e, axis=1)
                sc = max(1.4826 * np.median(a), 0.006)
                w = 1 / (1 + (a / (2.0 * sc)) ** 2) ** 2
                inl = float((a < 0.06).sum() / max(len(a), 0.5 * len(X)))      # a fixed measure: one that follows `sc` would call every match good
                H = np.einsum("nci,ncj,n->ij", J, J, w, optimize=True)
                b = np.einsum("nci,nc,n->i", J, e, w, optimize=True)
                D = np.linalg.norm(cam.t)
                n = w.sum() * 0.002 ** 2 * 50                            # weak pull towards "no movement" where the picture says nothing
                pr = np.array([0, 0, 0, *(1 / (sig_move * D) ** 2,) * 3, 1 / sig_zoom ** 2, 0, 0]) * n * 1e-2
                dt = cam.t - self.cam.t
                b -= pr * np.r_[0, 0, 0, dt * 0, np.log(cam.f / f0), 0, 0]
                d = np.linalg.solve(H + np.diag(pr + 1e-9 * np.trace(H) / 9 + 1e-12), b)
                cam = cam.moved(d[:7])
                gain, bias = gain + d[7], bias + d[8]
                if np.abs(d[:3]).max() * c.f < 0.01 and np.abs(d[3:6]).max() * c.f / D < 0.01:
                    break
        return cam, inl, gain


def hiding(proj, frame, cam, free, offsets, still=False):
    """(camera, depth of the fixed parts as they can be seen now; 0 around depth steps and moving parts). still: only the fixed parts, where the others are is not known."""
    c = frame.camera(cam, 0.25)
    ms = [m for m in proj.meshes(free, offsets) if not (still and proj.moving[m[2]])]
    _, kind, z = world_points(proj, c, draw(c, ms, cull=proj.cull()))
    out = np.where(kind == 1, z, np.inf)
    out[binary_dilation(kind == 2, iterations=2) | binary_dilation(depth_steps(z))] = 0
    return c, out


def smooth(y, width=5, order=2):
    """Local polynomial smoothing that also works at the ends."""
    y = np.asarray(y, float)
    n = len(y)
    if n < order + 2:
        return y
    h, x = width // 2, np.arange(n, dtype=float)
    out = np.empty_like(y)
    for i in range(n):
        a = max(0, min(i - h, n - width))
        j = np.arange(a, min(n, a + width))
        c = np.polyfit(x[j] - i, y[j], min(order, len(j) - 1))
        out[i] = c[-1]
    return out


def _walk(job):
    """Follow camera, free angles and loose parts from the aligned frame sol["frame"] forwards (d = 1) or backwards (d = -1)."""
    folder, sol, k0, k1, d = job
    proj = Project(folder)
    clip, kr = Clip(proj.work), sol["frame"]
    k0, k1 = (kr, k1) if d > 0 else (k0, kr + 1)
    cam_r, free_r, off = Camera.from_json(sol["camera"]), dict(sol["angles"]), {k: np.array(v) for k, v in sol["offsets"].items()}
    frames = (Frame(a, exclude_mask(proj, clip, k), (0.5, 0.25)) for k, a in clip.walk(kr, k1 - 1 if d > 0 else k0))
    first = next(frames)
    ref = Reference(proj, cam_r, free_r, off, first)
    if ref.n < 400:
        raise R2CError("There is too little to hold on to around the seam (only %d usable pixels)." % ref.n,
                       "Choose another moment for the cut, or make align.exclude smaller.")
    axes = [a for a in proj.axes.free if affected(proj, a)]
    only = {a: affected(proj, a) for a in axes}
    live = [g for g, (q, _) in proj.groups.items() if any(proj.moving[i] for i in q)]      # loose parts that move: their play changes all the time
    moving = [i for i, m in enumerate(proj.moving) if m]
    S = Solver(proj, first, cam_r, free_r, off)
    good = {a: S.score(0.25, only=only[a], total=1500, seen=True) for a in axes}      # how well the moving parts fit in the aligned frame, and how much of them can be seen
    shown = [a for a in axes if good[a][1]]                             # the others are closed in and stay as they are
    res = {kr: (cam_r, free_r, 1.0, 1.0, {a: 1.0 for a in axes}, off)}
    S.rest, S.tight = off, 0.5

    def polish(a):
        try:
            for s, half, width, n in ((0.25, 5, 3.0, 2), (0.5, 4, 2.0, 3)):
                for i in range(n):
                    S.step(s, half, width, camera=False, angles=(a,), only=only[a], total=2200, seed=i)
        except R2CError:                                                # it went behind other parts
            return 0.0, 0
        return S.score(0.25, only=only[a], total=1500, seen=True)

    def level(a, q):
        """Compared with the aligned frame: 1 = as good. What hides has little outline to be wrong with."""
        return q[0] / max(good[a][0], 1e-6) * min(1.0, q[1] / max(good[a][1], 1)) ** 0.25

    def look_around(a, mid, span):
        u = proj.unit(a)
        c = np.arange(mid - span * u, mid + span * u + 1e-9, 3.0 * u)
        q = fair([S.score(0.25, free=dict(S.free, **{a: x}), only=only[a], total=1200, seen=True) for x in c])
        S.free[a] = float(c[int(np.argmax(q - 1e-6 * np.abs(c - mid) / u))])
        return polish(a)
    for k, frame in zip(range(kr + d, k1 if d > 0 else k0 - 1, d), frames):
        cam, fr0 = res[k - d][:2]
        free, fit = dict(fr0), {a: 1.0 for a in axes}
        if k - 2 * d in res:                                             # expect the same speed as before
            for a in shown:
                free[a] = fr0[a] + (fr0[a] - res[k - 2 * d][1][a])
        for again in range(2 if k == kr + d else 1):                     # the first step: the speed is not known yet
            cam, inl, gain = ref.follow(frame, cam, hiding(proj, frame, cam, free, S.off))
            S.frame, S.cam, S.free = frame, cam, free
            for a in shown:
                mid = S.free[a]
                q = look_around(a, mid, 45) if k == kr + d and not again else polish(a)
                if level(a, q) < 0.85:                                   # lost? look around the expected place
                    was = S.free[a]
                    q2 = look_around(a, mid, 30)
                    first_is, second_is = fair([q, q2])
                    if second_is > first_is:
                        q = q2
                    else:
                        S.free[a] = was
                fit[a] = level(a, q)
        try:
            for i in range(3 if live else 0):
                S.step(0.5, 4, 2.0, camera=False, angles=shown, loose=live, only=moving, total=4000, seed=i)
        except R2CError:
            pass
        res[k] = (cam, dict(S.free), inl, gain, fit, {g: v.copy() for g, v in S.off.items()})
    return res


def seams(proj, jobs):
    """Camera, free angles and loose parts of every source frame around the seams. jobs: {key: (aligned frame, first, last + 1)}."""
    todo = [(proj.dir, sol, k0, k1, d) for sol, k0, k1 in jobs.values() for d in (1, -1)]
    with multiprocessing.get_context("spawn").Pool(min(len(todo), max(1, (os.cpu_count() or 2) - 1))) as pool:
        got = pool.map(_walk, todo, 1)
    out = {}
    for i, (key, (sol, k0, k1)) in enumerate(jobs.items()):
        res, ks = {**got[2 * i + 1], **got[2 * i]}, list(range(k0, k1))
        t = out[key] = dict(frames=ks, share=[res[k][2] for k in ks], gain=[res[k][3] for k in ks], angles={}, raw={}, fit={})
        for a in res[sol["frame"]][4]:
            t["fit"][a] = [round(res[k][4][a], 3) for k in ks]
            raw = np.array([res[k][1][a] for k in ks])
            t["raw"][a] = raw.tolist()
            t["angles"][a] = smooth(raw, 7, 2).tolist()
        t["offsets"] = {g: np.stack([smooth(y, 5, 2) for y in np.array([res[k][5][g] for k in ks]).T], 1).tolist() for g in sol["offsets"]}
        t["cameras"] = [res[k][0].to_json() for k in ks]
    return out
