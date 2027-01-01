# SPDX-License-Identifier: GPL-3.0-or-later
"""glTF, FBX, .blend, USD … -> one triangle mesh (.npz with V and F), in the units of the file."""
import os
import sys

import bpy
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import args, log, reset  # noqa: E402

src, out = args()
ext = os.path.splitext(src)[1].lower()
reset()
if ext == ".blend":
    bpy.ops.wm.open_mainfile(filepath=src, use_scripts=False)
elif ext in (".glb", ".gltf"):
    bpy.ops.import_scene.gltf(filepath=src)
elif ext == ".fbx":
    bpy.ops.import_scene.fbx(filepath=src)
elif ext.startswith(".usd"):
    bpy.ops.wm.usd_import(filepath=src)
elif ext == ".dae" and "collada_import" in dir(bpy.ops.wm):    # gone in 5.0
    bpy.ops.wm.collada_import(filepath=src)
else:
    raise SystemExit("Blender %s cannot read %s files. Save the shape as glTF, OBJ or STL." % (bpy.app.version_string, ext))
V, F, n = [], [], 0
dg = bpy.context.evaluated_depsgraph_get()
for ob in bpy.context.scene.objects:
    if ob.type not in ("MESH", "CURVE", "SURFACE", "FONT") or ob.hide_render:
        continue
    e = ob.evaluated_get(dg)
    me = e.to_mesh()
    if me is None:
        continue
    me.calc_loop_triangles()
    v = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", v)
    f = np.empty(len(me.loop_triangles) * 3, np.int32)
    me.loop_triangles.foreach_get("vertices", f)
    M = np.array(ob.matrix_world)
    V.append(v.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3])
    F.append(f.reshape(-1, 3) + n if np.linalg.det(M[:3, :3]) > 0 else f.reshape(-1, 3)[:, ::-1] + n)
    n += len(v) // 3
    e.to_mesh_clear()
if not F:
    raise SystemExit("No shapes in %s" % src)
np.savez_compressed(out, V=np.concatenate(V).astype(np.float64), F=np.concatenate(F).astype(np.int32))
log("converted", os.path.basename(src), sum(len(x) for x in F), "triangles")
