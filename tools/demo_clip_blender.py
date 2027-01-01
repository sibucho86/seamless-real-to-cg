# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs inside Blender: films the practice mechanism as if with a hand-held phone. Called by make_demo_clip.py."""
import math
import os
import sys

import bpy
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "seamless-real-to-cg", "scripts", "blender"))
from common import Nodes, add_camera, args, cycles, log, material, matrix, mesh_object, render_to, reset, set_camera  # noqa: E402

src, out, first, last, step, samples = args()
d = np.load(src, allow_pickle=False)
s = reset()
w, h = [int(x) for x in d["size"]]
log("device", cycles(s, w, h, int(samples), threshold=0.01))
bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"


def plastic(name, color, rough, grain):
    """3D-printed look: fine layers and a little unevenness. The skill does not know about these."""
    m, n = material(name)
    o = n("ShaderNodeTexCoord").outputs["Object"]
    z = n("ShaderNodeSeparateXYZ", {0: o}).outputs[1 if name in ("cover", "gear", "pinion", "pointer") else 2]
    wave = n.math("SINE", n.math("MULTIPLY", z, 2 * math.pi / 0.3))
    noise = n("ShaderNodeTexNoise", {"Vector": o, "Scale": 0.35, "Detail": 4.0}).outputs[0]
    b = n("ShaderNodeBump", {"Height": n.math("ADD", n.math("MULTIPLY", wave, 0.012), n.math("MULTIPLY", noise, 0.05)), "Distance": 1.0, "Strength": grain,
                             "Normal": n("ShaderNodeBevel", {"Radius": 0.5}, samples=6).outputs[0]})
    c = n.mix(n.math("MULTIPLY", noise, 0.18), color, tuple(0.6 * x for x in color))
    n.out(n("ShaderNodeBsdfPrincipled", {"Base Color": c, "Roughness": rough, "Normal": b.outputs[0]}))
    return m


obs = {}
for k, col in zip(d["names"], d["colors"]):
    obs[str(k)] = mesh_object(str(k), d["V_" + str(k)], d["F_" + str(k)], plastic(str(k), tuple(float(x) for x in col), 0.38, 0.6))

# a table, a wall, and two things that are not in the 3D model
m, n = material("table")
o = n("ShaderNodeTexCoord").outputs["Object"]
p = n("ShaderNodeMapping", {"Vector": o, "Scale": (0.022, 0.26, 0.1), "Rotation": (0, 0, 0.35)})
g = n("ShaderNodeTexNoise", {"Vector": p, "Scale": 1.0, "Detail": 7.0, "Roughness": 0.62, "Distortion": 1.2}).outputs[0]
q = n("ShaderNodeTexWave", {"Vector": p, "Scale": 0.55, "Distortion": 9.0, "Detail": 3.0}).outputs[1]
f = n.math("ADD", n.math("MULTIPLY", g, 0.7), n.math("MULTIPLY", q, 0.3))
ramp = n("ShaderNodeValToRGB", {0: f})
ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[1].position = 0.30, 0.72
ramp.color_ramp.elements[0].color, ramp.color_ramp.elements[1].color = (0.20, 0.115, 0.06, 1), (0.50, 0.33, 0.19, 1)
if str(d["table"]) == "wood":
    n.out(n("ShaderNodeBsdfPrincipled", {"Base Color": ramp.outputs[0], "Roughness": 0.5, "Normal": n("ShaderNodeBump", {"Height": f, "Strength": 0.15, "Distance": 0.4}).outputs[0]}))
else:                                                       # a woven cloth
    x = n("ShaderNodeSeparateXYZ", {0: o})
    w1, w2 = (n.math("SINE", n.math("MULTIPLY", x.outputs[i], 2 * math.pi / 1.6)) for i in (0, 1))
    g = n.math("ADD", n.math("MULTIPLY", n.math("MULTIPLY", w1, w2), 0.5), n("ShaderNodeTexNoise", {"Vector": o, "Scale": 0.09, "Detail": 5.0}).outputs[0])
    n.out(n("ShaderNodeBsdfPrincipled", {"Base Color": n.mix(g, (0.10, 0.13, 0.17), (0.24, 0.28, 0.33)), "Roughness": 0.95}))
S = 700.0
mesh_object("table", [[-S, -S, 0], [S, -S, 0], [S, 230, 0], [-S, 230, 0]], [[0, 1, 2], [0, 2, 3]], m)
m, n = material("wall")
n.out(n("ShaderNodeBsdfPrincipled", {"Base Color": tuple(float(x) for x in d["wall"]), "Roughness": 0.9}))
mesh_object("wall", [[-S, 230, 0], [S, 230, 0], [S, 230, 900], [-S, 230, 900]], [[0, 1, 2], [0, 2, 3]], m)
at = {str(k): tuple(float(x) for x in p) for k, p in zip(d["things"], d["places"])}
m, n = material("coin")
n.out(n("ShaderNodeBsdfPrincipled", {"Base Color": (0.80, 0.56, 0.30), "Roughness": 0.3, "Metallic": 1.0}))
bpy.ops.mesh.primitive_cylinder_add(vertices=96, radius=11, depth=1.8, location=at["coin"])
bpy.context.object.data.materials.append(m)
m, n = material("pen")
n.out(n("ShaderNodeBsdfPrincipled", {"Base Color": (0.03, 0.05, 0.20), "Roughness": 0.25}))
bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=4, depth=120, location=at["pen"], rotation=(math.pi / 2, 0, 0.5))
bpy.context.object.data.materials.append(m)


def area(name, pos, target, size, watts, color):
    la = bpy.data.lights.new(name, "AREA")
    la.size, la.energy, la.color = size, watts, color
    ob = bpy.data.objects.new(name, la)
    s.collection.objects.link(ob)
    v = np.array(pos, float) - target
    v /= np.linalg.norm(v)
    x = np.cross([0, 0, 1.0], v)
    x /= np.linalg.norm(x)
    M = np.eye(4)
    M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = x, np.cross(v, x), v, pos
    ob.matrix_world = matrix(M)


for k, q in enumerate(d["lamps"].tolist()):
    area("lamp%d" % k, q[:3], q[3:6], q[6], q[7], q[8:11])
wd = bpy.data.worlds.new("world")
s.world = wd
wd.use_nodes = True
n = Nodes(wd.node_tree)
n.out(n("ShaderNodeBackground", {"Color": (0.9, 0.95, 1.0), "Strength": 0.25}), "ShaderNodeOutputWorld")

cam = add_camera(s, 150)
N = len(d["R"])
for o in [cam] + list(obs.values()):
    o.rotation_mode = "QUATERNION"
moving = [str(k) for k in d["moving"]]
prev = {}
for k in range(-1, N + 1):
    j = min(max(k, 0), N - 1)
    set_camera(cam, float(d["f"]), d["R"][j], d["t"][j], w, h)
    for o, M in [(cam, None)] + [(obs[x], d["M_" + x][j]) for x in moving]:
        if M is not None:
            o.matrix_world = matrix(M)
        q = o.matrix_world.to_quaternion()
        if o.name in prev and prev[o.name].dot(q) < 0:
            q.negate()
        prev[o.name] = q.copy()
        o.location, o.rotation_quaternion = o.matrix_world.to_translation(), q
        o.keyframe_insert("location", frame=k)
        o.keyframe_insert("rotation_quaternion", frame=k)
s.render.use_motion_blur, s.render.motion_blur_shutter = True, 0.35
for k in range(int(first), min(int(last), N), int(step)):
    p = os.path.join(out, "%04d.exr" % k)
    if not os.path.isfile(p):
        s.frame_set(k)
        render_to(s, p)
        log("frame", k)
