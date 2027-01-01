"""How careless may the picked points be? Matches both practice machines many times, each time with other points, and compares with the truth.

    python tests/points.py [--count 12] [--error 7] [--set demo pump] [--workers N]

For every run, 6 to 10 visible corners of the fixed parts are taken at random and moved by --error pixels (normal distribution).
What must hold: nearly every answer is right, and no wrong answer says [pass]. Run it after every change in fit.py or align.py.
"""
import argparse
import os
import shutil
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SKILL = os.path.join(ROOT, "skills", "seamless-real-to-cg")
PUMP = os.path.join(SKILL, "evals", "video-and-stl-to-finished-clip")
sys.path[:0] = [os.path.join(SKILL, "scripts"), os.path.join(ROOT, "tools")]
import r2clib  # noqa: E402,F401 - before numpy
import pump  # noqa: E402
from r2clib import align, demo, footage, meshio, project  # noqa: E402
from r2clib.raster import Camera, draw  # noqa: E402
from r2clib.util import R2CError, read_json, write_json  # noqa: E402

import numpy as np  # noqa: E402


def machine(name):
    """Shapes, settings, fixed parts, the seconds to match, and the truth of a practice machine."""
    if name == "demo":
        return demo.shapes(), demo.PROJECT, ("base", "cover"), (2.0, 3.0), read_json(os.path.join(SKILL, "assets", "demo", "truth.json"))
    return pump.shapes(), pump.PROJECT, ("frame", "cover"), (1.75, 3.45), read_json(os.path.join(PUMP, "truth.json"))


def create(name, folder):
    if name == "demo":
        demo.create(folder)
    else:
        shutil.copytree(os.path.join(PUMP, "files"), folder)
        parts = {n: dict(p, file="parts/%s.stl" % n) for n, p in pump.PROJECT["parts"].items()}
        write_json(os.path.join(folder, "project.json"), {
            "schema": 1, "video": {"file": "pump.mp4"}, "up": "z", "parts": parts, "axes": pump.PROJECT["axes"], "cut": {"in": 1.5, "out": 3.2}, "cg": {"seconds": 9}})
    footage.say = lambda *a: None
    footage.ingest(os.path.join(folder, "footage.mp4" if name == "demo" else "pump.mp4"), os.path.join(folder, "work"))


def one(job):
    name, folder, seed, error = job
    align.say, align.picture = (lambda *a: None), (lambda *a: None)
    shapes, spec, fixed, at, truth = machine(name)
    rng, proj = np.random.default_rng(seed), project.Project(folder)
    clip = footage.Clip(proj.work)
    k = int(at[seed % 2] * clip.fps)
    cam, angle = Camera.from_json(truth["cameras"][k]), truth["crank"][k]
    pose, meshes = project.Axes(spec["axes"]).poses({"crank": angle}), []
    for i, (n, (V, F)) in enumerate(shapes.items()):
        M = pose.get(spec["parts"][n].get("axis"), np.eye(4))
        meshes.append((V @ M[:3, :3].T + M[:3, 3], F, i))
    z = draw(cam, meshes).z
    X = np.array([o["xyz"] for n in fixed for o in meshio.landmarks(*shapes[n])])
    px, far = cam.project(X)
    x, y = np.round(px).astype(int).T
    seen = (x > 10) & (x < cam.w - 10) & (y > 10) & (y < cam.h - 10)
    seen[seen] = far[seen] < z[y[seen], x[seen]] + 1.5
    X, px, take = X[seen], px[seen], [int(rng.integers(seen.sum()))]
    for _ in range(int(rng.integers(5, 10))):                            # spread over the picture, as a person would do it
        d = np.linalg.norm(px[:, None] - px[take][None], axis=2).min(1)
        take.append(int(rng.choice(np.argsort(-d)[:6])))
    proj.c["align"]["in"] = {"points": [[X[j].tolist()] + (px[j] + rng.normal(0, error, 2)).tolist() for j in take], "angles": {}, "camera": None}
    t = time.time()
    try:
        r = align.solve(proj, clip, "in", k)
    except R2CError as e:
        return name, seed, len(take), np.inf, np.inf, "error", str(e)[:60], time.time() - t
    V = np.concatenate([shapes[n][0] for n in fixed])
    off = float(np.median(np.linalg.norm(Camera.from_json(r["camera"]).project(V)[0] - cam.project(V)[0], axis=1)))
    turn = float((r["angles"]["crank"] - angle + 180) % 360 - 180)
    return name, seed, len(take), off, turn, r["status"], "edge %.0f %%, lens %.1f mm" % (100 * r["on_edge"], r["focal_35mm"]), time.time() - t


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--count", type=int, default=12)
    p.add_argument("--error", type=float, default=7.0)
    p.add_argument("--set", nargs="+", default=["demo", "pump"], choices=["demo", "pump"])
    p.add_argument("--workers", type=int, default=max(1, min(12, (os.cpu_count() or 2) // 2)))
    a = p.parse_args()
    t, top, failed = time.time(), tempfile.mkdtemp(prefix="r2c_points_"), False
    try:
        for name in a.set:
            create(name, os.path.join(top, name))
        with ProcessPoolExecutor(a.workers) as ex:
            done = list(ex.map(one, [(name, os.path.join(top, name), s, a.error) for name in a.set for s in range(a.count)]))
    finally:
        shutil.rmtree(top, ignore_errors=True)
    for name in a.set:
        rows = [r for r in done if r[0] == name]
        good = [r for r in rows if r[3] < 2.5 and abs(r[4]) < 4]
        for r in rows:
            if r not in good or r[5] != "pass":
                print("  %s, run %d, %d points: %.1f px and %.1f deg off  [%s]  %s  (%.0f s)" % r)
        lies = sum(r[5] == "pass" for r in rows if r not in good)
        print("%s: %d of %d right with points %g px off; %d wrong ones say [pass]" % (name, len(good), len(rows), a.error, lies), flush=True)
        failed |= lies > 0 or len(good) < 0.9 * len(rows)
    print("RESULT: %s (%.0f s)" % ("not good enough" if failed else "everything is right", time.time() - t))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
