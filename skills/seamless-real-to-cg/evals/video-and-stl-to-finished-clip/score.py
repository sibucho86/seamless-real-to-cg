"""Measure a finished project of this case against the true camera, the true crank angle and the true movement.

    python score.py PROJECT

Prints one line per measurement and ends with 0 if all are good. The agent that is tested does not get this file or truth.json.
"""
import glob
import os
import sys
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "..", "scripts")
sys.path[:0] = [SCRIPTS, os.path.join(HERE, "..", "..", "..", "..", "tools")]
import r2clib  # noqa: E402,F401 - before numpy
from r2clib.footage import Clip  # noqa: E402
from r2clib.plan import Plan  # noqa: E402
from r2clib.project import Axes, Project  # noqa: E402
from r2clib.raster import Camera  # noqa: E402
from r2clib.util import R2CError, read_json  # noqa: E402

import numpy as np  # noqa: E402
import pump  # noqa: E402

bad = []


def row(good, text, value):
    print("  [%s] %-52s %s" % ("pass" if good else "FAIL", text, value))
    if not good:
        bad.append(text)


def main(folder):
    p, truth = Project(folder), read_json(os.path.join(HERE, "truth.json"))
    A, shapes = read_json(os.path.join(p.work, "align.json")), pump.shapes()
    right = Axes(pump.PROJECT["axes"])
    fps, start = float(Fraction(read_json(os.path.join(p.work, "info.json"))["work_fps"])), (p.c["video"]["trim"] or [0])[0]
    part = {q.name: i for i, q in enumerate(p.parts)}
    name = {k: next((n for n in part if n == k or os.path.basename(p.c["parts"][n]["file"]).startswith(k)), None) for k in shapes}
    row(all(name.values()), "all five parts are there", ", ".join("%s" % v for v in name.values()))
    if not all(name.values()):
        return 1
    true_pose = lambda k, a: right.poses({"crank": a}).get(pump.PROJECT["parts"][k].get("axis"), np.eye(4))
    for key in ("in", "out"):
        k = int(round((A[key]["frame"] / fps + start) * truth["fps"]))
        cam, real, a = Camera.from_json(A[key]["camera"]), Camera.from_json(truth["cameras"][k]), truth["crank"][k]
        M = p.matrices(A[key]["angles"], {q: np.array(v) for q, v in A[key]["offsets"].items()})
        for what in ("frame", "crank", "piston"):
            V, T = shapes[what][0], true_pose(what, a)
            m = M[part[name[what]]]
            d = np.linalg.norm(cam.project(V @ m[:3, :3].T + m[:3, 3])[0] * (real.w / cam.w) - real.project(V @ T[:3, :3].T + T[:3, 3])[0], axis=1)
            row(np.percentile(d, 95) < 3, "cut %s: %s, distance from where it really is" % (key, what), "%.2f px (95 %%: %.2f)" % (np.median(d), np.percentile(d, 95)))
    # the movement: turn the agent's free axis, find the true crank angle that puts the crank there, compare the other parts
    free = p.axes.free
    turns = len(free) == 1 and p.axes.spec[free[0]]["kind"] == "turn"
    row(turns, "one free axis, and it turns", ", ".join(free) or "none")
    worst = {k: 0.0 for k in shapes}
    grid = np.arange(0, 360, 2.0)
    for x in np.arange(0, 360, 30.0) if turns else []:
        M = p.matrices({free[0]: x})
        at = lambda k, T: shapes[k][0] @ T[:3, :3].T + T[:3, 3]
        C = at("crank", M[part[name["crank"]]])
        e = [np.abs(at("crank", true_pose("crank", a)) - C).max() for a in grid]
        a = grid[int(np.argmin(e))]
        fine = np.arange(a - 2, a + 2.01, 0.05)
        a = fine[int(np.argmin([np.abs(at("crank", true_pose("crank", b)) - C).max() for b in fine]))]
        for k in shapes:
            worst[k] = max(worst[k], float(np.linalg.norm(at(k, true_pose(k, a)) - at(k, M[part[name[k]]]), axis=1).max()))
    for k, v in worst.items():
        row(turns and v < 0.5, "over a whole turn: %s, largest error" % k, "%.2f (units of the files)" % v if turns else "not measured")
    films = [f for f in glob.glob(os.path.join(p.dir, "out", "*.mp4")) if "_small" not in f]
    row(bool(films), "a video in out/", ", ".join(os.path.basename(f) for f in films) or "none")
    f = os.path.join(p.dir, "out", "report.json")
    report = read_json(f) if os.path.isfile(f) else {"items": [], "video": None}
    lost = [q["name"] for q in report["items"] if q["status"] == "fail"]
    row(bool(report["items"]) and not lost, "the checks of the finished video", "; ".join(lost) or ("none failed" if report["items"] else "not made"))
    film = next((q for q in films if os.path.basename(q) == report["video"]), None)
    row(bool(film) and os.path.getmtime(f) > os.path.getmtime(film) - 2, "the checks belong to this video in out/", "%s" % report["video"])
    try:                                                                # what is really to be seen, whatever it was done with
        pl, i = Plan(p, Clip(p.work), quiet=True), part[name["cover"]]
        V = p.parts[i].V[p.parts[i].F]                                  # by surface, not by corners: screw heads have many of those
        size, mid = np.linalg.norm(np.cross(V[:, 1] - V[:, 0], V[:, 2] - V[:, 0]), axis=1), V.mean(1)
        cut = np.array([size[(mid @ M[i, :3, :3].T + M[i, :3, 3]) @ pl.cut_dir[i] < c].sum() for M, c in zip(pl.M, pl.cut[:, i])]) / size.sum()
        away = (pl.ghost[:, i] > 0.5) | (cut > 0.2) | (np.linalg.norm(pl.shift[:, i], axis=1) > 0.25 * p.size)
        row(away.sum() / pl.fps >= 3, "the cover is out of the way for 3 seconds or more", "%.1f s" % (away.sum() / pl.fps))
    except R2CError as e:
        row(False, "the cover is out of the way for 3 seconds or more", str(e))
    print("\nRESULT: %s" % ("%d not good: %s" % (len(bad), "; ".join(bad)) if bad else "everything is right"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
