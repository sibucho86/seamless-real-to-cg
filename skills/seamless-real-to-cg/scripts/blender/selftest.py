# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw one small picture, to see that Blender, Cycles and the graphics card work, and how fast. Used by `r2c.py doctor`."""
import os
import sys
import time

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import Nodes, add_camera, args, cycles, log, material, render_to, reset, set_camera  # noqa: E402

out, device = args()
s = reset()
log("device", cycles(s, 480, 270, 128, device))             # the same settings as the real pictures, at a sixteenth of the size
for name, color, add in (("figure", (0.6, 0.3, 0.1), lambda: bpy.ops.mesh.primitive_monkey_add(size=2)),
                         ("table", (0.3, 0.45, 0.5), lambda: bpy.ops.mesh.primitive_plane_add(size=60, location=(0, 0, -1)))):
    m, n = material(name)
    n.out(n("ShaderNodeBsdfPrincipled", {"Base Color": color, "Roughness": 0.4}))
    add()
    bpy.context.object.data.materials.append(m)
w = bpy.data.worlds.new("w")
s.world = w
w.use_nodes = True
n = Nodes(w.node_tree)
side = n("ShaderNodeSeparateXYZ", {0: n("ShaderNodeTexCoord").outputs["Generated"]})      # light from one side, as from a window
n.out(n("ShaderNodeBackground", {"Color": (0.9, 0.95, 1.0), "Strength": n("ShaderNodeMapRange", {0: side.outputs[0], 1: 0.5, 2: 0.9, 3: 0.3, 4: 6.0}).outputs[0]}), "ShaderNodeOutputWorld")
c = add_camera(s, 2)
set_camera(c, 420, [[1, 0, 0], [0, -0.342, -0.940], [0, 0.940, -0.342]], [0, 0, 5], 480, 270)
for k in range(2):                                          # the first picture includes the start-up of the card
    t = time.time()
    render_to(s, out)
    log("seconds", round(time.time() - t, 2))
