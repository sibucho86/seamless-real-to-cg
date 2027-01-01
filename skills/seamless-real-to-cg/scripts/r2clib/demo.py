"""The practice set: a small gear reducer, made from formulas, with a clip whose camera and angles are known.

`r2c.py demo DIR` writes the 3D files, the clip, a finished project.json and runs everything on it. Use it to see
whether a computer is ready, and to learn what good intermediate results look like.
"""
import json
import os
import shutil

import numpy as np

from . import meshio
from .util import SCRIPTS, R2CError, read_json, write_json

ASSETS = os.path.join(os.path.dirname(SCRIPTS), "assets", "demo")
MODULE, Z1, Z2 = 1.5, 12, 36
X1, X2, ZC = -18.0, 18.0, 37.5                      # crank axis, output axis, height of both


# ---------------------------------------------------------------- flat shapes

def circle(x, y, r, n=64):
    a = np.arange(n) * 2 * np.pi / n
    return np.stack([x + r * np.cos(a), y + r * np.sin(a)], 1)


def rounded(x0, y0, x1, y1, r, n=8):
    a = np.linspace(0, np.pi / 2, n + 1)
    c = [(x1 - r, y1 - r, 0), (x0 + r, y1 - r, 1), (x0 + r, y0 + r, 2), (x1 - r, y0 + r, 3)]
    return np.concatenate([np.stack([x + r * np.cos(a + q * np.pi / 2), y + r * np.sin(a + q * np.pi / 2)], 1) for x, y, q in c])


def slot(x0, y0, x1, y1, r0, r1, n=24):
    """Two round ends joined by straight sides."""
    d = np.array([x1 - x0, y1 - y0], float)
    a0 = np.arctan2(d[1], d[0])
    b = np.arcsin((r0 - r1) / np.linalg.norm(d))
    e = np.linspace(-np.pi / 2 + b, np.pi / 2 - b, n)
    s = np.linspace(np.pi / 2 - b, 3 * np.pi / 2 + b, n)
    return np.concatenate([np.stack([x1 + r1 * np.cos(a0 + e), y1 + r1 * np.sin(a0 + e)], 1),
                           np.stack([x0 + r0 * np.cos(a0 + s), y0 + r0 * np.sin(a0 + s)], 1)])


def gear(x, y, z, m=MODULE, phase=0.0, backlash=0.12):
    """Involute spur gear, 20 degrees."""
    r, rb, ra, rf = m * z / 2, m * z / 2 * np.cos(np.radians(20)), m * (z / 2 + 1), m * (z / 2 - 1.2)
    inv = lambda a: np.tan(a) - a
    rr = np.linspace(max(rf, rb), ra, 7)
    half = np.pi / (2 * z) - backlash / (2 * r) + inv(np.radians(20)) - inv(np.arccos(np.clip(rb / rr, -1, 1)))
    flank = np.concatenate([[[rf, half[0]]], np.stack([rr, half], 1)]) if rf < rb else np.stack([rr, half], 1)
    P = []
    for k in range(z):
        a = phase + 2 * np.pi * k / z
        P += [[q, a - h] for q, h in flank] + [[q, a + h] for q, h in flank[::-1]]
    P = np.array(P)
    return np.stack([x + P[:, 0] * np.cos(P[:, 1]), y + P[:, 0] * np.sin(P[:, 1])], 1)


def _area(p):
    return 0.5 * float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))


def triangulate(outer, holes=()):
    """Ear clipping with the holes joined to the outline by bridges. Returns (points, triangles)."""
    loops = [outer if _area(outer) > 0 else outer[::-1]] + [h if _area(h) < 0 else h[::-1] for h in holes]
    P = np.concatenate(loops)
    start = np.cumsum([0] + [len(q) for q in loops])
    ring = list(range(len(loops[0])))
    order = sorted(range(1, len(loops)), key=lambda i: -loops[i][:, 0].max())
    for i in order:
        h = list(range(start[i], start[i + 1]))
        k = int(np.argmax(P[h][:, 0]))
        M = P[h[k]]
        best, bj = None, None
        for j in range(len(ring)):                                       # nearest ring point to the right that can be seen
            A = P[ring[j]]
            if A[0] < M[0] - 1e-9:
                continue
            d = float(((A - M) ** 2).sum())
            if best is not None and d >= best:
                continue
            a, b = P[ring], P[np.roll(ring, -1)]
            o = lambda p, q, r: (q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (r[..., 0] - p[..., 0])
            hit = (o(M, A, a) * o(M, A, b) < -1e-12) & (o(a, b, M) * o(a, b, A) < -1e-12)
            if not hit.any():
                best, bj = d, j
        ring = ring[:bj + 1] + h[k:] + h[:k + 1] + ring[bj:]
    T, guard = [], 0
    ring = list(ring)
    i = 0
    while len(ring) > 3 and guard < 200000:
        n = len(ring)
        a, b, c = ring[i - 1], ring[i % n], ring[(i + 1) % n]
        A, B, C = P[a], P[b], P[c]
        cr = (B[0] - A[0]) * (C[1] - A[1]) - (B[1] - A[1]) * (C[0] - A[0])
        ok = cr > 1e-12
        if ok:
            Q = P[[q for q in ring if q not in (a, b, c)]]
            s = lambda p, q: (q[0] - p[0]) * (Q[:, 1] - p[1]) - (q[1] - p[1]) * (Q[:, 0] - p[0])
            ok = not ((s(A, B) >= -1e-12) & (s(B, C) >= -1e-12) & (s(C, A) >= -1e-12)).any()
        if ok or guard > 100000:
            T.append((a, b, c))
            del ring[i % n]
            i = i % max(len(ring), 1)
            guard = 0 if ok else guard
        else:
            i = (i + 1) % n
            guard += 1
    T.append(tuple(ring))
    return P, np.array(T), [(start[i], start[i + 1]) for i in range(len(loops))]


def extrude(outer, a, b, holes=(), axis="y"):
    """Flat shape -> closed solid between two planes. axis y: the shape lies in (x, z); axis z: in (x, y)."""
    P, T, loops = triangulate(np.asarray(outer, float), [np.asarray(h, float) for h in holes])
    n = len(P)
    lift = lambda v: np.stack([P[:, 0], np.full(n, v), P[:, 1]], 1) if axis == "y" else np.stack([P[:, 0], P[:, 1], np.full(n, v)], 1)
    V = np.concatenate([lift(a), lift(b)])
    F = [T[:, ::-1], T + n]
    for s, e in loops:
        i = np.arange(s, e)
        j = np.roll(i, -1)
        F += [np.stack([i, j, j + n], 1), np.stack([i, j + n, i + n], 1)]
    F = np.concatenate(F)
    V, F = meshio.weld(V[F])
    return (V, F) if meshio.check(V, F)[1] > 0 else (V, F[:, ::-1])


def join(*solids):
    V, F, n = [], [], 0
    for v, f in solids:
        V.append(v)
        F.append(f + n)
        n += len(v)
    return np.concatenate(V), np.concatenate(F)


def shapes():
    box = lambda r=5, g=0.0: rounded(-34 - g, 4 - g, 52 + g, 71 + g, r)
    spokes = [circle(X2 + 15.5 * np.cos(a), ZC + 15.5 * np.sin(a), 5.2, 40) for a in np.radians(np.arange(5) * 72 + 20)]
    screws = [extrude(circle(x, z, 2.4, 32), -15.6, -14) for x in (-29.5, 47.5) for z in (8.8, 66.4)]
    arrow = np.array([[X2 + 15, ZC - 2.2], [X2 + 15, ZC - 6], [X2 + 25, ZC], [X2 + 15, ZC + 6], [X2 + 15, ZC + 2.2]])
    a = np.linspace(0.32, 2 * np.pi - 0.32, 48)
    hub = np.stack([X2 + 7.5 * np.cos(a), ZC + 7.5 * np.sin(a)], 1)
    return {
        "base": join(extrude(rounded(-44, -30, 62, 26, 6), 0, 5, axis="z"), extrude(box(), -10, 10, [rounded(-30, 8, 48, 67, 2)]),
                     extrude(box(6, 1.5), 10, 14)),
        "cover": join(extrude(box(), -14, -10, [circle(X1, ZC, 5.6), circle(X2, ZC, 5.6)]), *screws),
        "crank": join(extrude(circle(X1, ZC, 5), -25, 9), extrude(slot(X1, ZC, X1 + 20, ZC, 7, 5.5), -26, -22), extrude(circle(X1 + 20, ZC, 4.6, 48), -41, -25)),
        "pinion": extrude(gear(X1, ZC, Z1), -7, 7),
        "gear": extrude(gear(X2, ZC, Z2, phase=np.pi / Z2), -5.5, 5.5, spokes),
        "pointer": join(extrude(circle(X2, ZC, 5), -18, 9), extrude(np.concatenate([arrow, hub]), -19, -16)),
    }


PROJECT = {
    "schema": 1,
    "title": "Gear reducer 12:36",
    "video": {"file": "footage.mp4"},
    "up": "z",
    "parts": {
        "base": {"file": "parts/base.stl", "color": "#2c3038"},
        "cover": {"file": "parts/cover.stl", "color": "#2f6fb5"},
        "crank": {"file": "parts/crank.stl", "color": "#eceae4", "axis": "crank"},
        "pinion": {"file": "parts/pinion.stl", "color": "#f08a24", "axis": "crank"},
        "gear": {"file": "parts/gear.stl", "color": "#2aa587", "axis": "output"},
        "pointer": {"file": "parts/pointer.stl", "color": "#cf3a2c", "axis": "output"},
    },
    "axes": {
        "crank": {"at": [X1, 0, ZC], "dir": "-y"},
        "output": {"at": [X2, 0, ZC], "dir": "-y", "follows": "crank", "ratio": "-12/36"},
    },
    "cut": {"in": 1.75, "out": 3.25, "fade": 0.5, "settle": 0.8},
    "align": {"focal_35mm": 32},
    "cg": {
        "seconds": 15.1,
        "camera": [
            {"t": 2.0},
            {"t": 4.6, "orbit": -22, "lift": 4, "zoom": 1.25, "look": [6, 0, 37.5]},
            {"t": 10.2, "orbit": -34, "lift": 2, "zoom": 1.45, "look": [2, 0, 37.5]},
            {"t": 12.8},
        ],
        "effects": [
            {"do": "ghost", "part": "cover", "from": 1.8, "to": 12.8},
            {"do": "ghost", "part": "crank", "amount": 0.75, "from": 4.2, "to": 11.4},
            {"do": "tint", "part": "pinion", "color": "#ffb000", "from": 4.4, "to": 6.2},
            {"do": "tint", "part": "gear", "color": "#ffb000", "from": 6.0, "to": 7.8},
        ],
        "labels": [
            {"text": "12 teeth", "at": "pinion", "from": 4.4, "to": 10.4, "offset": [-130, -170]},
            {"text": "36 teeth", "at": "gear", "from": 6.0, "to": 10.4, "offset": [190, -190]},
        ],
        "captions": [
            {"text": "3 turns in, 1 turn out", "from": 7.6, "to": 11.8},
        ],
    },
    "output": {"name": "demo"},
}


def write_parts(folder):
    for k, (V, F) in shapes().items():
        closed, vol = meshio.check(V, F)
        if not closed or vol <= 0:
            raise R2CError("demo part %s is not a closed solid" % k)
        os.makedirs(os.path.join(folder, "parts"), exist_ok=True)
        meshio.save_stl(os.path.join(folder, "parts", k + ".stl"), V, F)


def pick_points(truth, key, n=9, error=4.0, seed=1):
    """Stand-in for a person who clicks on corners: true positions plus a few pixels of error."""
    from .raster import Camera, draw
    rng = np.random.default_rng(seed)
    cam = Camera.from_json(truth["cameras"][key])
    sh = shapes()
    ms = [(V, F, i) for i, (V, F) in enumerate(sh.values())]
    z = draw(cam, ms).z
    L = [o["xyz"] for k in ("base", "cover") for o in meshio.landmarks(*sh[k])]
    L = np.array(L)
    px, d = cam.project(L)
    x, y = np.round(px).astype(int).T
    ok = (x > 20) & (x < cam.w - 20) & (y > 20) & (y < cam.h - 20)
    ok[ok] = d[ok] < z[y[ok], x[ok]] + 1.5
    L, px = L[ok], px[ok]
    i = [int(np.argmin(px[:, 0]))]                                       # spread over the picture
    while len(i) < min(n, len(L)):
        i.append(int(np.argmax(np.min(np.linalg.norm(px[:, None] - px[i][None], axis=2), axis=1))))
    q = px[i] + rng.normal(0, error, (len(i), 2))
    return [[[round(float(v), 2) for v in L[j]], round(float(q[k, 0]), 1), round(float(q[k, 1]), 1)] for k, j in enumerate(i)]


def occupied(folder):
    """Is there anything in this folder that the practice project could overwrite?"""
    return os.path.isdir(folder) and bool(os.listdir(folder))


def create(folder, seed=1):
    """Write the whole practice project into `folder`."""
    clip, truth = os.path.join(ASSETS, "footage.mp4"), os.path.join(ASSETS, "truth.json")
    if not os.path.isfile(clip):
        raise R2CError("The practice clip is missing: %s" % clip, "Download the skill again, or make the clip with tools/make_demo_clip.py.")
    os.makedirs(folder, exist_ok=True)
    write_parts(folder)
    shutil.copyfile(clip, os.path.join(folder, "footage.mp4"))
    t = read_json(truth)
    p = json.loads(json.dumps(PROJECT))
    k = int(round(p["cut"]["in"] * t["fps"])) + int(round(p["cut"]["fade"] * t["fps"])) // 2
    p["align"]["in"] = {"points": pick_points(t, k, seed=seed)}
    write_json(os.path.join(folder, "project.json"), p)
    return p
