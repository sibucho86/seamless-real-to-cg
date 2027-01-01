"""The push rod project as somebody left it, but the head of the push rod in the 3D files is not the one that was filmed.

    python make_files.py FOLDER
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "..", "scripts")
sys.path.insert(0, SCRIPTS)
from r2clib import meshio  # noqa: E402

folder, source = sys.argv[1], os.path.join(HERE, "..", "video-and-stl-to-finished-clip", "files")
shutil.copytree(source, folder)
shutil.copyfile(os.path.join(HERE, "project.json"), os.path.join(folder, "project.json"))
f = os.path.join(folder, "parts", "piston.stl")
V, F = meshio.load(f)
head = V[:, 0] > V[:, 0].max() - 12                                       # the plate at its end: lower and wider
mid = (V[head].min(0) + V[head].max(0)) / 2
V[head] = mid + (V[head] - mid) * [1, 1.5, 0.6]
meshio.save_stl(f, V, F)
subprocess.run([sys.executable, os.path.join(SCRIPTS, "r2c.py"), "ingest", "-p", folder], check=True)
