"""Find the light of the footage, so that the CG looks as if it stood in the same room.

First the shadows on flat faces tell where the main lamp is. Then the machine is drawn once for that lamp and once for every
lamp of a dome of soft lamps, at both aligned frames. Light adds up, so the real picture must be a sum of these drawings;
the weights are the light. What is left over goes into the colours of the parts and of the table.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy.ndimage import binary_erosion
from scipy.optimize import nnls

from . import cg, exr, shade
from .color import LUMA, delta_e, hex_lin, lab, luma
from .raster import Camera, draw
from .track import exclude_mask, world_points
from .util import R2CError, read_json, save_png, say, sheet, write_json

LONG = 384                                                              # long side of the small pictures used here
TABLE0 = 0.5                                                            # brightness of the table in the test drawings


def views(proj, clip, A):
    out = []
    for key in ("in", "out"):
        s = A[key]
        full = Camera.from_json(s["camera"])
        q = LONG / max(full.w, full.h)
        w, h = int(round(full.w * q / 2)) * 2, int(round(full.h * q / 2)) * 2
        q = w / full.w
        cam = Camera(full.f * q, full.R, full.t, w, h, (full.cx + 0.5) * q - 0.5, (full.cy + 0.5) * q - 0.5)
        off = {k: np.array(v) for k, v in s["offsets"].items()}
        b = draw(cam, proj.meshes(s["angles"], off), cull=proj.cull())
        X, kind, _ = world_points(proj, cam, b)
        T = clip.linear(s["frame"], (w, h))
        bad = exclude_mask(proj, clip, s["frame"])
        ok = np.ones((h, w), bool)
        if bad is not None:
            y, x = np.mgrid[:h, :w]
            ok = ~bad[np.minimum((y / q).astype(int), clip.h - 1), np.minimum((x / q).astype(int), clip.w - 1)]
        part = np.where(kind == 3, -1, np.where(kind == 0, -2, b.part))
        r = np.linalg.norm((X - proj.center) - ((X - proj.center) @ proj.up)[..., None] * proj.up, axis=-1)
        use = np.zeros((h, w), bool)
        for i in np.unique(part):
            m = part == i
            use |= binary_erosion(m, iterations=3 if i < 0 else 2 if m.sum() > 1500 else 1)
        wall = use & ok & ((part == -2) | (part == -1))
        use &= ok & (part > -2) & ((part >= 0) | (r < 1.3 * proj.size))
        full = T >= 0.97 * (1 if clip.look.kind == "sdr" else clip.look.peak)           # burnt out: only says "at least this bright"
        out.append(dict(key=key, cam=cam, M=proj.matrices(s["angles"], off), values=proj.axes.values(s["angles"]), T=T, part=part, full=full, wall=wall, buf=b,
                        some=use & ~full.all(-1), use=use & ~full.any(-1)))
    return out


def _stack(V, per_view):
    """per_view[v]: L × H × W × 3 -> L × N × 3 for the used pixels (at most 12 000 per view), and which channels are burnt out."""
    B, T, p, v, o = [], [], [], [], []
    for k, (q, b) in enumerate(zip(V, per_view)):
        y, x = np.nonzero(q["some"])
        s = np.random.default_rng(k).permutation(len(y))[:12000]
        y, x = y[s], x[s]
        B.append(b[:, y, x])
        T.append(q["T"][y, x])
        p.append(q["part"][y, x])
        v.append(np.full(len(y), k))
        o.append(q["full"][y, x])
    return np.concatenate(B, 1).astype(float), np.concatenate(T).astype(float), np.concatenate(p), np.concatenate(v), np.concatenate(o)


def _coarse(meshes, cell):
    """The same shapes with corners closer than `cell` put together: small shadow maps need no more, and are drawn much faster."""
    out = []
    for X, F, i in meshes:
        q = np.round(X / cell).astype(np.int64)
        q -= q.min(0)
        m = q.max(0) + 1
        _, first, inv = np.unique((q[:, 0] * m[1] + q[:, 1]) * m[2] + q[:, 2], return_index=True, return_inverse=True)
        G = inv[F]
        out.append((X[first], G[(G[:, 0] != G[:, 1]) & (G[:, 1] != G[:, 2]) & (G[:, 2] != G[:, 0])], i))
    return out


class Shadows:
    """Looks for the direction of the main lamp: its shadow must explain the dark patches on flat faces."""

    def __init__(self, proj, V):
        self.p, self.V, self.groups, self.where = proj, V, [], []
        for k, q in enumerate(V):
            y, x = np.nonzero(q["use"] & (q["part"] >= -1))
            n = np.where((q["buf"].part[y, x] >= 0)[:, None], q["buf"].normal()[y, x] @ q["cam"].R, proj.up)
            d = q["cam"].rays(np.stack([x, y], 1))
            z = q["buf"].z[y, x]
            o = q["cam"].pos
            t = (proj.table - o @ proj.up) / np.minimum(d @ proj.up, -1e-9) if proj.table is not None else np.zeros(len(x))
            X = o + d * np.where(np.isfinite(z), z, t)[:, None]
            L = np.log(luma(q["T"][y, x]) + 0.004)
            code = (np.round(n * 6) @ [1, 17, 289] + 4913 * q["part"][y, x]).astype(int)        # same part, same way up
            for c in np.unique(code):
                i = np.nonzero(code == c)[0]
                if len(i) < 80:
                    continue
                i = i[np.random.default_rng(1).permutation(len(i))[:2500]]
                v = np.clip(L[i], *np.percentile(L[i], [2, 98]))
                Q, _ = np.linalg.qr(np.stack([np.ones(len(i)), x[i], y[i]], 1).astype(float))    # slow changes are not shadows
                v = v - Q @ (Q.T @ v)
                self.groups.append((k, X[i], n[i], Q, v, float(v @ v) + 1e-4 * len(i)))
                self.where.append((k, int(q["part"][y[i[0]], x[i[0]]]), y[i], x[i]))
        full = [[(p.shape(q["values"]) @ q["M"][i, :3, :3].T + q["M"][i, :3, 3], p.F, i) for i, p in enumerate(proj.parts)] for q in V]
        self.meshes = {r: [_coarse(m, 1.04 * proj.size / r) for m in full] for r in (150, 300, 480)}

    def lit(self, d, width=0.0, res=300):
        """Share of a lamp (direction, half width in degrees) that reaches the points of every group."""
        ds = [d]
        if width:
            a = np.cross(d, [0, 0, 1.0]) if abs(d[2]) < 0.95 else np.cross(d, [1.0, 0, 0])
            a /= np.linalg.norm(a)
            c = np.cross(d, a)
            ds = [d + np.tan(np.radians(width)) * r * (np.cos(t) * a + np.sin(t) * c) for r, m in ((0.0, 1), (0.8, 6), (1.5, 6)) for t in np.arange(m) * 2 * np.pi / m + r]
            ds = [x / np.linalg.norm(x) for x in ds]
        maps = [[shade.ShadowMap(m, x, self.p.center, self.p.size, res, self.p.cull()) for x in ds] for m in self.meshes[res]]
        return [np.mean([m.lit(g[1], g[2]) for m in maps[g[0]]], 0) for g in self.groups]

    def score(self, d, res=300, width=0.0):
        total = 0.0
        for (k, X, n, Q, v, ss), s in zip(self.groups, self.lit(d, width, res)):
            s = s - Q @ (Q.T @ s)
            q = float(s @ s)
            if q < 0.01 * len(v):                                       # all lit or all dark: says nothing
                continue
            a = float(s @ v)
            gain = -0.5 * len(v) * np.log(max(1e-3, 1 - min(a * a / q / ss, 0.999)))
            total += gain if a > 0 else -gain
        return total

    def search(self):
        """(direction, width in degrees, strength of the evidence) of the lamp that explains most, or None."""
        if not self.groups:
            return None
        i = np.arange(170)
        z = 0.12 + 0.87 * (i + 0.5) / len(i)
        a = i * np.pi * (3 - np.sqrt(5))
        D = np.stack([np.sqrt(1 - z * z) * np.cos(a), np.sqrt(1 - z * z) * np.sin(a), z], 1) @ shade.to_scene(self.p.up)
        with ThreadPoolExecutor(min(8, os.cpu_count() or 2)) as ex:
            s = np.array(list(ex.map(lambda q: self.score(q, 150), D)))
            best = [(s[j], tuple(D[j])) for j in np.argsort(-s)[:5]]
            for res, steps in ((150, (6.0, 3.0)), (300, (1.5,))):
                best = sorted(best)[::-1][:5 if res == 150 else 2]
                best = [self._climb(ex, np.array(d), v if res == 150 else self.score(np.array(d), res), steps, res) for v, d in best]
            v, d = max(best)
            d = np.array(d)
            W = (1.0, 2.5, 5.0, 9.0)
            w = list(ex.map(lambda q: self.score(d, 480, q), W))
        pixels = sum(len(g[4]) for g in self.groups)
        return d, W[int(np.argmax(w))], max(w) / pixels, max(w)

    def _climb(self, ex, d, v, steps, res):
        """Walk from direction d to better ones, in smaller and smaller steps (degrees)."""
        for step in steps:
            for _ in range(3):
                a = np.cross(d, [0, 0, 1.0]) if abs(d[2]) < 0.95 else np.cross(d, [1.0, 0, 0])
                a /= np.linalg.norm(a)
                c = np.cross(d, a)
                N = [np.cos(np.radians(step)) * d + np.sin(np.radians(step)) * (np.cos(t) * a + np.sin(t) * c) for t in np.arange(6) * np.pi / 3]
                N = [x for x in N if x @ self.p.up > 0.05]
                w = list(ex.map(lambda q: self.score(q, res), N))
                if not w or max(w) <= v:
                    break
                v, d = max(w), N[int(np.argmax(w))]
        return v, tuple(d)

    def explain(self, d, width):
        """How dark is the shadow on every face? Then take it out of the data, so that a second lamp can be looked for."""
        out, dark = [], []
        for (k, X, n, Q, v, ss), (_, part, y, x), lit in zip(self.groups, self.where, self.lit(d, width, 480)):
            keep = (lit > 0.98) | (lit < 0.02)                          # the soft edge never fits perfectly
            s = lit - Q @ (Q.T @ lit)
            q = float(s @ s)
            if q > 0.01 * len(v):
                a = float(s @ v) / q                                    # log brightness, lit minus dark
                gain = -0.5 * len(v) * np.log(max(1e-3, 1 - min(a * a * q / ss, 0.999)))
                if a > 0 and gain > 20 and (lit > 0.95).sum() > 20:
                    i = lit > 0.95
                    dark.append(dict(view=k, part=part, y=y[i], x=x[i], rest=float(np.exp(-a)), n=len(v), weight=min(1.0, gain / len(v) / 0.05)))
                v = v - s * a
            v = np.where(keep, v, 0)
            v = v - Q @ (Q.T @ v)
            out.append((k, X, n, Q, v, float(v @ v) + 1e-4 * len(v)))
        self.groups = out
        return dark


def find_lamps(proj, V):
    """Up to two lamps that throw visible shadows: [(direction in stage axes, sigma in degrees, how dark their shadows are)]."""
    S, out, R = Shadows(proj, V), [], shade.to_scene(proj.up)
    for _ in range(2):
        r = S.search()
        if r is None or r[2] < (0.02 if not out else 0.06) or r[3] < (150 if not out else 400):
            break
        d = R @ r[0]
        if out and max(d @ o[0] for o in out) > np.cos(np.radians(25)):
            break
        dark = S.explain(r[0], r[1])
        if out and len({q["part"] for q in dark}) < 2:                  # a second lamp must show on more than one part
            break
        out.append((d, 0.82 * r[1], dark))
    return out


def _wmed(a):
    return float(np.median(a)) if len(a) else 1.0


def _ratio(T, P, full):
    """How much brighter the picture is than the drawing, per channel; burnt-out pixels only count where the drawing is darker."""
    f = np.full(3, np.nan)
    for c in range(3):
        m = ~full[:, c] | (P[:, c] < T[:, c])
        if m.sum() >= 30:
            f[c] = np.median(T[m, c] / np.maximum(P[m, c], 1e-5))
    return np.ones(3) if np.isnan(f).all() else np.where(np.isnan(f), np.nanmax(f), f)


def solve(B, T, p, v, full, K, dark=(), rounds=12):
    """Lamp strengths g (≥ 0), colour factors of the K parts + table (last row), brightness of the second view.

    dark: what the shadows say, [(lamp, part, view, brightness of the face under every lamp, what is left in the shadow, brightness, pixels)].
    """
    G, E = np.ones((K + 1, 3)), np.ones(2)
    L, hub = len(B), (~full).astype(float)
    ref = 0.04 * np.percentile(luma(T), 90) + 1e-6
    count = np.array([(p == i).sum() for i in range(K)] + [(p == -1).sum()])
    g = None
    for it in range(rounds):
        s = G[p] * E[v][:, None]
        w = hub / (T + ref)
        A, b = (B * (s * w)).reshape(L, -1), (T * w).ravel()
        N = A @ A.T
        for a, i, k, face, rest, y, m in dark:                          # lamp : everything else = (1 - rest) : rest
            c = np.full(L, rest - 1.0)
            c[a] = rest
            c = c * face * (G[i] @ LUMA) * E[k] / y * np.sqrt(12.0 * m)
            N += np.outer(c, c)
        N[np.diag_indices(L)] = np.diag(N) * 1.002 + 1e-9 * np.trace(N)
        C = np.linalg.cholesky(N)
        g, _ = nnls(C.T, np.linalg.solve(C, A @ b))
        pred = np.tensordot(g, B, 1) * s
        r = np.abs(pred - T) / (T + ref)
        hub = np.where(full & (pred > T), 0, 1 / np.maximum(1, r / 0.5))
        for i in range(K + 1):
            m = p == (i if i < K else -1)
            if count[i] < 40:
                continue
            G[i] *= np.clip(_ratio(T[m], pred[m], full[m]), 0.4, 2.5) ** (0.8 if i == K else 0.6)
            if i < K:                                                   # the colours in project.json are roughly right
                l = np.log(np.clip(G[i], 1e-3, 1e3))
                G[i] = np.exp(np.clip(l, -0.9, 0.9) * 0.9)
        seen = [i for i in range(K) if count[i] >= 40]
        if seen:
            q = np.exp(np.average([np.log(G[i] @ LUMA) for i in seen], weights=[min(count[i], 3000) for i in seen]))
            G /= q
        ok = (p >= 0) & ~full.any(1)
        m0, m1 = ok & (v == 0), ok & (v == 1)
        if m0.sum() > 200 and m1.sum() > 200:
            e = _wmed(luma(T[m1]) / np.maximum(luma(pred[m1]), 1e-5)) / _wmed(luma(T[m0]) / np.maximum(luma(pred[m0]), 1e-5))
            E[1] = np.clip(E[1] * e ** 0.6, 0.6, 1.6)
    return g, G, E, count


def _basis(proj, V, dirs, sigma, folder, quick, device):
    """Pictures of the machine under each lamp alone (and under even light from everywhere)."""
    L = len(dirs) + 1
    if quick:
        out = []
        for q in V:
            b = q["buf"]
            col = np.array([np.maximum(p.color, 0.01) for p in proj.parts] + [[TABLE0] * 3])
            S = shade.to_scene(proj.up)
            nw = np.where((b.part >= 0)[..., None], b.normal() @ q["cam"].R, proj.up)
            n = nw @ S.T
            a = np.stack([np.maximum(n @ d, 0) * 2 * np.radians(s) ** 2 * (1 - np.exp(-2 / np.radians(s) ** 2)) for d, s in zip(dirs, sigma)]
                         + [0.75 + 0.25 * n[..., 2]])
            X = world_points(proj, q["cam"], b)[0]
            for l in np.nonzero(sigma < shade.SHARP)[0]:
                ms = [(p.shape(q["values"]) @ q["M"][i, :3, :3].T + q["M"][i, :3, 3], p.F, i) for i, p in enumerate(proj.parts)]
                sm = shade.ShadowMap(ms, dirs[l] @ S, proj.center, proj.size, 640, proj.cull())
                a[l] *= sm.lit(X.reshape(-1, 3), nw.reshape(-1, 3), 2).reshape(a[l].shape)
            out.append(a[..., None] * col[q["part"].clip(-1)][None])
        return out
    os.makedirs(folder, exist_ok=True)
    envs = []
    for l in range(L):
        e = os.path.join(folder, "lamp%02d.hdr" % l)
        img = shade.env_image(dirs[l:l + 1], [[1, 1, 1]], sigma[l:l + 1], 0, 512) if l < len(dirs) else shade.env_image([], [], [], 1.0, 16)
        shade.save_hdr(e, img)
        envs.append(e)
    N = len(V)
    idx = [(l, k) for l in range(L) for k in range(N)]
    shots = cg.Shots([V[k]["cam"] for _, k in idx], np.stack([V[k]["M"] for _, k in idx]), values=[V[k]["values"] for _, k in idx])
    outs = [os.path.join(folder, "b%02d_%d.exr" % (l, k)) for l, k in idx]
    cols = {p.name: np.maximum(p.color, 0.01) for p in proj.parts}
    cg.render(proj, shade.Light(proj, neutral=True), shots, outs, [envs[l] for l, _ in idx], folder, 48, device, True, cols, [TABLE0] * 3, [0, 0, 0],
              name="basis")
    return [np.stack([exr.read(os.path.join(folder, "b%02d_%d.exr" % (l, k))) for l in range(L)]) for k in range(N)]


def match(proj, clip, quick=False, device="auto", quiet=False):
    """Write work/light.json (or work/light_quick.json) and work/light.png."""
    path = os.path.join(proj.work, "align.json")
    if not os.path.isfile(path):
        raise R2CError("The camera has not been aligned yet.", "Run `r2c.py align`.")
    V, K = views(proj, clip, read_json(path)), len(proj.parts)
    folder = os.path.join(proj.work, "light")
    soft, lamps = shade.lamp_directions(), find_lamps(proj, V)
    dirs = np.array([q[0] for q in lamps] + list(soft))
    sigma = np.array([q[1] for q in lamps] + [18.0] * len(soft))
    B = _basis(proj, V, dirs, sigma, folder, quick, device)
    dark = [(a, s["part"], s["view"], luma(B[s["view"]][:, s["y"], s["x"]]).mean(1), s["rest"], float(luma(V[s["view"]]["T"][s["y"], s["x"]]).mean()), s["n"] * s["weight"])
            for a, q in enumerate(lamps) for s in q[2]]
    g, G, E, count = solve(*_stack(V, B), K, dark)
    look = proj.c["look"]
    wall = np.concatenate([q["T"][q["wall"]] for q in V])
    back = np.median(wall, 0) if len(wall) > 200 else np.array([0.4, 0.4, 0.4])
    y = float(luma(back))
    back = (back * 0.6 + y * 0.4) * np.clip(y, 0.10, 0.62) / max(y, 1e-4)
    if look["backdrop_color"] != "auto":
        back = hex_lin(look["backdrop_color"])

    def result():
        """Colours may not reflect more than 85 %: if one would have to, the light is brighter instead."""
        c = _colors(proj, G, count)
        f = max(1.0, max(float(x.max()) for x in c.values()) / 0.85)
        table = TABLE0 * G[K] / f if count[K] >= 40 else np.array([0.4, 0.4, 0.4])
        if look["table_color"] != "auto":
            table = hex_lin(look["table_color"])
        return dict(lamps=len(lamps), dirs=dirs, rgb=np.repeat(g[:-1, None], 3, 1) * f, sigma=sigma, ambient=np.full(3, g[-1] * f), exposure=E, quick=quick, mark=shade.mark(proj),
                    table=np.clip(table, 0.02, 0.9), colors={k: np.maximum(x / f, 0.002) for k, x in c.items()}, backdrop=back)

    d = result()
    out = os.path.join(proj.work, "light_quick.json" if quick else "light.json")
    write_json(out, d)
    if quick:
        return d
    # draw both frames with the result, compare, and correct what is left in the colours of the parts
    env = os.path.join(folder, "light.hdr")
    for it in range(3):
        L = shade.Light(proj, final=True)
        shade.save_hdr(env, L.env())
        outs = [os.path.join(folder, "check_%s.exr" % q["key"]) for q in V]
        cg.render(proj, L, cg.Shots([q["cam"] for q in V], np.stack([q["M"] for q in V]), values=[q["values"] for q in V]), outs, [env] * 2, folder, 96, device, name="check")
        C = [exr.read(o) * e for o, e in zip(outs, E)]
        if it < 2:
            _, T, p, v, full = _stack(V, [np.zeros((1,) + q["T"].shape) for q in V])
            P = _stack([dict(q, T=c) for q, c in zip(V, C)], [np.zeros((1,) + q["T"].shape) for q in V])[1]
            for i in range(K + 1):
                m = p == (i if i < K else -1)
                if count[i] < 40:
                    continue
                G[i] *= np.clip(_ratio(T[m], P[m], full[m]), 0.4, 2.5)
            d = result()
            write_json(out, d)
    report, tiles = {}, []
    for q, c in zip(V, C):
        e = delta_e(lab(np.where(q["full"], np.minimum(c, q["T"]), np.minimum(c, 1.5))), lab(np.minimum(q["T"], 1.5)))
        for i in range(-1, K):
            m = q["some"] & (q["part"] == i)
            if m.sum() >= 40:
                report.setdefault("table" if i < 0 else proj.names[i], []).append(round(float(np.median(e[m])), 1))
        tiles += [(clip.look.view(q["T"]), "real (%s)" % q["key"]), (clip.look.view(c), "CG without the photo"), (np.clip(e / 20, 0, 1)[..., None].repeat(3, 2), "colour difference (white = 20)")]
    save_png(os.path.join(proj.work, "light.png"), sheet(tiles, cols=3, width=1500))
    d["difference"] = report
    write_json(out, d)
    if not quiet:
        say("  light matched. Colour difference to the real picture (below 5 is good): " + ", ".join("%s %s" % (k, "/".join(map(str, x))) for k, x in report.items()))
        if abs(np.log(E[1])) > 0.05:
            say("  the second cut is %.0f %% %s than the first; the CG follows" % (100 * abs(E[1] - 1), "brighter" if E[1] > 1 else "darker"))
    return d


def _colors(proj, G, count):
    """Measured colours for the visible parts; parts that cannot be seen follow a visible part of the same colour, or the common tint."""
    seen = [i for i in range(len(proj.parts)) if count[i] >= 40]
    out = {}
    tint = np.ones(3)
    if seen:
        l = np.array([np.log(G[i]) - np.log(G[i] @ LUMA) for i in seen])
        tint = np.exp(0.5 * np.average(l, axis=0, weights=[min(count[i], 3000) for i in seen]))
    for i, p in enumerate(proj.parts):
        base = np.maximum(p.color, 0.01)
        if i in seen:
            f = G[i]
        else:
            twin = [j for j in seen if np.allclose(proj.parts[j].color, p.color) and proj.parts[j].finish == p.finish]
            f = np.exp(np.mean([np.log(G[j]) for j in twin], 0)) if twin else tint
        out[p.name] = base * f
    return out
