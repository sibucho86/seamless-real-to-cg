"""Read 3D shapes without a CAD program: STL, OBJ, PLY, 3MF, NPZ. STEP goes through a CAD command, glTF/FBX through Blender.

Every loader returns (V, F): float64 N×3 corners and int64 M×3 triangles, in the units of the file.
"""
import hashlib
import os
import subprocess
import zipfile
import xml.etree.ElementTree as ET

import numpy as np

from .util import R2CError, find_cad, run_blender, say

DIRECT = (".stl", ".obj", ".ply", ".3mf", ".npz")
VIA_BLENDER = (".glb", ".gltf", ".fbx", ".blend", ".usd", ".usdc", ".usda", ".usdz", ".dae")
VIA_CAD = (".step", ".stp", ".iges", ".igs", ".solidcraft", ".fcstd", ".brep")
EXTENSIONS = set(DIRECT + VIA_BLENDER + VIA_CAD)
MOST = 20_000_000                                                       # triangles in one file; more is a mistake or an attack


def weld(T, tol=None):
    """Triangle soup (M×3×3) -> shared corners. Corners closer than tol become one."""
    X = np.asarray(T, float).reshape(-1, 3)
    size = float(np.ptp(X, axis=0).max()) if len(X) else 1.0
    tol = tol or max(size * 1e-6, 1e-9)
    key = np.round((X - X.min(0)) / tol).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    F = inv.reshape(-1, 3)
    V = X[first]
    good = (F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 2] != F[:, 0])
    return V, F[good]


def load_stl(path):
    with open(path, "rb") as f:
        b = f.read()
    if len(b) >= 84:
        n = int(np.frombuffer(b[80:84], "<u4")[0])
        if len(b) >= 84 + 50 * n and (n > 0 and (len(b) - 84 - 50 * n) < 50 or not b[:5].lower() == b"solid"):
            a = np.frombuffer(b, np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), n, 84)
            return weld(a["v"])
    pts = []
    for line in b.decode("ascii", "replace").splitlines():
        s = line.split()
        if s and s[0].lower() == "vertex":
            pts.append([float(x) for x in s[1:4]])
    if not pts or len(pts) % 3:
        raise R2CError("Could not read %s as STL." % path)
    return weld(np.array(pts).reshape(-1, 3, 3))


def load_obj(path):
    V, F = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.split()
            if not s:
                continue
            if s[0] == "v":
                V.append([float(x) for x in s[1:4]])
            elif s[0] == "f":
                i = [int(x.split("/")[0]) for x in s[1:]]
                i = [k - 1 if k > 0 else len(V) + k for k in i]
                F += [[i[0], i[k], i[k + 1]] for k in range(1, len(i) - 1)]
    if not F:
        raise R2CError("No faces in %s." % path)
    return weld(np.array(V)[np.array(F)])


_PLY = {"char": "i1", "uchar": "u1", "short": "i2", "ushort": "u2", "int": "i4", "uint": "u4", "float": "f4", "double": "f8",
        "int8": "i1", "uint8": "u1", "int16": "i2", "uint16": "u2", "int32": "i4", "uint32": "u4", "float32": "f4", "float64": "f8"}


def load_ply(path):
    with open(path, "rb") as f:
        b = f.read()
    end = b.index(b"end_header")
    end = b.index(b"\n", end) + 1
    head = b[:end].decode("ascii", "replace").split("\n")
    fmt, elems = "ascii", []
    for line in head:
        s = line.split()
        if s[:1] == ["format"]:
            fmt = s[1]
        elif s[:1] == ["element"]:
            elems.append([s[1], int(s[2]), []])
        elif s[:1] == ["property"]:
            elems[-1][2].append(s[1:])
    V, F = None, []
    if fmt == "ascii":
        rows = [r.split() for r in b[end:].decode("ascii", "replace").splitlines() if r.strip()]
        k = 0
        for name, n, props in elems:
            if name == "vertex":
                ix = [[p[-1] for p in props].index(c) for c in "xyz"]
                V = np.array([[float(r[i]) for i in ix] for r in rows[k:k + n]])
            elif name == "face":
                for r in rows[k:k + n]:
                    i = [int(x) for x in r[1:1 + int(r[0])]]
                    F += [[i[0], i[j], i[j + 1]] for j in range(1, len(i) - 1)]
            k += n
    else:
        e = "<" if "little" in fmt else ">"
        p = end
        for name, n, props in elems:
            if all(q[0] != "list" for q in props):
                dt = np.dtype([(q[-1], e + _PLY[q[0]]) for q in props])
                a = np.frombuffer(b, dt, n, p)
                p += dt.itemsize * n
                if name == "vertex":
                    V = np.stack([a[c].astype(float) for c in "xyz"], 1)
            else:
                for _ in range(n):
                    for q in props:
                        if q[0] == "list":
                            c = int(np.frombuffer(b, e + _PLY[q[1]], 1, p)[0])
                            p += np.dtype(_PLY[q[1]]).itemsize
                            i = np.frombuffer(b, e + _PLY[q[2]], c, p)
                            p += np.dtype(_PLY[q[2]]).itemsize * c
                            if name == "face" and q[-1].startswith("vertex"):
                                F += [[i[0], i[j], i[j + 1]] for j in range(1, c - 1)]
                        else:
                            p += np.dtype(_PLY[q[0]]).itemsize
    if V is None or not F:
        raise R2CError("No triangles in %s (point clouds cannot be used)." % path)
    return weld(V[np.array(F, np.int64)])


def load_3mf(path):
    """All build items of a 3MF, in the positions they have on the plate."""
    ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
    P = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path"

    def mat(s):
        M = np.eye(4)
        if s:
            M[:3, :] = np.array([float(x) for x in s.split()]).reshape(4, 3).T
        return M

    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > 4e9:
            raise R2CError("%s unpacks to more than 4 GB." % path)
        models = {n: ET.fromstring(z.read(n)) for n in z.namelist() if n.lower().endswith(".model")}
    if not models:
        raise R2CError("No model inside %s." % path)
    objs = {(n, o.get("id")): o for n, r in models.items() for o in r.iter("{%s}object" % ns["m"])}
    out = []

    def walk(n, i, M, above=()):
        o = objs.get((n, i))
        if o is None:
            return
        if (n, i) in above:
            raise R2CError("%s is broken: an object contains itself." % path)
        mesh = o.find("m:mesh", ns)
        if mesh is not None:
            V = np.array([[float(v.get(c)) for c in "xyz"] for v in mesh.find("m:vertices", ns)])
            F = np.array([[int(t.get(c)) for c in ("v1", "v2", "v3")] for t in mesh.find("m:triangles", ns)])
            if len(F):
                out.append((V @ M[:3, :3].T + M[:3, 3])[F])
                if sum(map(len, out)) > MOST:
                    raise R2CError("%s has more than %d million triangles." % (path, MOST // 1000000), "Export it coarser; a picture cannot show that much.")
        for c in o.findall("m:components/m:component", ns):
            walk((c.get(P) or n).lstrip("/"), c.get("objectid"), M @ mat(c.get("transform")), above + ((n, i),))

    for n, r in models.items():
        for it in r.findall("m:build/m:item", ns):
            walk((it.get(P) or n).lstrip("/"), it.get("objectid"), mat(it.get("transform")))
    if not out:
        raise R2CError("No triangles inside %s." % path)
    return weld(np.concatenate(out))


def load_npz(path):
    d = np.load(path)
    return d["V"].astype(float), d["F"].astype(np.int64)


def save_npz(path, V, F):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    np.savez_compressed(path, V=np.asarray(V, np.float64), F=np.asarray(F, np.int32))


def save_stl(path, V, F):
    T = np.asarray(V, np.float32)[F]
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-30)
    a = np.zeros(len(T), np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    a["n"], a["v"] = n, T
    with open(path, "wb") as f:
        f.write(b"r2c binary STL".ljust(80, b" ") + np.uint32(len(T)).tobytes() + a.tobytes())


def convert_cad(path, out_stl):
    """STEP / IGES / SolidCraft file -> STL."""
    cad = find_cad()
    if "solidcraft" in cad:
        r = subprocess.run([cad["solidcraft"], "run", path, "--out", out_stl, "--quiet"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if r.returncode == 0 and os.path.isfile(out_stl):
            return out_stl
        say("  SolidCraft could not convert it: " + r.stdout.decode("utf-8", "replace").strip()[-300:])
    if "freecad" in cad:
        code = "import sys, Part, Mesh, MeshPart\ns = Part.Shape(); s.read(%r)\nm = MeshPart.meshFromShape(Shape=s, LinearDeflection=0.05, AngularDeflection=0.2)\nm.write(%r)\n"
        script = out_stl + ".py"
        with open(script, "w", encoding="utf-8") as f:
            f.write(code % (os.path.abspath(path), os.path.abspath(out_stl)))
        subprocess.run([cad["freecad"], script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        os.remove(script)
        if os.path.isfile(out_stl):
            return out_stl
    raise R2CError("%s is a CAD file, and no program that can convert it was found." % os.path.basename(path),
                   "Export it as STL from your CAD, or install SolidCraft (free). See references/models.md.")


def load(path, cache=None):
    """Load any supported shape. `cache` is a folder for converted files."""
    if not os.path.isfile(path):
        raise R2CError("Shape file not found: %s" % path)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".stl":
        return load_stl(path)
    if ext == ".obj":
        return load_obj(path)
    if ext == ".ply":
        return load_ply(path)
    if ext == ".3mf":
        return load_3mf(path)
    if ext == ".npz":
        return load_npz(path)
    if ext in VIA_BLENDER + VIA_CAD:
        cache = cache or os.path.dirname(path)
        os.makedirs(cache, exist_ok=True)
        where = hashlib.sha1(os.path.realpath(path).encode("utf-8", "replace")).hexdigest()[:6]      # two folders may hold a file of the same name
        new = os.path.join(cache, "%s.%s%s" % (os.path.basename(path), where, ".npz" if ext in VIA_BLENDER else ".stl"))
        if not os.path.isfile(new) or os.path.getmtime(new) < os.path.getmtime(path):
            say("  converting %s" % os.path.basename(path))
            if ext in VIA_BLENDER:
                run_blender("convert.py", [os.path.abspath(path), os.path.abspath(new)], hint="Save the shape as STL, OBJ or 3MF in the program it comes from, and use that file.")
            else:
                convert_cad(path, new)
        return load(new)
    raise R2CError("Unknown shape format: %s" % path, "Use STL, OBJ, PLY, 3MF, STEP, glTF, FBX or .blend.")


# ---------------------------------------------------------------- inspection

def edges_of(F):
    """Undirected edges with the faces on both sides: (E k×2, faces k×2 with -1 for a border, count)."""
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    f = np.tile(np.arange(len(F)), 3)
    d = e[:, 0] < e[:, 1]
    s = np.sort(e, 1)
    u, inv, cnt = np.unique(s, axis=0, return_inverse=True, return_counts=True)
    inv = inv.reshape(-1)
    face = np.full((len(u), 2), -1)
    face[inv[d], 0] = f[d]
    face[inv[~d], 1] = f[~d]
    return u, face, cnt


def check(V, F):
    """Is it closed, and do its normals point outward? Returns (closed, volume)."""
    _, face, cnt = edges_of(F)
    T = V[F] - V.mean(0)
    vol = float(np.einsum("ij,ij->i", T[:, 0], np.cross(T[:, 1], T[:, 2])).sum() / 6)
    return bool((cnt == 2).all() and (face >= 0).all()), vol


def split(V, F):
    """One mesh with several separate solids -> [(V, F)], largest first. Hollows stay with the solid around them."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    e = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), 1)
    f = np.tile(np.arange(len(F)), 3)
    o = np.lexsort((f, e[:, 1], e[:, 0]))
    e, f = e[o], f[o]
    new = np.r_[True, (e[1:] != e[:-1]).any(1)]
    k = np.arange(len(e)) - np.maximum.accumulate(np.where(new, np.arange(len(e)), 0))
    a = np.nonzero(k[1:] % 2 == 1)[0]                                    # four faces at one edge: solids that touch. They are written one after the other, so neighbours in the file belong together
    n, lab = connected_components(coo_matrix((np.ones(len(a)), (f[a], f[a + 1])), shape=(len(F), len(F))), directed=False)
    got = []
    for i in range(n):
        G = F[lab == i]
        u, inv = np.unique(G, return_inverse=True)
        X = V[u]
        T = X[inv.reshape(-1, 3)] - X.mean(0)
        got.append([X, inv.reshape(-1, 3), float(np.einsum("ij,ij->i", T[:, 0], np.cross(T[:, 1], T[:, 2])).sum() / 6), X.min(0), X.max(0)])
    solid = [g for g in got if g[2] > 0] or got
    for g in got:
        if g[2] <= 0 and solid is not got:                               # a hollow: joined to the smallest solid that contains it
            home = [s for s in solid if (s[3] <= g[3] + 1e-9).all() and (s[4] >= g[4] - 1e-9).all()]
            if home:
                s = min(home, key=lambda s: np.linalg.norm(s[4] - s[3]))
                s[1] = np.concatenate([s[1], g[1] + len(s[0])])
                s[0] = np.concatenate([s[0], g[0]])
            else:
                solid.append(g)
    solid.sort(key=lambda s: -round(float(np.linalg.norm(s[4] - s[3])), 4))
    return [(s[0], s[1]) for s in solid]


def round_outline(V, dirs):
    """Gears, wheels and knobs have a round outline: dict(dir, at, r) of the line through its middle, or None."""
    from scipy.spatial import ConvexHull
    try:
        from scipy.spatial import QhullError
    except ImportError:                                                 # scipy 1.7
        from scipy.spatial.qhull import QhullError
    best = None
    for d in dirs:
        x = np.cross(d, [0, 0, 1.0]) if abs(d[2]) < 0.9 else np.cross(d, [1.0, 0, 0])
        x /= np.linalg.norm(x)
        y = np.cross(d, x)
        P = np.stack([V @ x, V @ y], 1)
        try:
            P = P[ConvexHull(P).vertices]
        except QhullError:
            continue
        c = (P.min(0) + P.max(0)) / 2
        for k in range(300):                                            # walk towards the middle of the smallest circle around all points
            c = c + (P[np.argmax(((P - c) ** 2).sum(1))] - c) / (k + 2)
        for _ in range(2):                                              # the circle through the points that touch it
            r = np.linalg.norm(P - c, axis=1)
            q = P[r > 0.98 * r.max()]
            if len(q) < 5:
                break
            c = np.linalg.lstsq(np.c_[2 * q, np.ones(len(q))], (q ** 2).sum(1), rcond=None)[0][:2]
        r = np.linalg.norm(P - c, axis=1)
        q = P[r > 0.985 * r.max()] - c
        a = np.sort(np.degrees(np.arctan2(q[:, 1], q[:, 0])))
        if len(a) >= 5 and max(np.diff(a).max(), a[0] + 360 - a[-1]) < 75 and (best is None or r.max() > best["r"]):
            h = V @ d
            best = dict(dir=np.asarray(d, float), at=x * c[0] + y * c[1] + d * (h.min() + h.max()) / 2, r=float(r.max()))
    return best


def round_axes(marks):
    """Lines that round edges share, best first: dict(dir, at, count, r). Shafts, bores and wheels turn on such a line."""
    out = []
    for m in marks:
        if m["kind"] != "circle":
            continue
        for g in out:
            if abs(g["dir"] @ m["n"]) > 0.9995 and np.linalg.norm(np.cross(m["xyz"] - g["at"], g["dir"])) < 0.02 * max(m["r"], g["r"]):
                g["count"] += 1
                g["r"] = max(g["r"], m["r"])
                break
        else:
            out.append(dict(dir=m["n"], at=m["xyz"], count=1, r=m["r"]))
    return sorted(out, key=lambda g: -g["count"] * g["r"])


def _bends(P, closed, reach, turn=50.0):
    """Middle of the tight corners of a line (rounded corners have no single sharp point)."""
    if len(P) > 1500:                                                  # long, finely divided lines: every few points are enough
        P = P[::len(P) // 1500 + 1]
    n = len(P)
    d = np.roll(P, -1, 0) - P
    L = np.linalg.norm(d, axis=1)
    if not closed:
        L[-1] = 0
    d = d / np.maximum(L, 1e-30)[:, None]
    a = np.degrees(np.arccos(np.clip((d * np.roll(d, 1, 0)).sum(1), -1, 1)))        # turn at every point
    if not closed:
        a[[0, -1]] = 0
    s = np.cumsum(L) - L
    total = L.sum()
    gap = np.abs(s[:, None] - s[None])
    near = (np.minimum(gap, total - gap) if closed else gap) <= min(0.045 * total, reach)
    w = (near * a[None]).sum(1)                                        # turn within a short stretch
    out = []
    for i in np.argsort(-w, kind="stable"):
        if w[i] < turn or len(out) >= 12:
            break
        m = near[i] & (a > 1)                                         # centre of that turn
        j = np.nonzero(m)[0]
        r = (s[j] - s[i] + total / 2) % total - total / 2 if closed else s[j] - s[i]
        k = j[np.argmin(np.abs(r - np.average(r, weights=a[j])))]
        far = [abs(s[k] - s[q]) for q, _ in out]
        if all((min(g, total - g) if closed else g) > 1.3 * min(0.045 * total, reach) for g in far):
            out.append((k, P[k]))
    return [q for _, q in out]


def _lines(nb):
    """Sharp edges joined to lines: [(vertex numbers, closed?)]. Lines end where three or more edges meet."""
    used, out = set(), []

    def walk(a, b):
        line = [a, b]
        used.add((a, b)), used.add((b, a))
        while len(nb[line[-1]]) == 2 and line[-1] != line[0]:
            q = [v for v in nb[line[-1]] if v != line[-2]]
            if not q or (line[-1], q[0]) in used:
                break
            used.add((line[-1], q[0])), used.add((q[0], line[-1]))
            line.append(q[0])
        return line

    for ends in (True, False):
        for a in nb:
            if (len(nb[a]) != 2) == ends:
                for b in nb[a]:
                    if (a, b) not in used:
                        l = walk(a, b)
                        out.append((l[:-1], True) if l[0] == l[-1] and len(l) > 3 else (l, False))
    return out


def landmarks(V, F, angle=40.0, limit=160):
    """Points that are easy to find in a photo: centres of round edges, sharp corners, the middle of rounded corners.

    Returns a list of dict(kind='circle'|'corner'|'bend', xyz, r). The order never changes, so the index is a name.
    """
    E, face, _ = edges_of(F)
    N = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-30)
    both = (face >= 0).all(1)
    sharp = both & ((N[face[:, 0]] * N[face[:, 1]]).sum(1) < np.cos(np.radians(angle)))
    E = E[sharp]
    out = []
    if not len(E):
        return out
    nb = {}
    for a, b in E.tolist():
        nb.setdefault(a, []).append(b)
        nb.setdefault(b, []).append(a)
    used = set()
    size = float(np.linalg.norm(np.ptp(V, axis=0)))
    for line, closed in _lines(nb):
        if len(line) < 6:
            continue
        P = V[line]
        if closed and len(line) >= 10:
            c = P.mean(0)
            r = np.linalg.norm(P - c, axis=1)
            _, sv, axes = np.linalg.svd(P - c, full_matrices=False)
            flat, normal = sv[-1] / np.sqrt(len(P)), axes[-1]
            step = np.linalg.norm(np.roll(P, -1, 0) - P, axis=1).max()    # the corners of a rounded box lie on a circle, too
            if r.std() < 0.02 * r.mean() and flat < 0.01 * r.mean() + 1e-9 and step < 0.8 * r.mean():
                out.append(dict(kind="circle", xyz=c, r=float(r.mean()), n=normal * np.sign(normal[np.argmax(np.abs(normal))])))
                used.update(line)
                continue
        out += [dict(kind="bend", xyz=q, r=0.0) for q in _bends(P, closed, 0.04 * size)]
    for a, q in nb.items():                                            # corners: three or more sharp edges meet, or a sharp bend
        if a in used:
            continue
        d = V[q] - V[a]
        d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-30)
        if len(q) >= 3 or (len(q) == 2 and d[0] @ d[1] > -0.8):
            out.append(dict(kind="corner", xyz=V[a].copy(), r=0.0))
    c = V.mean(0)
    out.sort(key=lambda o: ("circle bend corner".split().index(o["kind"]), -round(float(np.linalg.norm(o["xyz"] - c) + o["r"]), 4)))
    keep = []                                                          # drop points that sit on top of each other
    for o in out:
        if all(np.linalg.norm(o["xyz"] - k["xyz"]) > 0.015 * size or o["kind"] != k["kind"] for k in keep):
            keep.append(o)
        if len(keep) >= limit:
            break
    return keep
