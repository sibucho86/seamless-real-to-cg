"""Find the real camera and the joint angles: first from a few hand-picked points, then from the outlines.

The outlines come straight from the edges of the 3D shapes (not from a drawn picture), so their position is
known to a fraction of a pixel. For every outline point the picture is read along the line across the outline,
and the place where the colour changes from "part" to "what is next to it" is the measurement.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy.ndimage import gaussian_filter, maximum_filter
from scipy.spatial import cKDTree

from .color import perceptual
from .meshio import edges_of
from .raster import Camera, draw, sample
from .util import R2CError

# ---------------------------------------------------------------- pose from points


def _lm(R, t, f, X, px, c, steps=25, sf=None, f0=None, robust=None, noise=2.0):
    """Damped least squares for many starts at once. R: B×3×3, t: B×3, f: B. px: N×2 (B-wide copies are not needed).

    sf: how well f0 is known (log); noise: how well the pixels are known. Together they say whom to believe about the lens.
    """
    pf = noise ** 2
    B, N = len(R), len(X)
    lam = np.full(B, 1e-2)
    free_f = sf is not None
    k = 7 if free_f else 6

    def cost(R, t, f):
        q = np.einsum("bij,nj->bni", R, X) + t[:, None]
        z = np.maximum(q[..., 2], 1e-9)
        r = np.stack([f[:, None] * q[..., 0] / z, f[:, None] * q[..., 1] / z], -1) + c - px
        r = np.where(q[..., 2:] <= 1e-9, 1e4, r)
        e2 = (r ** 2).sum(-1)
        w = 1 / (1 + e2 / robust ** 2) if robust else np.ones_like(e2)
        c_ = ((robust ** 2 * np.log1p(e2 / robust ** 2)) if robust else e2).sum(1)
        if free_f:
            c_ = c_ + (np.log(f / f0) / sf) ** 2 * pf
        return q, r, w, c_

    q, r, w, c0 = cost(R, t, f)
    for _ in range(steps):
        z = np.maximum(q[..., 2], 1e-9)
        x, y = q[..., 0], q[..., 1]
        ff = f[:, None]
        o = np.zeros_like(z)
        Ju = np.stack([ff / z, o, -ff * x / z ** 2], -1)
        Jv = np.stack([o, ff / z, -ff * y / z ** 2], -1)
        J = np.stack([np.concatenate([np.cross(q, g), g], -1) for g in (Ju, Jv)], 2)          # B N 2 6
        if free_f:
            J = np.concatenate([J, np.stack([ff * x / z, ff * y / z], -1)[..., None]], -1)
        W = w[..., None, None]
        A = np.einsum("bnki,bnkj->bij", J * W, J)
        b = -np.einsum("bnki,bnk->bi", J * W, r)
        if free_f:
            A[:, 6, 6] += pf / sf ** 2
            b[:, 6] -= pf * np.log(f / f0) / sf ** 2
        D = np.einsum("bii->bi", A)
        A2 = A + (lam[:, None] * np.maximum(D, 1e-9))[:, :, None] * np.eye(k)
        d = np.linalg.solve(A2, b[..., None])[..., 0]
        n = np.linalg.norm(d[:, :3], axis=1, keepdims=True)
        d[:, :3] *= np.minimum(1, 0.5 / np.maximum(n, 1e-12))
        K = np.zeros((B, 3, 3))
        K[:, 0, 1], K[:, 0, 2], K[:, 1, 2] = -d[:, 2], d[:, 1], -d[:, 0]
        K -= K.transpose(0, 2, 1)
        a = np.maximum(np.linalg.norm(d[:, :3], axis=1), 1e-12)[:, None, None]
        dR = np.eye(3) + np.sin(a) / a * K + (1 - np.cos(a)) / a ** 2 * K @ K
        R2, t2 = dR @ R, np.einsum("bij,bj->bi", dR, t) + d[:, 3:6]
        f2 = f * np.exp(np.clip(d[:, 6], -0.2, 0.2)) if free_f else f
        q2, r2, w2, c2 = cost(R2, t2, f2)
        up = c2 < c0
        R, t, f = np.where(up[:, None, None], R2, R), np.where(up[:, None], t2, t), np.where(up, f2, f)
        q, r, w = np.where(up[:, None, None], q2, q), np.where(up[:, None, None], r2, r), np.where(up[:, None], w2, w)
        c0 = np.where(up, c2, c0)
        lam = np.clip(np.where(up, lam * 0.3, lam * 5), 1e-9, 1e6)
    return R, t, f, np.sqrt((r ** 2).sum(-1)), c0


def pose_from_points(X, px, w, h, f0, sf=0.15, locked=False, top=3):
    """Cameras that explain 3D points X seen at pixels px, best first: [(Camera, errors in pixels)]."""
    X, px = np.asarray(X, float), np.asarray(px, float)
    if len(X) < 4:
        raise R2CError("At least 4 points are needed (6 or more are better); %d given." % len(X))
    c = np.array([(w - 1) / 2, (h - 1) / 2])
    m, s3 = X.mean(0), max(np.linalg.norm(X - X.mean(0), axis=1).mean(), 1e-9)
    s2 = max(np.linalg.norm(px - px.mean(0), axis=1).mean(), 1.0)
    k = np.arange(80) + 0.5                                             # directions spread over the whole sphere
    z = 1 - 2 * k / 80
    a = np.pi * (1 + 5 ** 0.5) * k
    dirs = np.stack([np.cos(a) * np.sqrt(1 - z * z), np.sin(a) * np.sqrt(1 - z * z), z], 1)
    R, t = [], []
    dist = f0 * s3 / s2 * 1.3
    for d in dirs:
        for roll in (0, 90, 180, 270):
            C = Camera.look_at(m + d * dist, m, [0, 0, 1.0], f0, w, h, roll)
            v = (px.mean(0) - c) / f0
            R.append(C.R)
            t.append(-C.R @ m + np.array([v[0], v[1], 1.0]) * dist)
    R, t = np.array(R), np.array(t)
    f = np.full(len(R), float(f0))
    R, t, f, e, _ = _lm(R, t, f, X, px, c, 30)
    o = np.argsort(np.where(np.isfinite(e).all(1), (e ** 2).mean(1), np.inf))
    keep = []
    for i in o:                                                         # distinct solutions only
        if all(np.degrees(np.arccos(np.clip((np.trace(R[i].T @ R[j]) - 1) / 2, -1, 1))) > 4 for j in keep):
            keep.append(i)
        if len(keep) >= top:
            break
    noise = float(np.clip(np.median(e[keep[0]]) / 1.18, 2.0, 30.0))      # careless points must not invent a strange lens
    R, t, f, e, _ = _lm(R[keep], t[keep], f[keep], X, px, c, 40, None if locked else sf, f0, max(6.0, w / 200), noise)
    out = []
    for i in np.argsort((np.minimum(e, 50) ** 2).mean(1)):              # two starts may have ended in the same place
        if all(np.degrees(np.arccos(np.clip((np.trace(R[i].T @ R[j]) - 1) / 2, -1, 1))) > 1 for j in out):
            out.append(i)
    return [(Camera(f[i], R[i], t[i], w, h), e[i]) for i in out]


def other_starts(X, cam, noise, f0, sf, locked, n, seed=0):
    """More cameras that fit the picked points about as well, given how exact the points are (`noise`, in pixels)."""
    rng, px = np.random.default_rng(seed), cam.project(X)[0]
    noise, B, c = max(noise, 3.0), n, np.array([cam.cx, cam.cy])
    out = []
    for q in px + rng.normal(0, noise, (B,) + px.shape):
        R, t, f, _, _ = _lm(cam.R[None], cam.t[None], np.array([cam.f]), X, q, c, 15, None if locked else sf, f0, None, noise)
        out.append(Camera(f[0], R[0], t[0], cam.w, cam.h))
    return out


# ---------------------------------------------------------------- outlines

class Outline:
    """The edges of one mesh, prepared once."""

    def __init__(self, V, F, crease=32.0):
        self.F = F
        self.E, self.face, _ = edges_of(F)
        n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-30)
        a, b = self.face.T
        self.border = (a < 0) | (b < 0)                                 # edges with one face only: the mesh is open there, and is seen from both sides
        self.sharp = self.border | ((n[a] * n[b]).sum(1) < np.cos(np.radians(crease)))

    def points(self, cam, V, spacing, rng):
        """Points along the visible-candidate edges: pixel, depth, outward normal (2D), is-crease, edge (two corners), place along it."""
        F = self.F
        eye = cam.pos
        n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
        front = ((eye - V[F[:, 0]]) * n).sum(1) > 0
        a, b = self.face.T
        fa, fb = front[a] & (a >= 0), front[b] & (b >= 0)
        rim = (fa != fb) | self.border
        fold = ((fa & fb) | (self.border.any() & ~fa & ~fb)) & self.sharp & ~self.border
        i = np.nonzero(rim | fold)[0]
        if not len(i):
            return None
        P, z = cam.project(V[self.E[i]])
        ok = (z > 0).all(1)
        i, P, z = i[ok], P[ok], z[ok]
        d = P[:, 1] - P[:, 0]
        L = np.linalg.norm(d, axis=1)
        m = np.floor(L / spacing + rng.random(len(L))).astype(int)      # short edges get a point now and then
        k = np.repeat(np.arange(len(i)), m)
        if not len(k):
            return None
        s = (np.arange(len(k)) - np.repeat(np.cumsum(m) - m, m) + rng.random(len(k))) / np.maximum(m[k], 1)
        iz = (1 - s) / z[k, 0] + s / z[k, 1]
        p = P[k, 0] + d[k] * s[:, None]
        nn = np.stack([d[:, 1], -d[:, 0]], 1) / np.maximum(L, 1e-9)[:, None]
        g = np.where(fa[i], a[i], np.where(fb[i], b[i], np.maximum(a[i], b[i])))      # the face we look at: its third corner is inside
        T = F[g]
        e0, e1 = self.E[i].T
        third = np.where((T[:, 0] != e0) & (T[:, 0] != e1), T[:, 0], np.where((T[:, 1] != e0) & (T[:, 1] != e1), T[:, 1], T[:, 2]))
        q, _ = cam.project(V[third])
        nn *= -np.sign(((q - P[:, 0]) * nn).sum(1) + 1e-12)[:, None]
        return p, 1 / iz, nn[k], fold[i][k], self.E[i][k], s / z[k, 1] / iz


class Frame:
    """One picture as a small pyramid of linear light, lightly blurred, with a mask of usable pixels."""

    def __init__(self, lin, bad=None, levels=(1.0, 0.5, 0.25)):
        self.h, self.w = lin.shape[:2]
        self.low = next((s for s in (0.25, 0.5) if s * max(self.h, self.w) >= 400), 1.0)      # below that, neighbouring edges melt into one
        levels = set(levels) | {max(s, self.low) for s in levels}
        self.img, self.ok = {}, {}
        a = lin.astype(np.float32)
        good = np.ones(a.shape[:2], bool) if bad is None else ~bad
        for s in (1.0, 0.5, 0.25):
            if s in levels:
                self.img[s] = gaussian_filter(a, (0.6, 0.6, 0))
                self.ok[s] = good
            h, w = a.shape[0] // 2 * 2, a.shape[1] // 2 * 2
            a = (a[0:h:2, 0:w:2] + a[1:h:2, 0:w:2] + a[0:h:2, 1:w:2] + a[1:h:2, 1:w:2]) / 4
            good = good[0:h:2, 0:w:2] & good[1:h:2, 0:w:2] & good[0:h:2, 1:w:2] & good[1:h:2, 1:w:2]

    def camera(self, cam, s):
        """The camera for level s. (A picture with an odd size loses its last row or column on the way down.)"""
        c = cam.scaled(s)
        c.h, c.w = self.ok[s].shape
        return c


def outline_points(cam, proj, outlines, free, offsets=None, only=None, total=5000, seed=0, hidden=()):
    """Visible outline points of all parts at camera `cam`. Returns a dict of arrays (positions in cam's pixels)."""
    ms = proj.meshes(free, offsets, skip=hidden)
    buf = draw(cam, ms, cull=proj.cull())
    zmax = maximum_filter(np.where(np.isfinite(buf.z), buf.z, 1e12), 3)
    rng = np.random.default_rng(seed)
    got = []
    for V, F, i in ms:
        if only is not None and i not in only:
            continue
        r = outlines[i].points(cam, V, 2.0, rng)
        if r is None:
            continue
        p, z, n, fold, edge, along = r
        x, y = np.round(p[:, 0]).astype(int), np.round(p[:, 1]).astype(int)
        m = (x >= 3) & (x < cam.w - 3) & (y >= 3) & (y < cam.h - 3)
        m[m] = z[m] <= zmax[y[m], x[m]] * 1.002
        if m.any():
            got.append((p[m], z[m], n[m], fold[m], np.full(m.sum(), i), edge[m], along[m]))
    if not got:
        return None, buf
    per = max(60, total // len(got))
    sel = []
    for g in got:                                                       # no part may drown out the others
        k = len(g[1])
        j = rng.choice(k, per, replace=False) if k > per else np.arange(k)
        sel.append([x[j] for x in g])
    p, z, n, fold, part, edge, along = (np.concatenate(x) for x in zip(*sel))
    return dict(p=p, z=z, n=n, fold=fold, part=part, edge=edge, along=along, seen=sum(len(g[1]) for g in got), count={int(g[4][0]): len(g[1]) for g in got}), buf


def beside(S, far):
    """For every outline point: half the way to the next outline of the model that runs beside it (at most `far`)."""
    p, n, out = S["p"], S["n"], np.full(len(S["p"]), float(far))
    q = cKDTree(p).query_pairs(2 * far, output_type="ndarray")
    if len(q):
        q = np.concatenate([q, q[:, ::-1]])
        d = p[q[:, 1]] - p[q[:, 0]]
        across, along = np.abs((d * n[q[:, 0]]).sum(1)), np.abs(d[:, 0] * n[q[:, 0], 1] - d[:, 1] * n[q[:, 0], 0])
        m = (along < 1.5) & (across > 0.75) & (np.abs((n[q[:, 0]] * n[q[:, 1]]).sum(1)) > 0.85)
        np.minimum.at(out, q[m, 0], across[m] / 2)
    return out


def measure(S, img, ok, half):
    """For every outline point: how far along its normal the real edge is, how much to trust that, and whether the point lies on an
    edge at all (0-1; nan where align.exclude covers the picture)."""
    o = np.arange(-half - 4, half + 4.01, 0.5)
    u = S["p"][:, 0:1] + S["n"][:, 0:1] * o
    v = S["p"][:, 1:2] + S["n"][:, 1:2] * o
    q = sample(img, u, v)                                               # N × K × 3, linear light
    inn, out = o <= -2.5, o >= 2.5
    a, b = np.median(q[:, inn], 1), np.median(q[:, out], 1)
    pa, pb = perceptual(a), perceptual(b)
    contrast = np.linalg.norm(pb - pa, axis=1)
    ax = b - a
    t = ((q - a[:, None]) * ax[:, None]).sum(-1) / np.maximum((ax ** 2).sum(-1), 1e-9)[:, None]     # 0 = part, 1 = outside
    t = np.clip(t, -0.5, 1.5)
    g = np.gradient(gaussian_filter(t, (0, 1.6)), 0.5, axis=1)          # steepness per pixel
    m = np.abs(o) <= half
    gm, om = g[:, m], o[m]
    mine = np.abs(om) <= np.maximum(beside(S, half), 1.0)[:, None]      # beyond the middle, an edge rather belongs to the outline next to this one
    score = np.where(mine, gm, 0.5 * gm) - 0.10 * np.abs(om) / half * np.maximum(gm.max(1, keepdims=True), 0)
    j = np.clip(score.argmax(1), 1, len(om) - 2)
    k = np.arange(len(j))
    y0, y1, y2 = gm[k, j - 1], gm[k, j], gm[k, j + 1]
    den = np.minimum(y0 - 2 * y1 + y2, -1e-6)
    e = om[j] + np.clip(0.5 * (y0 - y2) / den, -1, 1) * 0.5
    far = np.abs(om[None] - om[j][:, None]) > 2.0                       # a second edge that is nearly as good = not sure
    second = np.where(far, np.where(mine, gm, 0.5 * gm), -1).max(1)
    sure = np.clip((y1 - np.maximum(second, 0)) / np.maximum(y1, 1e-6), 0, 1)
    noise = np.sqrt(((perceptual(q[:, inn]) - pa[:, None]) ** 2).sum(-1).mean(1) + ((perceptual(q[:, out]) - pb[:, None]) ** 2).sum(-1).mean(1)) + 0.004
    w = np.clip(contrast / (3 * noise) - 0.3, 0, 1) * np.clip(contrast / 0.05, 0, 1) * (0.15 + 0.85 * sure) * np.clip(y1 / 0.12, 0, 1)
    w = np.where(S["fold"], 0.4 * w, w)
    xi, yi = np.clip(np.round(u).astype(int), 0, img.shape[1] - 1), np.clip(np.round(v).astype(int), 0, img.shape[0] - 1)
    w = np.where(ok[yi, xi].all(1), w, 0)
    zero = np.abs(o) <= 1.0
    hit = np.clip(g[:, zero].max(1) / np.maximum(gm.max(1), 0.08), 0, 1) * np.clip(contrast / 0.06, 0, 1)
    return e, w, np.where(ok[yi, xi].all(1), hit, np.nan)


def fair(q):
    """Compare positions of a part by [(score, how much of its outline can be seen), …]: a part that hides behind another one
    has little outline to be wrong with, and that is no proof that it is there."""
    q = np.array(q, float)
    return q[:, 0] * (q[:, 1] / max(q[:, 1].max(), 1)) ** 0.25


class Solver:
    """Gauss-Newton on the outlines: camera (6), focal length, free joint angles, small turns and shifts of loose parts."""

    def __init__(self, proj, frame, cam, free, offsets=None, log=None, points=None):
        self.p, self.frame, self.cam, self.free = proj, frame, cam, dict(free)
        self.off = {k: np.array(v, float) for k, v in (offsets or {}).items()}
        self.out = [Outline(p.V, p.F) for p in proj.parts] if not hasattr(proj, "_outlines") else proj._outlines
        proj._outlines = self.out
        self.f0, self.log = cam.f, log
        self.hidden = ()
        self.points = points                                             # picked by hand: (3D, pixels, how exact they are in pixels)
        self.rest, self.tight = {}, 1.0                                  # loose parts are pulled towards this offset, this strongly (smaller = stronger)

    def score(self, s=0.25, cam=None, free=None, only=None, total=2500, seen=False):
        """Share of the drawn outline that lies on a real edge (0-1). Good fits give 0.6 and more. seen: also how much of it can be seen."""
        s = max(s, self.frame.low)
        c = self.frame.camera(cam or self.cam, s)
        S, _ = outline_points(c, self.p, self.out, free or self.free, self.off, only, total, hidden=self.hidden)
        if S is None:
            return (0.0, 0) if seen else 0.0
        _, _, hit = measure(S, self.frame.img[s], self.frame.ok[s], 5)
        free = np.isfinite(hit)                                          # behind a hand there is nothing to be right or wrong about
        w = np.where(S["fold"], 0.4, 1.0) * free
        share = float((np.nan_to_num(hit) * w).sum() / max(w.sum(), 1e-9))
        return (share, float(sum(n * free[S["part"] == i].mean() for i, n in S["count"].items()))) if seen else share

    def step(self, s, half, width, camera=True, focal=0.0, angles=(), loose=(), only=None, total=5000, gain=1.0, seed=0):
        """One update at picture scale s. `focal` is the standard deviation of log(f) around its first value (0 = fixed)."""
        s = max(s, self.frame.low)
        c = self.frame.camera(self.cam, s)
        S, _ = outline_points(c, self.p, self.out, self.free, self.off, only, total, seed, self.hidden)
        if S is None:
            raise R2CError("No part is visible from the current camera.")
        e, w, hit = measure(S, self.frame.img[s], self.frame.ok[s], half)
        uv = S["p"] - [c.cx, c.cy]
        z = S["z"]
        q = np.concatenate([uv * (z / c.f)[:, None], z[:, None]], 1)
        n = S["n"]
        g = np.stack([n[:, 0] * c.f / z, n[:, 1] * c.f / z, -(n * uv).sum(1) / z], 1)
        cols, prior, rhs = [], [], []
        names = []
        if camera:
            cols += [np.cross(q, g), g]
            prior += [1e-9] * 6
            rhs += [0] * 6
            names += ["cam"] * 6
        if camera and focal:
            cols.append((n * uv).sum(1)[:, None])
            prior.append(1 / focal ** 2)
            rhs.append(-np.log(self.cam.f / self.f0) / focal ** 2)
            names.append("f")
        X = (q - c.t) @ c.R
        M0 = self.p.matrices(self.free, self.off)
        bend = [i for i, p in enumerate(self.p.parts) if p.morph and (S["part"] == i).any()] if angles else []
        V0 = {i: self._corners(i, self.free, M0) for i in bend}
        for a in angles:
            h = 0.02 * self.p.unit(a)
            f1 = dict(self.free, **{a: self.free.get(a, 0.0) + h})
            M1 = self.p.matrices(f1, self.off)
            D = (M1 @ np.linalg.inv(M0) - np.eye(4)) / h
            d = D[S["part"]]
            dX = np.einsum("nij,nj->ni", d[:, :3, :3], X) + d[:, :3, 3]
            for i in bend:                                              # a shape that changes: follow the two corners of the edge
                m = S["part"] == i
                dV, k, u = (self._corners(i, f1, M1) - V0[i]) / h, S["edge"][m], S["along"][m][:, None]
                dX[m] = dV[k[:, 0]] * (1 - u) + dV[k[:, 1]] * u
            cols.append(((dX @ c.R.T) * g).sum(1)[:, None])
            prior.append(1e-9)
            rhs.append(0)
            names.append("a:" + a)
        for k in loose:
            q_, mid = self.p.groups[k]
            off, sg = self.off.get(k, np.zeros(6)), np.array([0.017] * 3 + [0.004 * self.p.size] * 3) * self.tight
            m, gw = np.isin(S["part"], q_)[:, None], g @ c.R
            cols += [np.cross(X - mid - off[3:], gw) * m, gw * m]
            prior += list(1 / sg ** 2)
            rhs += list((self.rest.get(k, 0) - off) / sg ** 2)
            names += ["o:" + k] * 6
        r = self._report(S, e, w, hit, s)
        if not cols or gain == 0:
            return r
        J = np.concatenate(cols, 1)
        ww = w / (1 + (e / width) ** 2) ** 2
        n_eff = max(ww.sum(), 1e-6)
        sc = np.maximum(np.sqrt((J ** 2 * ww[:, None]).sum(0) / n_eff), 1e-12)      # scale the unknowns to similar sizes
        Js = J / sc
        A = (Js * ww[:, None]).T @ Js
        b = (Js * ww[:, None]).T @ e
        k_pr = 0.5 * n_eff / 100                                        # priors weigh as much as a few per cent of the data
        A += np.diag(np.array(prior) * k_pr / sc ** 2) + np.eye(len(sc)) * 1e-6 * n_eff
        b += np.array(rhs) * k_pr / sc
        if camera and self.points is not None:                          # the picked points keep the outline from running off to other edges
            P, px, tol = self.points
            q = P @ c.R.T + c.t
            zz = np.maximum(q[:, 2], 1e-9)
            uv = q[:, :2] * (c.f / zz)[:, None]
            o = np.zeros_like(zz)
            gs = [np.stack([c.f / zz, o, -uv[:, 0] / zz], 1), np.stack([o, c.f / zz, -uv[:, 1] / zz], 1)]
            Jp = np.concatenate([np.concatenate([np.cross(q, g_), g_] + ([uv[:, i_:i_ + 1]] if focal else []), 1) for i_, g_ in enumerate(gs)])
            m = Jp.shape[1]
            Jp /= sc[:m]
            ep = ((px + 0.5) * s - 0.5 - [c.cx, c.cy] - uv).T.ravel()
            far = np.tile((ep.reshape(2, -1) ** 2).sum(0), 2) / (2.5 * tol * s) ** 2
            wp = (0.3 * self.frame.low / s if s < 1 or self.frame.low == 1 else 0.004) * n_eff / len(P) / (tol * s) ** 2 / np.sqrt(1 + far)      # at the end the outline alone decides
            A[:m, :m] += (Jp * wp[:, None]).T @ Jp
            b[:m] += (Jp * wp[:, None]).T @ ep
        d = np.linalg.solve(A, b) / sc * gain
        sd = np.sqrt(np.diag(np.linalg.inv(A))) / sc                    # for 1 px of noise per point
        i = 0
        if camera:
            dc = np.zeros(7)
            dc[:6] = d[:6]
            turn = np.linalg.norm(dc[:3])
            if turn > 0.1:
                dc[:6] *= 0.1 / turn
            i = 6
            if focal:
                dc[6] = np.clip(d[6], -0.1, 0.1)
                i = 7
            self.cam = self.cam.moved(dc)
        for a in angles:
            self.free[a] = self.free.get(a, 0.0) + float(np.clip(d[i], -8 * self.p.unit(a), 8 * self.p.unit(a)))
            i += 1
        for k in loose:
            self.off[k] = self.off.get(k, np.zeros(6)) + np.clip(d[i:i + 6], [-0.03] * 3 + [-0.01 * self.p.size] * 3, [0.03] * 3 + [0.01 * self.p.size] * 3)
            i += 6
        r["sd"] = {nm: float(v) for nm, v in zip(names, sd) if nm != "cam"}
        return r

    def _corners(self, i, free, M):
        return self.p.parts[i].shape(self.p.axes.values(free)) @ M[i, :3, :3].T + M[i, :3, 3]

    def _report(self, S, e, w, hit, s):
        """Distances in full-size pixels, for everything together and part by part."""
        m = w > 0.15
        a = np.abs(e) / s
        r = dict(median=float(np.median(a[m])) if m.any() else 99.0, p90=float(np.percentile(a[m], 90)) if m.any() else 99.0,
                 used=float(m.mean()), hit=float(np.nanmean(hit)) if np.isfinite(hit).any() else 0.0, n=int(m.sum()), S=S, e=e, w=w, sd={})
        r["parts"] = {self.p.names[j]: (float(np.median(a[q])), int(q.sum()))
                      for j in np.unique(S["part"]) for q in [m & (S["part"] == j)] if q.sum() >= 15}
        return r

    def refine(self, camera=True, focal=0.0, angles=(), loose=(), only=None, plan=((0.25, 6, 3.0, 6), (0.5, 6, 2.5, 5), (1.0, 5, 2.0, 4)), total=5000):
        """Coarse to fine. plan: (scale, search half-width, outlier width, steps)."""
        r = None
        for s, half, width, steps in plan:
            for k in range(steps):
                r = self.step(s, half, width, camera, focal, angles, loose, only, total, 1.0 if k else 0.8, seed=k)
        return r


def affected(proj, axis):
    """Numbers of the parts that move when this free axis moves."""
    d = 7.3 * proj.unit(axis)
    A, B = proj.matrices({}), proj.matrices({axis: d})
    a, b = proj.axes.values({}), proj.axes.values({axis: d})
    return [i for i, p in enumerate(proj.parts) if np.abs(A[i] - B[i]).max() > 1e-9 or (p.morph and a[p.morph[1]] != b[p.morph[1]])]


def reach(proj, axis):
    """How far from the assembled position a turning axis can be that never comes round again: until something it pushes has gone as far as the model is long."""
    try:
        a, b = proj.axes.values({}), proj.axes.values({axis: 360.0})
    except R2CError:                                                    # its formula does not reach that far
        return 180.0
    run = max([abs(b[k] - a[k]) for k, s in proj.axes.spec.items() if s["kind"] == "slide"] + [0.0])
    return float(np.clip(360 * proj.size / run, 180, 3600)) if run > 1e-6 * proj.size else 180.0


def search_angle(solver, axis, near=None, span=25.0, step=3.0, period=None):
    """Try the whole cycle of a free axis and return [(score, value)], best first; nothing, if what it moves cannot be seen from here.

    With `near`, only values around it are tried, in the turn it names: for a slow shaft behind, 390 is not the same as 30.
    A sliding axis has no cycle, and neither has a crank that drives a rack or a screw. Without `near` they are looked for around the
    assembled position. For a sliding one, steps are lengths (Project.unit).
    """
    turn, q = solver.p.axes.spec[axis]["kind"] == "turn", solver.p.unit(axis)
    full, step = period or solver.p.axes.period(axis), step * q
    P = full or 360.0
    only = affected(solver.p, axis)
    apart = (lambda a, b: abs((a - b + P / 2) % P - P / 2)) if turn and full else (lambda a, b: abs(a - b))      # what never comes round again is elsewhere after a turn
    least = 30 * solver.frame.w / 1920                                  # 60 pixels of outline at 1920 wide; the few that show through a gap prove nothing

    def score(cand):
        def one(a):
            try:
                return solver.score(0.25, free=dict(solver.free, **{axis: a}), only=only, total=1500, seen=True)
            except R2CError:                                            # the formula of a joint has no value there
                return 0.0, 0
        with ThreadPoolExecutor(max(1, min(8, (os.cpu_count() or 2) // 2))) as ex:
            q = list(ex.map(one, cand))
        return fair(q) if max(n for _, n in q) >= least else np.zeros(len(q))
    if near is not None or not full:
        mid, r = (near, span * q) if near is not None else (0.0, reach(solver.p, axis) if turn else 60 * q)
        cand = np.arange(mid - r, mid + r + 1e-9, step)
    else:
        turns, base = max(1, int(round(P / 360))), np.arange(0, min(P, 360), step)
        if turns > 3:                                                   # long cycle: first the angle within one turn, then which turn it is
            s, pick = score(base), []
            for i in np.argsort(-s):
                if len(pick) < 9 and all(abs((base[i] - base[j] + 180) % 360 - 180) > 1.5 * step for j in pick):
                    pick.append(i)
            base = np.concatenate([base[pick] + d for d in (0, -step / 2, step / 2)])
        cand = (base + 360 * np.unique(np.linspace(0, turns - 1, min(turns, 240)).round())[:, None]).ravel()
    sc = score(cand)
    if not sc.any():
        return []
    best = []
    for i in np.argsort(-sc):
        if all(apart(cand[i], a) > 2.5 * step for _, a in best):
            best.append((float(sc[i]), float(cand[i])))
        if len(best) >= 5:
            break
    out = []
    a0, c0 = dict(solver.free), solver.cam
    for _, a in best:                                                   # polish each candidate, then compare again
        solver.free = dict(a0, **{axis: a})
        try:
            for s, half, width, n in ((0.25, 5, 3.0, 4), (0.5, 4, 2.0, 2)):
                for k in range(n):
                    solver.step(s, half, width, camera=False, angles=(axis,), only=only, total=2000, seed=k)
            q = solver.score(0.5, only=only, total=2500, seen=True)
        except R2CError:                                                # there it is hidden behind other parts
            continue
        if q[1] >= least:
            out.append((q, solver.free[axis]))
    solver.free, solver.cam = a0, c0
    if not out:
        return []
    out = sorted(zip(fair([q for q, _ in out]).tolist(), [v for _, v in out]), reverse=True)
    res = []
    for s, a in out:
        if all(apart(a, b) > 1.5 * step for _, b in res):
            res.append((s, a % P if turn and full and near is None else a))      # 390 may be asked for, and is another place for what never comes round again
    return res
