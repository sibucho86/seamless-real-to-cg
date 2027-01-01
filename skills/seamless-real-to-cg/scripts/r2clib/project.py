"""project.json: reading, checking, defaults; and how the parts move.

Angles are degrees everywhere, lengths are the units of the 3D files, times are seconds.
"""
import ast
import copy
import difflib
import glob
import hashlib
import math
import os
from fractions import Fraction

import numpy as np

from . import meshio
from .color import hex_lin
from .raster import rot_vec
from .util import R2CError, read_json

ANY = object()                                     # "any keys are fine here"
DEFAULTS = {
    "schema": 1,
    "title": "",
    "video": {"file": None, "fps": None, "short_side": 1080, "trim": None},
    "up": "z",
    "table": "auto",
    "parts": ANY,
    "axes": ANY,
    "cut": {"in": None, "out": None, "fade": 0.5, "settle": 0.8},
    "align": {"focal_35mm": None, "focal_lock": False, "exclude": [], "accept": [],
              "in": {"points": [], "angles": {}, "camera": None}, "out": {"points": [], "angles": {}, "camera": None}},
    "cg": {"seconds": 12.0, "speed": "auto", "period": "auto", "camera": [], "effects": [], "labels": [], "captions": []},
    "look": {"table_color": "auto", "backdrop_color": "auto", "light": "auto", "photo": True, "samples": 128, "shutter": 0.3,
             "size": 1.0, "denoise": True},
    "text": {"font": None, "size": 1.0, "color": "#ffffff", "accent": "#ffb000"},
    "audio": {"cg": "loop", "loop": None, "file": None, "gain_db": -4.0},
    "output": {"name": "movie", "crf": 17, "light": True, "no_text_version": False},
}
PART = {"file": None, "color": "#b9bcc0", "finish": "plastic", "axis": None, "place": None, "loose": False, "morph": None}
AXIS = {"at": [0, 0, 0], "dir": "z", "kind": "turn", "follows": None, "ratio": None, "expr": None, "curve": None, "on": None, "offset": 0.0}
KEYS = {
    "camera": {"t": None, "orbit": 0.0, "lift": 0.0, "zoom": 1.0, "look": None, "shift": [0, 0]},
    "effects": {"do": None, "part": None, "from": None, "to": None, "ease": 0.8, "amount": None, "color": "#ff8a00",
                "by": None, "at": None, "dir": None},
    "labels": {"text": "", "at": None, "from": None, "to": None, "offset": [90, -70], "color": None},
    "captions": {"text": "", "from": None, "to": None},
}
EFFECTS = ("ghost", "hide", "tint", "move", "cut")
FINISH = {"plastic": (0.45, 0.0), "matte": (0.85, 0.0), "glossy": (0.18, 0.0), "metal": (0.30, 1.0), "rubber": (0.95, 0.0)}
DIRS = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1), "-x": (-1, 0, 0), "-y": (0, -1, 0), "-z": (0, 0, -1)}


def _bad_key(where, k, known):
    near = difflib.get_close_matches(k, [x for x in known], 1)
    return R2CError("project.json: unknown key %s%s" % (where + "." + k if where else k, " (did you mean %s?)" % near[0] if near else ""),
                    "Known keys here: " + ", ".join(sorted(known)))


def _merge(base, user, where=""):
    out = copy.deepcopy({k: ({} if v is ANY else v) for k, v in base.items()})
    for k, v in user.items():
        if k.startswith("_") or k == "$schema":    # keys with a leading underscore are notes for people
            continue
        if k not in base:
            raise _bad_key(where, k, base)
        if base[k] is ANY:
            out[k] = v
        elif isinstance(base[k], dict) and isinstance(v, dict):
            out[k] = _merge(base[k], v, where + "." + k if where else k)
        elif isinstance(base[k], dict):
            raise R2CError("project.json: %s must be an object { … }" % k)
        else:
            out[k] = v
    return out


def direction(d, what="dir"):
    v = np.array(DIRS[d.lower()], float) if isinstance(d, str) and d.lower() in DIRS else None
    if v is None:
        try:
            v = np.asarray(d, float).reshape(3)
        except (TypeError, ValueError):
            raise R2CError("project.json: %s must be x, y, z, -x, -y, -z or three numbers, not %r" % (what, d))
    n = np.linalg.norm(v)
    if n == 0:
        raise R2CError("project.json: %s has length 0" % what)
    return v / n


# ---------------------------------------------------------------- motion

_FN = {"sin": lambda a: math.sin(math.radians(a)), "cos": lambda a: math.cos(math.radians(a)), "tan": lambda a: math.tan(math.radians(a)),
       "asin": lambda a: math.degrees(math.asin(max(-1, min(1, a)))), "acos": lambda a: math.degrees(math.acos(max(-1, min(1, a)))),
       "atan": lambda a: math.degrees(math.atan(a)), "atan2": lambda a, b: math.degrees(math.atan2(a, b)),
       "sqrt": lambda a: math.sqrt(max(a, 0)), "abs": abs, "min": min, "max": max, "floor": math.floor, "mod": lambda a, b: a % b,
       "ramp": lambda a, b, c: max(0.0, min(1.0, (a - b) / (c - b)))}


def compile_expr(text):
    """A small formula language for joint motion: numbers, + - * / **, comparisons, `a if c else b`, and the functions above.

    Only these parts of the Python grammar are walked, so a project file cannot run code. Angles are degrees.
    """
    if len(str(text)) > 600:
        raise R2CError("project.json: this formula is too long (%d characters): %s ..." % (len(str(text)), str(text)[:60]), "Use a `curve` for a complicated movement.")
    try:
        tree = ast.parse(str(text), mode="eval").body
    except (SyntaxError, ValueError, MemoryError, RecursionError) as e:
        raise R2CError("project.json: cannot read the formula %r: %s" % (text, getattr(e, "msg", "too deeply nested")))
    ops = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
           ast.Pow: math.pow, ast.Mod: lambda a, b: a % b}
    cmp_ = {ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b}
    names = set()

    def walk(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            c = float(n.value)                                          # never whole numbers: those can grow without end
            return lambda e: c
        if isinstance(n, ast.Name):
            if n.id == "pi":
                return lambda e: math.pi
            names.add(n.id)
            return lambda e: e[n.id]
        if isinstance(n, ast.BinOp) and type(n.op) in ops:
            a, b, f = walk(n.left), walk(n.right), ops[type(n.op)]
            return lambda e: f(a(e), b(e))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            a, s = walk(n.operand), -1 if isinstance(n.op, ast.USub) else 1
            return lambda e: s * a(e)
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in cmp_:
            a, b, f = walk(n.left), walk(n.comparators[0]), cmp_[type(n.ops[0])]
            return lambda e: f(a(e), b(e))
        if isinstance(n, ast.IfExp):
            c, a, b = walk(n.test), walk(n.body), walk(n.orelse)
            return lambda e: a(e) if c(e) else b(e)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FN and not n.keywords:
            a, f = [walk(x) for x in n.args], _FN[n.func.id]
            return lambda e: f(*[x(e) for x in a])
        raise R2CError("project.json: this formula uses something that is not allowed: %r" % text,
                       "Allowed: numbers, axis names, + - * / **, comparisons, `a if c else b`, " + ", ".join(sorted(_FN)))

    return walk(tree), names


def make_curve(points, turn, what):
    """Cam table [[position, value], …] -> smooth function; repeats every 360 degrees when it follows a turning axis."""
    from scipy.interpolate import PchipInterpolator
    try:
        P = np.asarray(points, float).reshape(-1, 2)
    except (TypeError, ValueError):
        P = np.zeros((0, 2))
    P = P[np.argsort(P[:, 0], kind="stable")]
    if len(P) < 2 or (np.diff(P[:, 0]) <= 0).any() or (turn and P[-1, 0] - P[0, 0] > 360 + 1e-6):
        raise R2CError("project.json: %s.curve must be a list of [position, value], with positions that rise (within one turn)" % what)
    a, b = P[0, 0], P[-1, 0]
    if not turn:
        f = PchipInterpolator(P[:, 0], P[:, 1])
        return lambda x: float(f(min(max(x, a), b)))
    if b - a > 360 - 1e-6:
        if abs(P[-1, 1] - P[0, 1]) > 1e-4 * max(np.ptp(P[:, 1]), 1e-9):
            raise R2CError("project.json: %s.curve repeats every turn, but its value at %g is not the one at %g" % (what, b, a), "Something that moves on and on needs `ratio` or `expr`.")
        P = P[:-1]
    P = np.concatenate([P - [360, 0], P, P + [360, 0]])
    f = PchipInterpolator(P[:, 0], P[:, 1])
    return lambda x: float(f(a + (x - a) % 360))


def _fraction(x):
    """-0.25, "-12/36" or "2.5/360"."""
    q = str(x).replace(" ", "").split("/")
    if len(q) > 2:
        raise ValueError(x)
    return Fraction(q[0]) / Fraction(q[1] if len(q) == 2 else 1)


class Axes:
    """All joints. Free axes get a value from the footage or the plan; the others follow them."""

    def __init__(self, spec):
        self.spec, self.names, self.order = {}, list(spec), []
        for k, a in spec.items():
            a = _merge(AXIS, a, "axes." + k)
            a["dir"], a["at"] = direction(a["dir"], "axes.%s.dir" % k), np.asarray(a["at"], float).reshape(3)
            if a["kind"] not in ("turn", "slide"):
                raise R2CError("project.json: axes.%s.kind must be turn or slide" % k)
            if a["ratio"] is not None and not a["follows"]:
                raise R2CError("project.json: axes.%s has a ratio but no `follows`" % k)
            if a["curve"] is not None and not a["follows"]:
                raise R2CError("project.json: axes.%s has a curve but no `follows`" % k)
            if a["follows"] and a["ratio"] is None and a["expr"] is None and a["curve"] is None:
                a["ratio"] = 1
            a["fn"] = None
            if a["ratio"] is not None:
                try:
                    a["ratio"] = _fraction(a["ratio"]).limit_denominator(10000000)
                except (ValueError, ZeroDivisionError):
                    raise R2CError("project.json: axes.%s.ratio must look like \"-12/36\" or -0.25" % k)
                a["needs"] = {a["follows"]}
            elif a["curve"] is not None:
                f, q = make_curve(a["curve"], spec.get(a["follows"], {}).get("kind", "turn") == "turn", "axes." + k), a["follows"]
                a["fn"], a["needs"] = (lambda v, f=f, q=q: f(v[q])), {q}
            elif a["expr"] is not None:
                a["fn"], a["needs"] = compile_expr(a["expr"])
                if not a["needs"]:
                    raise R2CError("project.json: the formula of axes.%s does not name another axis" % k, "Use `offset` or `place` for something that does not move.")
            else:
                a["needs"] = set()
            self.spec[k] = a
        for k, a in self.spec.items():
            for q in list(a["needs"]) + ([a["on"]] if a["on"] else []):
                if q not in self.spec:
                    raise _bad_key("axes.%s refers to" % k, q, self.spec)
        left = dict(self.spec)
        while left:
            ready = [k for k, a in left.items() if not (a["needs"] & set(left)) and (not a["on"] or a["on"] not in left)]
            if not ready:
                raise R2CError("project.json: these axes follow each other in a circle: %s" % ", ".join(left))
            self.order += ready
            for k in ready:
                del left[k]
        self.free = [k for k in self.order if not self.spec[k]["needs"]]

    def values(self, free):
        """Free values -> value of every axis (degrees, or length for a slide)."""
        v = {}
        for k in self.order:
            a = self.spec[k]
            if not a["needs"]:
                v[k] = float(free.get(k, 0.0))
            elif a["fn"]:
                try:
                    v[k] = float(a["fn"](v)) + a["offset"]
                except (ArithmeticError, ValueError, TypeError) as e:
                    raise R2CError("The formula of axis %s failed: %s" % (k, e))
                if not math.isfinite(v[k]):
                    raise R2CError("The formula of axis %s does not give a number at %s." % (k, ", ".join("%s = %g" % (q, v[q]) for q in a["needs"])))
            else:
                v[k] = float(a["ratio"]) * v[a["follows"]] + a["offset"]
        return v

    def poses(self, free):
        """Axis name -> 4×4 matrix that moves a part from the assembled position."""
        v, M = self.values(free), {None: np.eye(4)}
        for k in self.order:
            a, T = self.spec[k], np.eye(4)
            if a["kind"] == "turn":
                T[:3, :3] = rot_vec(a["dir"] * np.radians(v[k]))
                T[:3, 3] = a["at"] - T[:3, :3] @ a["at"]
            else:
                T[:3, 3] = a["dir"] * v[k]
            M[k] = M[a["on"]] @ T
        return M

    def period(self, name):
        """Degrees of a free turning axis after which every axis is back where it was (None = not within 5000 turns)."""
        if self.spec[name]["kind"] != "turn":
            return None
        rate, rest = {}, []                                              # how fast every axis moves, where a fixed ratio says so exactly
        for k in self.order:
            a = self.spec[k]
            if not a["needs"]:
                rate[k] = float(k == name)
            elif a["fn"] is None and a["follows"] in rate:
                rate[k] = float(a["ratio"]) * rate[a["follows"]]
            else:
                rest.append(k)
                continue
            if a["kind"] == "slide" and rate[k]:
                return None                                             # runs on and on
        r = np.abs([q for k, q in rate.items() if self.spec[k]["kind"] == "turn"]) * np.arange(1, 5001)[:, None]
        turns = 1 + np.nonzero(np.abs(r - np.round(r)).max(1) < 3e-4)[0]      # whole numbers of turns on all of them
        if not rest:
            return 360 * int(turns[0]) if len(turns) else None
        at = lambda x: np.array([self.values({name: x})[k] for k in rest])
        turn = np.array([self.spec[k]["kind"] == "turn" for k in rest])
        X = 11.3 + np.arange(24) * 15.0                                  # formulas and curves have to be tried

        def same(d, x, v):
            e = at(x + 360.0 * d) - v
            return (np.abs(np.where(turn, (e + 180) % 360 - 180, e)) <= room).all()
        try:
            V = np.array([at(x) for x in X])
            room = np.where(turn, 0.1, 1e-3 * np.ptp(V, axis=0) + 1e-9)      # a slide may be given in metres: measure it by how far it goes
            return next((360 * int(d) for d in turns if all(same(int(d), x, v) for x, v in zip(X, V))), None)
        except R2CError:                                                # a formula that has no value over a part of the turn
            return None


# ---------------------------------------------------------------- parts

class Part:
    def __init__(self, name, spec, folder, cache):
        s = _merge(PART, {"file": spec} if isinstance(spec, str) else spec, "parts." + name)
        if not s["file"]:
            raise R2CError("project.json: parts.%s has no file" % name)
        if s["finish"] not in FINISH:
            raise R2CError("project.json: parts.%s.finish must be one of %s" % (name, ", ".join(FINISH)))
        self.name, self.axis, self.finish = name, s["axis"], s["finish"]
        self.loose = (s["loose"] if isinstance(s["loose"], str) else name) if s["loose"] else None
        try:
            self.color = hex_lin(s["color"])
        except (ValueError, TypeError):
            raise R2CError("project.json: parts.%s.color must look like \"#22262a\"" % name)
        self.V, self.F = meshio.load(os.path.join(folder, s["file"]), cache)
        self.M = place(s["place"], "parts.%s.place" % name)
        self.V = self.V @ self.M[:3, :3].T + self.M[:3, 3]
        self.morph = None
        if s["morph"]:                                 # a shape that changes with an axis: a row of meshes over one period
            m = _merge({"files": None, "axis": None, "period": 360.0}, s["morph"], "parts.%s.morph" % name)
            files = sorted(glob.glob(os.path.join(folder, m["files"] or "")))
            if len(files) < 2:
                raise R2CError("project.json: parts.%s.morph.files matches %d files" % (name, len(files)))
            S = [meshio.load(f, cache) for f in files]
            if any(len(v) != len(S[0][0]) or not np.array_equal(f, S[0][1]) for v, f in S):
                raise R2CError("The morph files of %s do not have the same triangles." % name,
                               "Save them as .npz or .ply from one mesh whose points move, so that point k is always the same point.")
            self.morph = (np.stack([v for v, _ in S]) @ self.M[:3, :3].T + self.M[:3, 3], m["axis"], float(m["period"]))
            self.V, self.F = self.morph[0][0], S[0][1]
        self.closed, vol = meshio.check(self.V, self.F)
        if self.closed and vol < 0:
            self.F = self.F[:, ::-1].copy()

    def shape(self, values):
        """Corners in the assembled position (changes only for morphing parts)."""
        if not self.morph:
            return self.V
        S, axis, period = self.morph
        u = (values[axis] / period) % 1.0 * len(S)
        i, w = int(u) % len(S), u - int(u)
        return S[i] * (1 - w) + S[(i + 1) % len(S)] * w


def place(s, where):
    """{"rotate": [rx, ry, rz], "move": [x, y, z], "scale": s}: scale, turn about x, then y, then z, then move. Or a 4×4 matrix."""
    M = np.eye(4)
    if s is None:
        return M
    if isinstance(s, dict):
        s = _merge({"rotate": [0, 0, 0], "move": [0, 0, 0], "scale": 1.0}, s, where)
        r = np.radians(np.asarray(s["rotate"], float))
        R = rot_vec([0, 0, r[2]]) @ rot_vec([0, r[1], 0]) @ rot_vec([r[0], 0, 0])
        M[:3, :3], M[:3, 3] = R * float(s["scale"]), s["move"]
        return M
    M = np.asarray(s, float)
    if M.shape == (3, 4):
        M = np.vstack([M, [0, 0, 0, 1]])
    if M.shape != (4, 4):
        raise R2CError("project.json: %s must be an object or a 4×4 matrix" % where)
    return M


class Project:
    def __init__(self, folder, need_video=True):
        self.dir = os.path.abspath(folder)
        self.file = os.path.join(self.dir, "project.json")
        if not os.path.isfile(self.file):
            raise R2CError("No project.json in %s" % self.dir, "Create one with `r2c.py init VIDEO --parts *.stl --project DIR`.")
        self.work, self.out = os.path.join(self.dir, "work"), os.path.join(self.dir, "out")
        self.c = c = _merge(DEFAULTS, read_json(self.file))
        name = c["output"]["name"]
        if not isinstance(name, str) or not name.strip(" .") or any(q in '/\\:*?"<>|' or ord(q) < 32 for q in name):
            raise R2CError("project.json: output.name must be a plain file name without a folder, not %r" % (name,))
        if c["video"]["file"] and os.path.realpath(os.path.dirname(os.path.join(self.dir, c["video"]["file"]))) == os.path.realpath(self.out):
            raise R2CError("The video lies in the folder `out`, where the results are written.", "Move it somewhere else and correct video.file.")
        if c["schema"] != 1:
            raise R2CError("project.json: schema %r is not known to this version." % c["schema"])
        if not c["parts"]:
            raise R2CError("project.json lists no parts.", "Add at least one 3D file under \"parts\".")
        if "in" in c["parts"] or "out" in c["parts"]:
            raise R2CError("project.json: a part cannot be called \"in\" or \"out\", because that is what the two cuts are called.", "Give it another name under `parts`.")
        for k, lo, hi in (("size", 0.1, 2), ("samples", 1, 1e5), ("shutter", 0, 1)):
            if not isinstance(c["look"][k], (int, float)) or not lo <= c["look"][k] <= hi:
                raise R2CError("project.json: look.%s must be a number from %g to %g, not %r" % (k, lo, hi, c["look"][k]))
        if c["text"]["font"]:
            c["text"]["font"] = os.path.join(self.dir, c["text"]["font"])
        c["align"]["exclude"] = [_merge({"poly": [], "from": None, "to": None}, e, "align.exclude[%d]" % i) for i, e in enumerate(c["align"]["exclude"])]
        for e in c["align"]["exclude"]:
            if not isinstance(e["poly"], list) or len(e["poly"]) < 3 or any(not isinstance(q, list) or len(q) != 2 for q in e["poly"]):
                raise R2CError("project.json: every entry of align.exclude needs `poly`: three or more corners, [[x, y], [x, y], [x, y]].")
        self.axes = Axes(c["axes"])
        self.parts = [Part(k, v, self.dir, os.path.join(self.work, "converted")) for k, v in c["parts"].items()]
        self.names = [p.name for p in self.parts]
        for p in self.parts:
            for a in [p.axis] + ([p.morph[1]] if p.morph else []):
                if a and a not in self.axes.spec:
                    raise _bad_key("parts.%s refers to axis" % p.name, a, self.axes.spec)
        self.moving = self._moving()
        self.up = direction(c["up"], "up")
        static = [p for p, m in zip(self.parts, self.moving) if not m] or self.parts
        lo = min(float((p.V @ self.up).min()) for p in static)
        self.table = None if c["table"] is None else lo if c["table"] == "auto" else float(c["table"])
        self.groups = self._groups()
        known, a = self.names + ["in", "out"], c["align"]["accept"]
        c["align"]["accept"] = a = [a] if isinstance(a, str) else list(a or [])
        for k in a:
            if k not in known:
                raise R2CError("project.json: align.accept is a list of part names, \"in\" or \"out\", and %r is none of them." % (k,), "Known: " + ", ".join(known))
        X = np.concatenate([p.V for p in self.parts])
        self.lo, self.hi = X.min(0), X.max(0)
        self.center, self.size = (self.lo + self.hi) / 2, float(np.linalg.norm(self.hi - self.lo))
        for kind, known in KEYS.items():
            c["cg"][kind] = [_merge(known, x, "cg.%s[%d]" % (kind, i)) for i, x in enumerate(c["cg"][kind])]

    def _groups(self):
        """Loose parts: {group: (part numbers, middle)}"""
        out = {}
        for i, p in enumerate(self.parts):
            if p.loose:
                out.setdefault(p.loose, []).append(i)
        for g, q in out.items():
            X = np.concatenate([self.parts[i].V for i in q])
            out[g] = (q, (X.min(0) + X.max(0)) / 2)
        return out

    def loosened(self, names):
        """The same project with these parts loose: to see whether play explains a bad fit."""
        q = copy.copy(self)
        q.parts = [copy.copy(p) for p in self.parts]
        for p in q.parts:
            if p.name in names:
                p.loose = p.name
        q.groups = q._groups()
        return q

    def freed(self, axis):
        """The same project with one driven axis on its own: to see what the part really does."""
        q = copy.copy(self)
        q.axes = copy.copy(self.axes)
        q.axes.spec = dict(self.axes.spec, **{axis: dict(self.axes.spec[axis], follows=None, ratio=None, expr=None, curve=None, fn=None, needs=set(), offset=0.0)})
        q.axes.free = [k for k in q.axes.order if not q.axes.spec[k]["needs"]]
        return q

    def _moving(self):
        out = []
        for p in self.parts:
            k, m = p.axis, bool(p.morph)
            while k:
                m, k = True, self.axes.spec[k]["on"]
            out.append(m)
        return out

    def stamp(self):
        """Fingerprint of shapes and joints (not of colours): tells whether an alignment still fits the model."""
        h = hashlib.sha1(repr([2, self.names, [p.axis for p in self.parts], self.table, self.up.tolist(), "%.5g" % self.size]).encode())      # the first number: the kind of align.json
        for k in self.axes.order:
            a = self.axes.spec[k]
            h.update(repr([k, a["at"].tolist(), a["dir"].tolist(), a["kind"], a["follows"], str(a["ratio"]), a["expr"], a["on"], a["offset"]] + ([a["curve"]] if a["curve"] is not None else [])).encode())
        for p in self.parts:
            h.update(np.round((p.morph[0] if p.morph else p.V) / self.size * 1e5).astype(np.int32).tobytes())
            h.update(p.F.astype(np.int32).tobytes())
            h.update(repr(p.morph[1:] if p.morph else None).encode())
        return h.hexdigest()[:16]

    def asked(self, key):
        """Fingerprint of what `align` was asked to do at one seam."""
        a = self.c["align"]
        return hashlib.sha1(repr([a["focal_35mm"], a["focal_lock"], a["exclude"], a[key], [p.loose for p in self.parts]]).encode()).hexdigest()[:12]

    def unit(self, axis):
        """What counts as one degree on this axis: 1 on a turning one, a short distance on a sliding one."""
        return 1.0 if self.axes.spec[axis]["kind"] == "turn" else 0.0044 * self.size

    def length(self, v, fine=0):
        """A length as text, with as many digits as make sense for a model of this size (it may be in metres or in inches)."""
        return "%.*f" % (max(0, 3 + fine - int(np.floor(np.log10(max(self.size, 1e-12))))), v)

    def value(self, axis, v):
        """The value of an axis as text."""
        return "%.1f" % v if self.axes.spec[axis]["kind"] == "turn" else self.length(v, 1)

    def part_index(self, name):
        if name not in self.names:
            raise _bad_key("part", str(name), self.names)
        return self.names.index(name)

    def meshes(self, free=None, offsets=None, skip=()):
        """World-space triangles for raster.draw at the given free axis values."""
        free = free or {}
        M, v = self.matrices(free, offsets), self.axes.values(free) if any(p.morph for p in self.parts) else None
        out = []
        for i, p in enumerate(self.parts):
            if i in skip or p.name in skip:
                continue
            out.append((p.shape(v) @ M[i, :3, :3].T + M[i, :3, 3], p.F, i))
        return out

    def matrices(self, free=None, offsets=None):
        """Position of every part. `offsets`: how the loose ones really sit, {group: [turn about its middle (3, radians), shift (3)]}."""
        M = self.axes.poses(free or {})
        out = np.stack([M[p.axis] for p in self.parts])
        for g, d in (offsets or {}).items():
            if g in self.groups:
                q, mid = self.groups[g]
                T = np.eye(4)
                T[:3, :3] = rot_vec(np.asarray(d[:3], float))
                T[:3, 3] = mid + d[3:] - T[:3, :3] @ mid
                out[q] = T @ out[q]
        return out

    def cull(self):
        """Faces that look away may be skipped on closed solids: True, or one answer for every part."""
        q = np.array([p.closed for p in self.parts])
        return True if q.all() else q

    def time(self, key):
        t = self.c["cut"][key]
        if t is None:
            raise R2CError("project.json: cut.%s is not set." % key,
                           "Look at `r2c.py frames` and choose a time (seconds) without hands in the picture.")
        return float(t)
