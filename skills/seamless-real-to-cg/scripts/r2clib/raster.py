"""Camera model and a small software rasteriser (numpy only).

The same camera and the same triangles are used for fitting, for the photo textures and for Blender,
so what was aligned here is exactly what gets rendered there.

Conventions: pixel centres sit on whole numbers, x to the right, y down. World -> camera: q = R @ X + t,
with camera x right, y down, z forward. Lengths are in the units of the 3D files.
"""
import numpy as np


def rot_vec(w):
    """Rotation matrix for a rotation vector (radians)."""
    w = np.asarray(w, float)
    a = np.linalg.norm(w)
    if a < 1e-12:
        return np.eye(3)
    k = w / a
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(a) * K + (1 - np.cos(a)) * K @ K


def quat(R):
    """Unit quaternion (w, x, y, z) with w >= 0."""
    R = np.asarray(R, float)
    K = np.array([
        [R[0, 0] - R[1, 1] - R[2, 2], 0, 0, 0],
        [R[0, 1] + R[1, 0], R[1, 1] - R[0, 0] - R[2, 2], 0, 0],
        [R[0, 2] + R[2, 0], R[1, 2] + R[2, 1], R[2, 2] - R[0, 0] - R[1, 1], 0],
        [R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1], R[0, 0] + R[1, 1] + R[2, 2]]]) / 3.0
    w, V = np.linalg.eigh(K)
    q = V[[3, 0, 1, 2], np.argmax(w)]
    return q if q[0] >= 0 else -q


class Camera:
    def __init__(self, f, R, t, w, h, cx=None, cy=None):
        self.f, self.w, self.h = float(f), int(w), int(h)
        self.R, self.t = np.asarray(R, float).reshape(3, 3), np.asarray(t, float).reshape(3)
        self.cx = (w - 1) / 2.0 if cx is None else float(cx)
        self.cy = (h - 1) / 2.0 if cy is None else float(cy)

    # -- basics
    @property
    def pos(self):
        """Camera position in the world."""
        return -self.R.T @ self.t

    def to_cam(self, X):
        return np.asarray(X, float) @ self.R.T + self.t

    def project(self, X):
        """World points -> pixels (…, 2) and depth."""
        q = self.to_cam(X)
        z = q[..., 2]
        zz = np.where(np.abs(z) < 1e-9, 1e-9, z)
        return np.stack([self.f * q[..., 0] / zz + self.cx, self.f * q[..., 1] / zz + self.cy], -1), z

    def rays(self, px):
        """World directions (depth 1 along the view axis) of pixels (…, 2)."""
        px = np.asarray(px, float)
        d = np.stack([(px[..., 0] - self.cx) / self.f, (px[..., 1] - self.cy) / self.f, np.ones(px.shape[:-1])], -1)
        return d @ self.R

    def scaled(self, s):
        """The same camera for a picture that is s times as large."""
        return Camera(self.f * s, self.R, self.t, int(round(self.w * s)), int(round(self.h * s)),
                      (self.cx + 0.5) * s - 0.5, (self.cy + 0.5) * s - 0.5)

    def moved(self, d):
        """Left-multiplied small change: d = [rotation 3, translation 3, log focal]."""
        dR = rot_vec(d[:3])
        return Camera(self.f * np.exp(d[6] if len(d) > 6 else 0.0), dR @ self.R, dR @ self.t + d[3:6],
                      self.w, self.h, self.cx, self.cy)

    def to_json(self):
        return dict(f=self.f, R=self.R.tolist(), t=self.t.tolist(), w=self.w, h=self.h, cx=self.cx, cy=self.cy)

    @staticmethod
    def from_json(d):
        return Camera(d["f"], d["R"], d["t"], d["w"], d["h"], d.get("cx"), d.get("cy"))

    @staticmethod
    def look_at(eye, target, up, f, w, h, roll=0.0):
        eye, target, up = (np.asarray(v, float) for v in (eye, target, up))
        z = target - eye
        z /= np.linalg.norm(z)
        x = np.cross(z, up)
        if np.linalg.norm(x) < 1e-6:
            x = np.cross(z, [1.0, 0.0, 0.0] if abs(z[0]) < 0.9 else [0.0, 1.0, 0.0])
        x /= np.linalg.norm(x)
        y = np.cross(z, x)
        R = np.stack([x, y, z])
        R = rot_vec([0, 0, np.radians(roll)]) @ R
        return Camera(f, R, -R @ eye, w, h)


class Buffers:
    """What one drawing gives: depth z (inf = nothing), part number (-1 = nothing), triangle number."""

    def __init__(self, z, part, tri, corners=None, faces=None):
        self.z, self.part, self.tri, self._x, self._f = z, part, tri, corners, faces

    def normals(self, t):
        """Unit normals of the triangles with these numbers, in camera coordinates."""
        if not len(t):
            return np.zeros((0, 3), np.float32)
        seen = np.zeros(len(self._f), bool)                              # every triangle once, and only those that can be seen
        seen[t] = True
        P, N = self._x[self._f[seen]], np.zeros((len(self._f), 3), np.float32)
        n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        N[seen] = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-30)
        return N[t]

    def point(self, cam, x, y):
        """(part number, place on its surface) at this pixel, or None."""
        i, j = int(round(y)), int(round(x))
        if not (0 <= i < self.z.shape[0] and 0 <= j < self.z.shape[1]) or self.part[i, j] < 0:
            return None
        z = float(self.z[i, j])
        return int(self.part[i, j]), (np.array([(j - cam.cx) * z / cam.f, (i - cam.cy) * z / cam.f, z]) - cam.t) @ cam.R

    def normal(self):
        """The same as a picture (0 where nothing was drawn)."""
        out, m = np.zeros(self.z.shape + (3,), np.float32), self.tri >= 0
        out[m] = self.normals(self.tri[m])
        return out


def draw(cam, meshes, cull=True, chunk=4_000_000):
    """Draw (V, F, number) meshes, V in world coordinates.

    Each triangle is filled row by row (exact spans), so the work is about the number of covered pixels.
    `cull` skips faces that look away; it needs closed meshes with outward normals. True, False, or a list with one answer for every number.
    """
    w, h = cam.w, cam.h
    X, F, I, n = [], [], [], 0
    for V, f, k in meshes:
        if len(f):
            X.append(cam.to_cam(V))
            F.append(f + n)
            I.append(np.full(len(f), k, np.int32))
            n += len(V)
    iz_buf, tri_buf = np.zeros(w * h), np.full(w * h, -1, np.int64)
    if not X:
        return Buffers(np.full((h, w), np.inf, np.float32), np.full((h, w), -1, np.int32), tri_buf.reshape(h, w))
    X, F, I = np.concatenate(X), np.concatenate(F), np.concatenate(I)
    z = X[:, 2]
    near = 1e-4 * max(1e-9, float(np.median(np.abs(z))))
    good = z > near
    iz = np.where(good, 1.0 / np.maximum(z, near), 0.0)
    u, v = cam.f * X[:, 0] * iz + cam.cx, cam.f * X[:, 1] * iz + cam.cy
    f = F[:, 0], F[:, 1], F[:, 2]
    U, V = [u[q] for q in f], [v[q] for q in f]
    area = (U[1] - U[0]) * (V[2] - V[0]) - (U[2] - U[0]) * (V[1] - V[0])
    # a face that looks at the camera has a negative `area` here: outward normal, y down
    ok = area < -1e-9
    if cull is not True:
        ok |= (area > 1e-9) & (True if cull is False else ~np.asarray(cull)[I])
    if not good.all():
        ok &= good[f[0]] & good[f[1]] & good[f[2]]
    lo, hi = (lambda q: np.minimum(np.minimum(q[0], q[1]), q[2])), (lambda q: np.maximum(np.maximum(q[0], q[1]), q[2]))
    y0, y1 = np.maximum(np.ceil(lo(V) - 1e-7), 0), np.minimum(np.floor(hi(V) + 1e-7), h - 1)
    x0, x1 = np.maximum(np.ceil(lo(U) - 1e-7), 0), np.minimum(np.floor(hi(U) + 1e-7), w - 1)
    T = np.nonzero(ok & (y1 >= y0) & (x1 >= x0))[0]                      # most triangles of a fine mesh fall between the pixels
    Z = [iz[q[T]] for q in f]
    o = np.argsort(hi(Z), kind="stable")                                 # roughly from far to near, see below
    T, Z = T[o], [q[o] for q in Z]
    if not len(T):
        return _finish(iz_buf, tri_buf, I, X, F, w, h)
    U, V, area = [q[T] for q in U], [q[T] for q in V], area[T]
    y0, y1 = y0[T].astype(np.int64), y1[T].astype(np.int64)
    back = area > 0                                                      # make every triangle turn the same way round
    for q in (U, V, Z):
        q[1], q[2] = np.where(back, q[1], q[2]), np.where(back, q[2], q[1])
    area = np.abs(area)
    A = [V[i] - V[(i + 1) % 3] for i in range(3)]                        # edge i goes from corner i to i+1: A x + B y + C >= 0 inside
    B = [U[(i + 1) % 3] - U[i] for i in range(3)]
    C = [-(A[i] * U[i] + B[i] * V[i]) for i in range(3)]
    a, b, c = (sum(M[i] * Z[(i + 2) % 3] for i in range(3)) / area for M in (A, B, C))      # 1/z is linear on the screen
    rows = y1 - y0 + 1
    rt = np.repeat(np.arange(len(T)), rows)
    ry = y0[rt] + (np.arange(len(rt)) - np.repeat(np.cumsum(rows) - rows, rows))
    left, right = np.zeros(len(rt)), np.full(len(rt), float(w - 1))
    for i in range(3):
        Ai, D = A[i][rt], B[i][rt] * ry + C[i][rt]
        with np.errstate(divide="ignore", invalid="ignore"):
            x = -D / Ai
        left = np.where(Ai > 1e-12, np.maximum(left, x), left)
        right = np.where(Ai < -1e-12, np.minimum(right, x), right)
        right = np.where((np.abs(Ai) <= 1e-12) & (D < -1e-9), -1.0, right)
    xl, xr = np.ceil(left - 1e-7).astype(np.int64), np.floor(right + 1e-7).astype(np.int64)
    m = xr >= xl
    rt, ry, xl, cnt = rt[m], ry[m], xl[m], (xr - xl + 1)[m]
    ends = np.cumsum(cnt)
    s = 0
    while s < len(cnt):
        base = ends[s - 1] if s else 0
        e = max(s + 1, int(np.searchsorted(ends, base + chunk, side="right")))
        k = np.repeat(np.arange(s, e), cnt[s:e])
        x = xl[k] + np.arange(len(k)) - np.repeat(ends[s:e] - cnt[s:e] - base, cnt[s:e])
        t, y = rt[k], ry[k]
        d, p = a[t] * x + b[t] * y + c[t], y * w + x
        while True:                                                      # the last write to a pixel wins. What is nearer than that is written again,
            m = d > iz_buf[p]                                            # which is rare, because near triangles come last
            if not m.any():
                break
            d, p, t = d[m], p[m], t[m]
            iz_buf[p], tri_buf[p] = d, T[t]
        s = e
    return _finish(iz_buf, tri_buf, I, X, F, w, h)


def _finish(iz, tri, ids, corners, faces, w, h):
    hit = tri >= 0
    z = np.full(w * h, np.inf, np.float32)
    z[hit] = 1.0 / iz[hit]
    part = np.full(w * h, -1, np.int32)
    part[hit] = ids[tri[hit]]
    return Buffers(z.reshape(h, w), part.reshape(h, w), tri.reshape(h, w), corners, faces)


def clip(V, F, d, c):
    """The part of a mesh with d·x > c; triangles on the border are cut."""
    s = V @ d - c
    inside = s[F] > 0
    k, n, r = inside.sum(1), len(V), np.arange
    X, Y = [V], [F[k == 3]]
    for want in (1, 2):
        f = F[k == want]
        if len(f):
            j = (inside[k == want] == (want == 1)).argmax(1)            # the corner that is alone on its side
            i = r(len(f))
            a, b, e = f[i, j], f[i, (j + 1) % 3], f[i, (j + 2) % 3]
            X += [V[a] + (V[q] - V[a]) * (s[a] / (s[a] - s[q]))[:, None] for q in (b, e)]
            p, q = n + i, n + len(f) + i
            n += 2 * len(f)
            Y += [np.stack([a, p, q], 1)] if want == 1 else [np.stack([p, b, e], 1), np.stack([p, e, q], 1)]
    return np.concatenate(X), np.concatenate(Y)


def sample(img, x, y):
    """Bilinear look-up of an H×W or H×W×C picture at pixel positions (clamped at the border)."""
    h, w = img.shape[:2]
    x = np.clip(x, 0, w - 1.001)
    y = np.clip(y, 0, h - 1.001)
    x0, y0 = x.astype(np.int64), y.astype(np.int64)
    fx, fy = (x - x0), (y - y0)
    if img.ndim == 3:
        fx, fy = fx[..., None], fy[..., None]
    i = y0 * w + x0
    F = img.reshape(h * w, -1) if img.ndim == 3 else img.reshape(-1)
    return ((F[i] * (1 - fx) + F[i + 1] * fx) * (1 - fy) + (F[i + w] * (1 - fx) + F[i + w + 1] * fx) * fy).astype(np.float32)


def line_picture(cam, buffers, crease=35.0):
    """Outline of every part and its sharp edges, as a mask: 1 = outline, 2 = crease."""
    Z, P, N = buffers.z, buffers.part, buffers.normal()
    out = np.zeros(Z.shape, np.uint8)
    c = np.cos(np.radians(crease))
    Zf = np.where(np.isfinite(Z), Z, 1e12)
    for ax, sh in ((0, 1), (0, -1), (1, 1), (1, -1)):
        Z2, P2, N2 = np.roll(Zf, sh, ax), np.roll(P, sh, ax), np.roll(N, sh, ax)
        tol = 0.003 * Zf
        edge = (P >= 0) & (Zf <= Z2 + tol) & (P != P2)
        jump = (P >= 0) & (P == P2) & (Zf < Z2 - 4 * tol)
        fold = (P >= 0) & (P == P2) & ((N * N2).sum(-1) < c) & (Zf <= Z2)
        out[(jump | fold) & (out == 0)] = 2
        out[edge] = 1
    out[[0, -1]] = 0
    out[:, [0, -1]] = 0
    return out
