# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw the pictures described in a job file (written by r2clib/cg.py). Used for matching the light and for the final frames.

blender -b --factory-startup -P render.py -- job.json
"""
import json
import os
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import Nodes, add_camera, args, cycles, log, material, matrix, mesh_object, render_to, reset, set_camera  # noqa: E402


def part_material(p):
    """Plastic, metal …; can be tinted, made transparent, and cut open by a plane that stands still in space."""
    m, n = material(p["name"])
    base = n.mix(n.value("tint"), p["color"], n("ShaderNodeRGB", name="tint_color"))
    b = n("ShaderNodeBsdfPrincipled", {"Base Color": base, "Roughness": p["rough"], "Metallic": p["metal"]})
    for k in ("Specular IOR Level", "Specular"):
        if k in b.inputs:
            b.inputs[k].default_value = 0.4
            break
    geo = n("ShaderNodeNewGeometry")
    cut_dir = n("ShaderNodeCombineXYZ", {0: p["cut_dir"][0], 1: p["cut_dir"][1], 2: p["cut_dir"][2]})
    gone = n.math("LESS_THAN", n.vec("DOT_PRODUCT", geo.outputs["Position"], cut_dir), n.value("cut", -1e9))
    face = n("ShaderNodeEmission", {"Color": p["cut_color"], "Strength": 1.0})
    sh = n.shade(n.math("MULTIPLY", geo.outputs["Backfacing"], n.value("capped")), b, face)      # the inside, seen through the cut, looks solid
    facing = n("ShaderNodeLayerWeight", {"Blend": 0.5}).outputs["Facing"]
    glass = n.math("MULTIPLY", n.value("ghost"), n.math("SUBTRACT", 1.0, n.math("MULTIPLY", n.math("MULTIPLY", facing, facing), 0.35)))
    n.out(n.shade(n.math("MAXIMUM", glass, gone), sh, n("ShaderNodeBsdfTransparent")))
    return m


def table_material(job):
    """Table near the machine; further away it turns into the plain backdrop (for the camera only)."""
    m, n = material("table")
    b = n("ShaderNodeBsdfPrincipled", {"Base Color": job["table"]["color"], "Roughness": 0.75})
    for k in ("Specular IOR Level", "Specular"):
        if k in b.inputs:
            b.inputs[k].default_value = 0.15
            break
    pos = n("ShaderNodeNewGeometry").outputs["Position"]
    r = n.vec("LENGTH", n.vec("MULTIPLY", pos, (1.0, 1.0, 0.0)))
    f = n("ShaderNodeMapRange", {0: r, 1: job["table"]["r0"], 2: job["table"]["r1"], 3: 0.0, 4: 1.0}, interpolation_type="SMOOTHSTEP").outputs[0]
    cam = n("ShaderNodeLightPath").outputs["Is Camera Ray"]
    n.out(n.shade(n.math("MULTIPLY", f, cam), b, n("ShaderNodeEmission", {"Color": job["backdrop"]})))
    return m


def world(scene, job):
    w = bpy.data.worlds.new("world")
    scene.world = w
    w.use_nodes = True
    n = Nodes(w.node_tree)
    tex = n("ShaderNodeTexEnvironment", interpolation="Linear")
    room = n("ShaderNodeBackground", {"Color": tex.outputs[0], "Strength": 1.0})
    wall = n("ShaderNodeBackground", {"Color": job["backdrop"], "Strength": 1.0})
    n.out(n.shade(n("ShaderNodeLightPath").outputs["Is Camera Ray"], room, wall), "ShaderNodeOutputWorld")
    return tex


def image(path, cache={}):
    if path not in cache:
        im = bpy.data.images.load(os.path.abspath(path))
        for s in ("Linear Rec.709", "Linear"):
            try:
                im.colorspace_settings.name = s
                break
            except TypeError:
                continue
        cache[path] = im
    return cache[path]


def main():
    job = json.load(open(args()[0], encoding="utf-8"))
    D = np.load(job["data"], allow_pickle=False)
    scene = reset()
    name = cycles(scene, job["w"], job["h"], job["samples"], job["device"], job["denoise"])
    log("drawing with", name)
    obs, mats = [], []
    for i, p in enumerate(job["parts"]):
        mats.append(part_material(p))
        obs.append(mesh_object(p["name"], D["V%d" % i], D["F%d" % i], mats[-1]))
    if job["table"]:
        s, z = job["table"]["r1"] * 12, job["table"]["z"]
        mesh_object("table", [[-s, -s, z], [s, -s, z], [s, s, z], [-s, s, z]], [[0, 1, 2], [0, 2, 3]], table_material(job))
    tex, cam = world(scene, job), add_camera(scene, 10.0)
    t0, said, last = time.time(), 0.0, {}
    for k, t in enumerate(job["tasks"]):
        f = t["frame"]
        if last.get("env") != t["env"]:
            tex.image = image(t["env"])
            last["env"] = t["env"]
        set_camera(cam, *D["cam"][f][:1], D["R"][f], D["t"][f], job["w"], job["h"], D["cam"][f][1], D["cam"][f][2])
        for i, (ob, m) in enumerate(zip(obs, mats)):
            ob.matrix_world = matrix(D["M"][f, i])
            ob.hide_render = bool(D["hide"][f, i])
            v = m.node_tree.nodes
            v["ghost"].outputs[0].default_value = float(D["ghost"][f, i])
            v["tint"].outputs[0].default_value = float(D["tint"][f, i, 3])
            v["tint_color"].outputs[0].default_value = (*[float(x) for x in D["tint"][f, i, :3]], 1.0)
            c = float(D["cut"][f, i])
            v["cut"].outputs[0].default_value = c
            v["capped"].outputs[0].default_value = float(job["parts"][i]["closed"] and c > -1e8)
            if "S%d" % i in D:                                # a part that changes its shape
                S, u = D["S%d" % i], float(D["U%d" % i][f])
                a = int(u) % len(S)
                X = S[a] * (1 - (u - int(u))) + S[(a + 1) % len(S)] * (u - int(u))
                ob.data.vertices.foreach_set("co", X.astype(np.float32).ravel())
                ob.data.update()
        bpy.context.view_layer.update()
        render_to(scene, t["out"])
        now = time.time() - t0
        if job.get("talk") and (k in (0, 4) or now - said > job["talk"] or k + 1 == len(job["tasks"])):
            said, each = now, now / (k + 1)
            left = each * (len(job["tasks"]) - k - 1)
            log("picture %d of %d, %.1f s each%s" % (k + 1, len(job["tasks"]), each, "" if not left else ", about %.0f min left" % (left / 60) if left > 90 else ", about %.0f s left" % left))
        if job.get("seconds") and now > job["seconds"] and k + 1 < len(job["tasks"]):
            log("stopped after %d pictures because the time is up" % (k + 1))
            break


main()
