"""Turn the story in project.json into values for every CG frame.

CG frame n shows the same moment as source frame cut.in + n during the first fade, and source frame
cut.out + (n - (N - fade)) during the last one. In between the camera and the speed are ours, but everything
has to arrive exactly where the real machine is when the real footage comes back.
"""
import fnmatch
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import differ
from .align import resolve_point, seam_frames
from .color import hex_lin
from .project import EFFECTS, direction
from .raster import Camera, draw, quat, rot_vec
from .util import R2CError, check_font, key_curve, ramp, read_json, say, write_json


def _slerp(a, b, u):
    d = float(a @ b)
    if d < 0:
        b, d = -b, -d
    if d > 0.99995:
        q = a + u * (b - a)
        return q / np.linalg.norm(q)
    o = np.arccos(np.clip(d, -1, 1))
    return (np.sin((1 - u) * o) * a + np.sin(u * o) * b) / np.sin(o)


def _qmat(q):
    w, x, y, z = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                     [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                     [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


def blend(a, b, u):
    """Camera between a (u = 0) and b (u = 1)."""
    R = _qmat(_slerp(quat(a.R), quat(b.R), u))
    p = a.pos * (1 - u) + b.pos * u
    return Camera(a.f ** (1 - u) * b.f ** u, R, -R @ p, a.w, a.h, a.cx, a.cy)


def mean_camera(cams):
    q = np.array([quat(c.R) for c in cams])
    q *= np.sign(q @ q[0])[:, None]
    q = q.mean(0) / np.linalg.norm(q.mean(0))
    R, p = _qmat(q), np.mean([c.pos for c in cams], 0)
    c = cams[0]
    return Camera(np.exp(np.mean([np.log(x.f) for x in cams])), R, -R @ p, c.w, c.h, c.cx, c.cy)


def pick_parts(proj, spec):
    """"gear", ["a", "b"], "tooth*", ["*", "!gear"] -> part numbers."""
    spec = [spec] if isinstance(spec, str) else list(spec or [])
    if not spec:
        raise R2CError("project.json: an effect names no `part`.")
    out = []
    for s in spec:
        name = s.lstrip("!")
        hit = [i for i, n in enumerate(proj.names) if fnmatch.fnmatchcase(n, name)] or [proj.part_index(name)]
        out = [k for k in out if k not in hit] if s.startswith("!") else out + hit
    if not out:
        raise R2CError("No part is left of %s." % " ".join(spec))
    return sorted(set(out))


class Plan:
    """All per-frame values. Arrays are indexed by CG frame number n = 0 … N-1."""

    def __init__(self, proj, clip, quiet=False):
        self.p, self.clip = proj, clip
        c = proj.c
        path = os.path.join(proj.work, "align.json")
        if not os.path.isfile(path):
            raise R2CError("The camera has not been aligned yet.", "Run `r2c.py align`.")
        A = self.A = read_json(path)
        self.a, self.b, self.F = seam_frames(proj, clip)
        if (A.get("frame_in"), A.get("frame_out"), A.get("fade")) != (self.a, self.b, self.F):
            raise R2CError("The cuts changed after the alignment.", "Run `r2c.py align` again.")
        if A.get("stamp") != proj.stamp():
            raise R2CError("The 3D model or its joints changed after the alignment.", "Run `r2c.py align` again.")
        if A.get("clip") != clip.info.get("revision"):
            raise R2CError("The video was read again after the alignment, from another file or in another way.", "Run `r2c.py align` again.")
        seams, parts = differ.unsettled(proj, A)
        if seams or parts:
            raise R2CError("The 3D model does not match what was filmed, so the cuts would show. %s." % (" and ".join("Nothing fits at cut.%s" % k for k in seams) or ". ".join(
                differ.why(proj, k, q) for k, q in parts.items())), differ.advice(seams, parts, proj))
        if "track_in" not in A or "track_out" not in A:
            raise R2CError("The alignment is not complete.", "Run `r2c.py align`.")
        self.fps = float(clip.fps)
        self.N = N = int(round(float(c["cg"]["seconds"]) * self.fps))
        F = self.F
        self.settle = int(round(c["cut"]["settle"] * self.fps))
        if N < 2 * (F + self.settle) + 4:
            raise R2CError("cg.seconds is too short.", "It must be longer than 2 x (cut.fade + cut.settle) = %.1f s." % (2 * (F + self.settle) / self.fps))
        self.n = n = np.arange(N)
        self.t = n / self.fps
        self.real = np.maximum(1 - ramp(n + 0.5, 0, F), ramp(n + 0.5, N - F, N))          # how much of the real frame is mixed in
        self.photo = np.maximum(1 - ramp(n, F, F + self.settle), ramp(n, N - 1 - F - self.settle, N - 1 - F)) * (1.0 if c["look"]["photo"] else 0.0)
        self.from_in = n < N / 2
        self.notes = ["align.%s or `loose` was changed after the last `align`; run it again so that the change counts" % k for k in ("in", "out") if A[k].get("asked") != proj.asked(k)]
        self._cameras()
        self._angles()
        self._effects()
        self._text()
        if not quiet:
            for s in self.notes:
                say("  note: " + s)

    def source(self, n):
        """Source frame that shows the same moment as CG frame n (only near the seams)."""
        return self.a + n if self.from_in[n] else self.b + n - (self.N - self.F)

    # ------------------------------------------------------------ camera

    def _cameras(self):
        A, N, F = self.A, self.N, self.F
        T = {k: {q: Camera.from_json(x) for q, x in zip(A["track_" + k]["frames"], A["track_" + k]["cameras"])} for k in ("in", "out")}
        ins = sorted(q for q in T["in"] if q >= self.a + F)
        outs = sorted(q for q in T["out"] if q < self.b)
        rest_in, rest_out = mean_camera([T["in"][q] for q in ins]), mean_camera([T["out"][q] for q in outs])
        L = min(len(ins), len(outs), (N - 2 * F) // 2)                   # a short CG part has no room for both
        self.base = []
        for n in range(N):                                              # the real camera at the seams, calming down to a still one
            m = blend(rest_in, rest_out, float(ramp(n, F, N - F)))
            if n < F + L:
                m = blend(T["in"][self.a + n], m, float(ramp(n, F, F + L)))
            elif n >= N - F - L:
                m = blend(m, T["out"][self.b + n - (N - F)], float(ramp(n, N - F - L, N - F)))
            self.base.append(m)
        keys = self.p.c["cg"]["camera"]
        t0, t1 = F / self.fps, (N - F) / self.fps
        for k in keys:
            if k["t"] is None or not (t0 <= k["t"] <= t1):
                raise R2CError("project.json: every cg.camera key needs a time between %.2f and %.2f s (the real camera rules outside)." % (t0, t1))
        zero = {"orbit": 0.0, "lift": 0.0, "zoom": 1.0, "look": None, "shift": [0, 0]}
        keys = [dict(zero, t=t0)] + sorted(keys, key=lambda k: k["t"]) + [dict(zero, t=t1)]
        cur = lambda f: key_curve([[k["t"], f(k)] for k in keys], self.t)
        orbit, lift, zoom = cur(lambda k: k["orbit"]), cur(lambda k: k["lift"]), np.exp(cur(lambda k: np.log(k["zoom"])))
        sx, sy = cur(lambda k: k["shift"][0]), cur(lambda k: k["shift"][1])
        own = cur(lambda k: 1.0 if k["look"] is None else 0.0)           # 1 = keep looking where the real camera looks
        wsum = np.maximum(1 - own, 1e-9)
        L = np.stack([cur(lambda k, i=i: 0.0 if k["look"] is None else self._point(k["look"])[i]) for i in range(3)], 1) / wsum[:, None]
        self.cams = []
        up = self.p.up
        for n in range(N):
            b = self.base[n]
            fwd = b.R[2]
            T0 = b.pos + fwd * max(0.2 * self.p.size, (self.p.center - b.pos) @ fwd)      # the point the real camera turns around
            tgt = T0 * own[n] + (L[n] if own[n] < 1 - 1e-9 else T0) * (1 - own[n])
            R1 = rot_vec(up * np.radians(orbit[n]))
            right = R1 @ b.R[0]
            R1 = rot_vec(-right * np.radians(lift[n])) @ R1
            R = b.R @ R1.T
            dist = np.linalg.norm(T0 - b.pos) / zoom[n]
            pos = tgt - R[2] * dist
            s = b.w / 1920.0
            pos = pos - R[0] * sx[n] * s * dist / b.f - R[1] * sy[n] * s * dist / b.f
            self.cams.append(Camera(b.f, R, -R @ pos, b.w, b.h, b.cx, b.cy))
        self.orbit = orbit
        below = [n for n in range(N) if self.p.table is not None and self.cams[n].pos @ up < self.p.table + 0.02 * self.p.size]
        if below:
            self.notes.append("the camera goes below the table around %.1f s" % self.t[below[0]])
        big = np.abs(orbit) + np.abs(lift) + 30 * np.abs(np.log(zoom))
        if (big * self.photo).max() > 6:
            self.notes.append("the camera moves while the photo is still on the parts; start the first move a little later (after %.1f s)" % ((F + self.settle) / self.fps))

    def _point(self, s):
        if isinstance(s, str):
            p = self.p.parts[self.p.part_index(s)]
            return (p.V.min(0) + p.V.max(0)) / 2
        return np.asarray(s, float).reshape(3)

    # ------------------------------------------------------------ joints

    def _angles(self):
        A, N, F, fps = self.A, self.N, self.F, self.fps
        cg, self.free, self.skip = self.p.c["cg"], {k: np.zeros(N) for k in self.p.axes.free}, {}
        used = A["track_in"]["angles"]
        self.motion = {}
        for i, x in enumerate(used):
            ti = dict(zip(A["track_in"]["frames"], A["track_in"]["angles"][x]))
            to = dict(zip(A["track_out"]["frames"], A["track_out"]["angles"][x]))
            head = np.array([ti[self.a + k] for k in range(F + 1)])
            tail = np.array([to[self.b + k] for k in range(F)])
            lead = [q for q in sorted(ti) if q >= self.a + F - 2]
            vi = np.polyfit(lead, [ti[q] for q in lead], 1)[0] if len(lead) > 2 else head[-1] - head[-2]
            lead = [q for q in sorted(to) if q <= self.b + 2]
            vo = np.polyfit(lead, [to[q] for q in lead], 1)[0] if len(lead) > 2 else tail[1] - tail[0]
            sp = cg["speed"].get(x, "auto") if isinstance(cg["speed"], dict) else cg["speed"]
            m = np.arange(F, N - F + 1)                                  # from the last frame of the first fade to the first of the last
            if sp == "auto":
                w = vi + (vo - vi) * ramp(m, F, N - F)
                if max(abs(vi), abs(vo)) * fps < 3 * self.p.unit(x):
                    self.notes.append("%s stands still at the cuts; set cg.speed (per second) if it should move in the CG part" % x)
            else:
                w = (key_curve(sp, m / fps) if isinstance(sp, (list, tuple)) else np.full(len(m), float(sp))) / fps
                e = max(2, int(0.5 * fps))
                w = vi + (w - vi) * ramp(m, F, F + e)
                w = w + (vo - w) * ramp(m, N - F - e, N - F)
            turn = self.p.axes.spec[x]["kind"] == "turn"
            per = cg["period"].get(x, "auto") if isinstance(cg["period"], dict) else cg["period"]
            full, same = self.p.axes.period(x) if turn else 0, None      # 0: nothing ever comes round again, it has to go back
            if not turn:
                P = 0
            elif per != "auto":
                P = float(per)
            elif full:
                P, same = self._look_alike(x, full)
            else:
                P = full = 0
                self.notes.append("turning on never brings %s back to the same position (a rack, a screw, an odd ratio), so the CG part ends exactly where the footage goes on, %.0f deg from where it begins. "
                                  "Plan the way there and back with cg.speed; negative numbers turn back" % (x, tail[0] - head[-1]))
            ws = (w[1:] + w[:-1]) / 2
            total, want = float(ws.sum()), float(tail[0] - head[-1])
            way = np.sign(total) or 1.0
            one_way = bool((ws * way >= 0).all() and np.abs(ws).max() * fps > self.p.unit(x))      # slower than that, it stands still
            m = np.arange(len(ws)) + 0.5
            bumps = [ramp(m, 0, q * len(ws)) * (1 - ramp(m, (1 - q) * len(ws), len(ws))) for q in (0.3, 0.15, 0.05)]      # the speed at both ends is the real one
            bump, tiny = bumps[0], 1e-6 * self.p.unit(x)

            def steps(miss):
                """The planned steps, changed so that they end at the right place; and how much faster that is at most (0.5 = 50 %), or None if little is left of the plan."""
                for b in bumps:                                          # in proportion: slow stays slow, a stop stays one, and nothing turns back that was not meant to
                    most = float((np.abs(ws) * b).sum())
                    if abs(miss) <= most * (1.0 if b is bump else 0.7):
                        return ws + np.abs(ws) * b * (miss / max(most, tiny)), float(way * miss / max(most, tiny))
                if min((np.maximum(q, 0) * bump).sum() for q in (ws, -ws)) > 0.02 * (np.abs(ws) * bump).sum():      # there and back: less of the one way, more of the other
                    f = lambda s: ws * np.exp(np.sign(ws) * bump * s)
                    lo, hi, goal = -3.0, 3.0, total + miss
                    if f(lo).sum() <= goal <= f(hi).sum():
                        for _ in range(60):
                            s = (lo + hi) / 2
                            lo, hi = (s, hi) if f(s).sum() < goal else (lo, s)
                        return f(hi), float(np.expm1(abs(hi)))
                return ws + miss * bump / bump.sum(), None               # the plan does not lead there at all: spread it out

            def meet(P):
                """Cycles to add so that the shaft arrives at the right place, and the steps that do it: as little change of speed as possible, no turning back."""
                best, k0 = None, int(np.round((total - want) / P)) if P else 0
                for k in (k0, k0 + 1, k0 - 1, k0 + 2, k0 - 2) if P else (0,):
                    miss = want + k * P - total
                    new, change = steps(miss)
                    back = one_way and bool((new * way < -1e-9).any())
                    if best is None or (back, abs(miss)) < best[0]:
                        best = (back, abs(miss)), k, miss, new, change
                return best[1:]
            k, miss, new, change = meet(P)
            if same and k and not same(k * P):                           # the same after one step, but not after this many
                P = full
                k, miss, new, change = meet(P)
            top = float(np.abs(new).max()) * fps
            th = np.concatenate([head[:F], head[-1] + np.r_[0, np.cumsum(new)][:-1], tail + k * P])
            self.free[x], self.skip[x] = th[:N], k * P
            self.motion[x] = dict(first=float(th[0]), last=float(th[-1]), change=change, top=top, period=P, speed_in=float(vi * fps), speed_out=float(vo * fps))
            value, v, far = (lambda q: self.p.value(x, q)), abs(total) / len(ws) * fps, abs(miss) > 5 * self.p.unit(x)
            if far and (change is None or abs(change) > 0.25 and not one_way):      # another length would not help
                self.notes.append("%s moves by %s between the cuts as planned (cg.speed), but it has to move by %s to meet the real machine again. So it is moved at up to %s per second. "
                                  "Change cg.speed so that it adds up to %s" % (x, value(total), value(total + miss), value(top), value(total + miss)))
            elif far and abs(change) > 0.25:
                good = sorted({round(N / fps + (want + j * P - total) * way / v, 1) for j in range(k - 4, k + 5)}) if v > 0.5 * self.p.unit(x) else []
                good = [g for g in good if g * fps > 2 * (F + self.settle) + 4]
                good = sorted(sorted(good, key=lambda g: abs(g - N / fps))[:3])
                self.notes.append("%s has to move up to %.0f %% %s than planned to meet the real machine again. Set cg.seconds to %s, or change cg.speed" % (
                    x, 100 * abs(change), "faster" if change > 0 else "slower", " or ".join("%.1f" % g for g in good) or "another length"))
        self.shift = np.zeros((N, len(self.p.parts), 3))                 # extra movement: `move` effects
        self.off, S = {}, int(1.6 * self.settle)                          # loose parts: as in the real picture at both seams, as in the model in between
        for s, src, u in ((A["track_in"], self.a + self.n, 1 - ramp(self.n, F, F + S)), (A["track_out"], self.b + self.n - (N - F), ramp(self.n, N - F - S, N - F))):
            for k, d in s["offsets"].items():
                if k in self.p.groups:
                    d = np.stack([np.interp(src, s["frames"], y) for y in np.array(d).T], 1)
                    self.off[k] = self.off.get(k, 0) + u[:, None] * d

    def _look_alike(self, x, full):
        """Smallest angle of a free axis (20 degrees or more) after which the real camera sees the same picture again, and a test for other angles.

        Equal teeth, spokes or rollers may trade places: a gear with 36 equal teeth looks the same every 10 degrees, long before
        all axes are back where they were. What counts is the picture at the cut, so that is what is compared.
        """
        if full < 40:
            return full, None
        T, moving = self.A["track_out"], [i for i, m in enumerate(self.p.moving) if m]
        still = [i for i in range(len(self.p.parts)) if i not in moving]
        tone = np.array([p.color for p in self.p.parts] + [np.full(3, -1.0)], np.float32)
        K = [(Camera.from_json(T["cameras"][j]), {a: v[j] for a, v in T["angles"].items()}) for j in (T["frames"].index(self.b + q) for q in sorted({0, self.F // 2, self.F - 1}))]
        f = os.path.join(self.p.work, "period.json")
        mark = hashlib.sha1(repr([self.A["stamp"], tone.tolist(), [(c.to_json(), a) for c, a in K]]).encode()).hexdigest()[:12]
        ref = {}

        def remember(what, work):
            """Every process that helps with the pictures asks the same questions; the first one writes the answers down."""
            known = read_json(f) if os.path.isfile(f) else {}
            key = "%s %s %s" % (mark, x, what)
            if key not in known:
                known = dict({q: v for q, v in known.items() if q.startswith(mark)}, **{key: work()})
                write_json(f, known)
            return known[key]

        def picture(cam, free):
            b = draw(cam, self.p.meshes(free), cull=self.p.cull())
            return tone[b.part], b.normal(), np.where(np.isfinite(b.z), b.z, 0), ~np.isin(b.part, still + [-1])

        def same(P, size):
            for (cam, free), a in zip(K, ref[size]):
                b = picture(cam.scaled(size / cam.w), dict(free, **{x: free[x] + P}))
                d = (np.abs(a[0] - b[0]).max(2) > 0.02) | ((a[1] * b[1]).sum(2) < 0.94) & (a[3] | b[3]) | (np.abs(a[2] - b[2]) > 0.006 * self.p.size)
                d = d[1:, 1:] & d[:-1, 1:] & d[1:, :-1] & d[:-1, :-1]      # single rows of pixels differ along every edge
                if d.sum() > 4:
                    return False
            return True

        def see():
            if not ref:
                ref.update({s: [picture(cam.scaled(s / cam.w), free) for cam, free in K] for s in (400, 960)})

        def smallest():
            see()
            turns = [full / n for n in range(int(full // 20), 1, -1)]
            with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as ex:
                rough = list(ex.map(lambda P: same(P, 400), turns))
            return next((P for P, ok in zip(turns, rough) if ok and same(P, 960)), full)

        def test(P):
            if abs((P + full / 2) % full - full / 2) < 1e-6:
                return True
            return remember("%.4f" % (P % full), lambda: see() or same(P, 960))
        return remember("smallest", smallest), test

    def at(self, n, real=False):
        """Free axis values at frame n (may lie between two frames).

        real: near the second seam, the values the real machine has. The CG may be some steps further on that look just the same.
        """
        off = self.skip if real and n >= self.N / 2 else {}
        return {k: float(np.interp(n, self.n, v)) - off.get(k, 0.0) for k, v in self.free.items()}

    def pose(self, n, real=False):
        """Position of every part at frame n (may lie between two frames): K × 4 × 4."""
        a = min(int(n), self.N - 2)
        M = self.p.matrices(self.at(n, real), {k: d[a] + (d[a + 1] - d[a]) * (n - a) for k, d in self.off.items()})
        M[:, :3, 3] += self.shift[a] + (self.shift[a + 1] - self.shift[a]) * (n - a)
        return M

    def camera(self, n):
        a = min(int(n), self.N - 2)
        return self.cams[int(n)] if n == int(n) else blend(self.cams[a], self.cams[a + 1], n - a)

    # ------------------------------------------------------------ effects

    def _effects(self):
        N, K = self.N, len(self.p.parts)
        self.ghost, self.tint, self.cut = np.zeros((N, K)), np.zeros((N, K, 4)), np.full((N, K), -1e9)
        self.cut_dir, self.hide = np.zeros((K, 3)), np.zeros((N, K), bool)
        end = (N - self.F) / self.fps
        M = np.stack([self.p.matrices(self.at(n)) for n in range(N)])
        for e in self.p.c["cg"]["effects"]:
            if e["do"] not in EFFECTS:
                raise R2CError("project.json: effect %r is not known." % e["do"], "Use one of: " + ", ".join(EFFECTS))
            if e["from"] is None or e["to"] is None or e["to"] <= e["from"]:
                raise R2CError("project.json: every effect needs `from` and `to` (seconds, to > from).")
            if e["from"] < self.F / self.fps - 1e-6 or e["to"] > end + 1e-6:
                raise R2CError("project.json: effect %s on %s must stay between %.2f and %.2f s, where the picture is pure CG." % (e["do"], e["part"], self.F / self.fps, end))
            t0, t1 = (self.F + self.settle) / self.fps, end - self.settle / self.fps
            if self.p.c["look"]["photo"] and (e["from"] < t0 - 0.05 or e["to"] > t1 + 0.05):
                self.notes.append("effect %s on %s: the photo is still (or already) on the parts before %.1f s and after %.1f s; keep the effect between them" % (e["do"], e["part"], t0, t1))
            q = min(float(e["ease"]), (e["to"] - e["from"]) / 2)
            u = np.minimum(ramp(self.t, e["from"], e["from"] + q), 1 - ramp(self.t, e["to"] - q, e["to"])) if q > 0 else ((self.t >= e["from"]) & (self.t < e["to"])).astype(float)
            for i in pick_parts(self.p, e["part"]):
                if e["do"] == "ghost":
                    self.ghost[:, i] = np.maximum(self.ghost[:, i], u * (0.92 if e["amount"] is None else float(e["amount"])))
                elif e["do"] == "hide":
                    self.ghost[:, i] = np.maximum(self.ghost[:, i], u)
                    self.hide[:, i] |= u > 0.999
                elif e["do"] == "tint":
                    a = u * (0.85 if e["amount"] is None else float(e["amount"]))
                    col = hex_lin(e["color"])
                    m = a > self.tint[:, i, 3]
                    self.tint[m, i, :3], self.tint[m, i, 3] = col, a[m]
                elif e["do"] == "move":
                    if e["by"] is None:
                        raise R2CError("project.json: a move effect needs `by`: [x, y, z].")
                    self.shift[:, i] += u[:, None] * np.asarray(e["by"], float)
                elif e["do"] == "cut":
                    if e["at"] is None or e["dir"] is None:
                        raise R2CError("project.json: a cut effect needs `at` (a point on the plane) and `dir` (towards the side that is taken away).")
                    d = -direction(e["dir"])                             # the plane stands still in space; keep the side where d·x > c
                    V = self.p.parts[i].V
                    mid = (V.min(0) + V.max(0)) / 2
                    far = np.linalg.norm(V - mid, axis=1).max() + 0.02 * self.p.size
                    lo = float(((M[:, i, :3, :3] @ mid + M[:, i, :3, 3]) @ d).min() - far)
                    c = float(np.asarray(e["at"], float) @ d)
                    if np.any(self.cut_dir[i]) and not np.allclose(self.cut_dir[i], d):
                        raise R2CError("project.json: %s is cut in two different directions; only one is possible." % self.p.parts[i].name)
                    self.cut_dir[i] = d
                    self.cut[:, i] = np.maximum(self.cut[:, i], np.where(u > 0, lo + (c - lo) * u, -1e9))
                    if not self.p.parts[i].closed:
                        self.notes.append("%s is not a closed solid, so its cut face cannot be filled" % self.p.parts[i].name)
        for s in self.notes[:]:
            if self.notes.count(s) > 1:
                self.notes.remove(s)
        self.M = np.stack([self.pose(n) for n in range(N)])

    def _text(self):
        self.labels, self.captions = [], []
        for kind, out in (("labels", self.labels), ("captions", self.captions)):
            for e in self.p.c["cg"][kind]:
                if e["from"] is None or e["to"] is None:
                    raise R2CError("project.json: every entry of cg.%s needs `from` and `to`." % kind)
                u = np.minimum(ramp(self.t, e["from"], e["from"] + 0.3), 1 - ramp(self.t, e["to"] - 0.3, e["to"]))
                out.append(dict(e, u=u))
        if any(np.any(e["u"] > 0.003) for e in self.labels + self.captions):
            check_font(self.p.c["text"]["font"])
        for e in self.labels:
            if isinstance(e["at"], str) and "#" in e["at"]:
                e["i"], e["X"] = self.p.part_index(e["at"].rsplit("#", 1)[0]), resolve_point(self.p, e["at"])
            elif isinstance(e["at"], str):
                e["i"], e["X"] = self.p.part_index(e["at"]), self._point(e["at"])
            else:
                e["i"], at = None, e["at"]
                if isinstance(at, (list, tuple)) and len(at) == 2 and isinstance(at[0], str):
                    e["i"], at = self.p.part_index(at[0]), at[1]
                try:
                    e["X"] = np.array([float(v) for v in at]).reshape(3)
                except (TypeError, ValueError):
                    raise R2CError("project.json: label %r needs `at`: a part name, [\"part\", [x, y, z]] or [x, y, z]." % e["text"])

    def motion_px(self, n):
        """Largest speed of a visible moving point on the screen, in pixels per frame."""
        near, out = [k for k in (n - 1, n + 1) if 0 <= k < self.N], 0.0
        for i, p in enumerate(self.p.parts):
            V = p.V[:: max(1, len(p.V) // 60)]
            q = {k: self.cams[k].project(V @ self.M[k, i, :3, :3].T + self.M[k, i, :3, 3])[0] for k in near + [n]}
            out = max([out] + [float(np.percentile(np.linalg.norm(q[k] - q[n], axis=1), 95)) for k in near])
        return out

    def report(self):
        say("  CG part: %d frames (%.2f s), fades %.2f s, photo on the parts until %.2f s" % (self.N, self.N / self.fps, self.F / self.fps, (self.F + self.settle) / self.fps))
        for x, m in self.motion.items():
            if self.p.axes.spec[x]["kind"] == "turn" and not m["period"]:
                say("  %s: turns from %.0f to %.0f deg" % (x, m["first"], m["last"]))
            elif m["period"]:
                say("  %s: %.2f turns, %.0f -> %.0f deg/s, %s to end at the right angle (looks the same every %g deg)" % (
                    x, (m["last"] - m["first"]) / 360, m["speed_in"], m["speed_out"],
                    "up to %.1f deg/s" % m["top"] if m["change"] is None else "speed changed by %+.1f %%" % (100 * m["change"]), round(m["period"], 2)))
            else:
                say("  %s: slides from %.4g to %.4g" % (x, m["first"], m["last"]))
        say("  whole video: %.2f s" % ((self.a + self.N + self.clip.n - self.b - self.F) / self.fps))
