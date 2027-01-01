"""Hand scenes over to Blender: same cameras and shapes, in tidy units (z up, table at 0, machine about 10 units large)."""
import hashlib
import os

import numpy as np

from .project import FINISH
from .util import read_json, run_blender, write_json

R0, R1 = 1.6, 5.0                                                       # table turns into backdrop between these distances (x size)


class Stage:
    def __init__(self, proj, light):
        self.p, self.S, self.k = proj, light.S, 10.0 / proj.size
        self.c0 = proj.center if proj.table is None else proj.center + (proj.table - proj.center @ proj.up) * proj.up

    def points(self, V):
        return (V - self.c0) @ self.S.T * self.k

    def poses(self, M):
        """(…, 4, 4) world movement -> the same movement in stage units."""
        A, b = M[..., :3, :3], M[..., :3, 3]
        o = np.zeros(M.shape)
        o[..., :3, :3] = self.S @ A @ self.S.T
        o[..., :3, 3] = ((A @ self.c0) + b - self.c0) @ self.S.T * self.k
        o[..., 3, 3] = 1
        return o

    def camera(self, c):
        return c.f, c.cx, c.cy, c.R @ self.S.T, self.k * (c.R @ self.c0 + c.t)


class Shots:
    """What changes from picture to picture. Every list has one entry per picture."""

    def __init__(self, cams, M, ghost=None, tint=None, cut=None, hide=None, cut_dir=None, values=None):
        T, K = M.shape[:2]
        self.cams, self.M = cams, M
        self.ghost = np.zeros((T, K)) if ghost is None else ghost
        self.tint = np.zeros((T, K, 4)) if tint is None else tint
        self.cut = np.full((T, K), -1e9) if cut is None else cut
        self.hide = np.zeros((T, K), bool) if hide is None else hide
        self.cut_dir = np.zeros((K, 3)) if cut_dir is None else cut_dir
        self.values = values or [None] * T                              # value of every axis, for parts that change their shape


def render(proj, light, shots, outs, envs, folder, samples=128, device="auto", denoise=True, colors=None, table=None, backdrop=None,
           seconds=None, talk=0, reuse=False, name="job"):
    """Draw every shot into outs[i] (.exr). With `reuse`, pictures whose inputs did not change are kept. Returns how many are still missing."""
    os.makedirs(folder, exist_ok=True)
    st, c0 = Stage(proj, light), shots.cams[0]
    colors = {p.name: light.color(p) for p in proj.parts} if colors is None else colors
    parts, D = [], {}
    for i, p in enumerate(proj.parts):
        r, m = FINISH[p.finish]
        col = np.clip(colors[p.name], 0, 0.92)
        d = shots.cut_dir[i]
        face = np.clip(col * 0.8 + 0.10, 0, 1) * light.irradiance(-(st.S @ d)[None])[0]
        parts.append(dict(name=p.name, color=col.tolist(), rough=r, metal=m, closed=bool(p.closed), cut_dir=(st.S @ d).tolist(), cut_color=face.tolist()))
        D["V%d" % i], D["F%d" % i] = st.points(p.V).astype(np.float32), p.F.astype(np.int32)
        if p.morph:
            D["S%d" % i] = st.points(p.morph[0]).astype(np.float32)
            D["U%d" % i] = np.array([v[p.morph[1]] / p.morph[2] % 1.0 * len(p.morph[0]) for v in shots.values])
    cams = [st.camera(c) for c in shots.cams]
    D["cam"] = np.array([[c[0], c[1], c[2]] for c in cams])
    D["R"], D["t"] = np.stack([c[3] for c in cams]), np.stack([c[4] for c in cams])
    D["M"] = st.poses(shots.M)
    D["ghost"], D["tint"], D["hide"] = shots.ghost, shots.tint, shots.hide
    shift = shots.cut_dir @ st.c0
    D["cut"] = np.where(shots.cut > -1e8, (shots.cut - shift) * st.k, -1e9)
    tb = None if proj.table is None else dict(z=0.0, r0=R0 * 10, r1=R1 * 10, color=np.clip(light.table if table is None else table, 0, 0.95).tolist())
    job = dict(w=c0.w, h=c0.h, samples=int(samples), device=device, denoise=bool(denoise), parts=parts, table=tb,
               backdrop=np.asarray(light.backdrop if backdrop is None else backdrop).tolist(), data=os.path.join(folder, name + ".npz"), talk=talk, seconds=seconds)
    # a fingerprint of everything that goes into one picture
    same = hashlib.sha1(repr([job[k] for k in ("w", "h", "samples", "denoise", "parts", "table", "backdrop")]).encode())
    for k in sorted(D):
        if k[0] in "VFS":
            same.update(np.ascontiguousarray(D[k]).tobytes())
    files = {e: hashlib.sha1(open(e, "rb").read()).hexdigest() for e in set(envs)}
    marks = []
    for i in range(len(outs)):
        h = same.copy()
        h.update(files[envs[i]].encode())
        for k in ("cam", "R", "t", "M", "ghost", "tint", "hide", "cut"):
            h.update((np.round(D[k][i].astype(float), 6) + 0.0).tobytes())
        for k in sorted(D):
            if k[0] == "U":
                h.update(np.round(D[k][i], 6).tobytes())
        marks.append(h.hexdigest())
    index = os.path.join(folder, name + "_index.json")
    old = read_json(index) if reuse and os.path.isfile(index) else {}
    todo = [i for i in range(len(outs)) if not (reuse and os.path.isfile(outs[i]) and old.get(os.path.basename(outs[i])) == marks[i])]
    if todo:
        for i in todo:
            if os.path.isfile(outs[i]):
                os.remove(outs[i])
        old.update({os.path.basename(outs[i]): marks[i] for i in todo})
        write_json(index, old)
        np.savez(job["data"], **D)
        job["tasks"] = [dict(frame=i, out=os.path.abspath(outs[i]), env=os.path.abspath(envs[i])) for i in todo]
        write_json(os.path.join(folder, name + ".json"), job)
        run_blender("render.py", [os.path.join(folder, name + ".json")], log=os.path.join(folder, name + ".log"))
    return sum(not os.path.isfile(o) for o in outs)
