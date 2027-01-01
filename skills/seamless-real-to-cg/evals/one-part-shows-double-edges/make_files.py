"""The practice project as somebody left it: aligned, but the cover sits differently in the model than in the video.

    python make_files.py FOLDER
"""
import os
import subprocess
import sys

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts")
sys.path.insert(0, SCRIPTS)
from r2clib import demo, meshio, raster  # noqa: E402
from r2clib.util import read_json, write_json  # noqa: E402

import numpy as np  # noqa: E402

folder = sys.argv[1]
c = demo.create(folder)
base = np.array([o["xyz"] for o in meshio.landmarks(*demo.shapes()["base"])])
cut, truth = c["cut"], read_json(os.path.join(demo.ASSETS, "truth.json"))
k = int(round(cut["in"] * truth["fps"])) + int(round(cut["fade"] * truth["fps"])) // 2
points = [p for p in demo.pick_points(truth, k, n=40) if np.linalg.norm(base - p[0], axis=1).min() < 0.05]
c["align"]["in"]["points"] = points[:10]                                 # on the base only, so that they stay true
write_json(os.path.join(folder, "project.json"), c)
f = os.path.join(folder, "parts", "cover.stl")
V, F = meshio.load(f)
m = V.mean(0)
V = (V - m) @ raster.rot_vec(np.radians([0.4, 1.3, -0.3])).T + m + [1.1, 0.0, -0.8]
meshio.save_stl(f, V, F)
for a, want in (("ingest", 0), ("align", 1)):                            # 1: `align` has seen that the cover is off
    good = subprocess.run([sys.executable, os.path.join(SCRIPTS, "r2c.py"), a, "-p", folder]).returncode == want
    if good and a == "align":                                            # and nothing else, and it came to the end
        A = read_json(os.path.join(folder, "work", "align.json"))
        good = list(A["differs"]) == ["cover"] and "track_out" in A
    if not good:
        sys.exit("`r2c.py %s` did not end as expected, so this is not the project that the task is about." % a)
