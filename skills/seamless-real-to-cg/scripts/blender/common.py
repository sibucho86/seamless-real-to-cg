# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared helpers for the scripts that run inside Blender (4.1 or newer).

Only long-lived parts of the Python API are used: values are set directly for every frame, so neither
animation curves nor the compositor (both changed in Blender 5.0) are needed.
"""
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Matrix


def args():
    return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def log(*a):
    print("R2C", *a, flush=True)


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


GPU_ORDER = ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI")


def pick_device(want="auto"):
    """Use the first graphics card Cycles can work with; otherwise the processor. Returns its name."""
    if want.lower() == "cpu":
        return "CPU"
    try:
        p = bpy.context.preferences.addons["cycles"].preferences
    except KeyError:
        return "CPU"
    for kind in ([want.upper()] if want.lower() != "auto" else GPU_ORDER):
        try:
            p.compute_device_type = kind
        except TypeError:                                  # this build does not know it
            continue
        try:
            p.refresh_devices()
        except AttributeError:
            p.get_devices()
        found = [d for d in p.devices if d.type == kind]
        if found:
            for d in p.devices:
                d.use = d.type == kind
            return "%s (%s)" % (kind, ", ".join(d.name for d in found))
    return "CPU"


def cycles(scene, w, h, samples=64, device="auto", denoise=True, threshold=0.02):
    scene.render.engine = "CYCLES"
    name = pick_device(device)
    c = scene.cycles
    c.device = "CPU" if name == "CPU" else "GPU"
    c.samples, c.use_adaptive_sampling, c.adaptive_threshold = int(samples), True, threshold
    c.use_denoising = bool(denoise)
    if denoise:
        for k, v in (("denoiser", "OPENIMAGEDENOISE"), ("denoising_input_passes", "RGB_ALBEDO_NORMAL"),
                     ("denoising_prefilter", "ACCURATE"), ("denoising_use_gpu", name != "CPU")):
            try:
                setattr(c, k, v)
            except (AttributeError, TypeError):
                pass
    c.max_bounces, c.diffuse_bounces, c.glossy_bounces, c.transparent_max_bounces = 6, 4, 3, 64
    c.caustics_reflective = c.caustics_refractive = False
    c.sample_clamp_indirect = 8
    c.seed = 0
    r = scene.render
    r.resolution_x, r.resolution_y, r.resolution_percentage = int(w), int(h), 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1
    r.use_persistent_data, r.film_transparent = True, False
    i = r.image_settings
    if hasattr(i, "media_type"):
        i.media_type = "IMAGE"
    i.file_format, i.color_mode, i.color_depth, i.exr_codec = "OPEN_EXR", "RGB", "16", "ZIP"
    return name


def mesh_object(name, V, F, material=None, angle=32.0):
    me = bpy.data.meshes.new(name)
    me.from_pydata(np.asarray(V, float).tolist(), [], np.asarray(F, int).tolist())
    me.shade_smooth()
    me.set_sharp_from_angle(angle=math.radians(angle))
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    if material:
        me.materials.append(material)
    return ob


def matrix(M):
    return Matrix([[float(x) for x in r] for r in M])


def add_camera(scene, size):
    cd = bpy.data.cameras.new("camera")
    ob = bpy.data.objects.new("camera", cd)
    scene.collection.objects.link(ob)
    scene.camera = ob
    cd.sensor_fit, cd.sensor_width = "HORIZONTAL", 36.0
    cd.clip_start, cd.clip_end = size * 0.01, size * 400
    return ob


def set_camera(ob, f, R, t, w, h, cx=None, cy=None):
    """R, t: world -> camera with x right, y down, z forward; f, cx, cy in pixels; pixel centres on whole numbers."""
    R, t = np.asarray(R, float), np.asarray(t, float)
    M = np.eye(4)
    M[:3, :3] = R.T @ np.diag([1.0, -1.0, -1.0])
    M[:3, 3] = -R.T @ t
    ob.matrix_world = matrix(M)
    d = ob.data
    d.lens = f / w * d.sensor_width
    d.shift_x = 0.0 if cx is None else ((w - 1) / 2 - cx) / w
    d.shift_y = 0.0 if cy is None else (cy - (h - 1) / 2) / w


class Nodes:
    """Short way to write node trees: n("ShaderNodeMath", {0: a, 1: b}, operation="ADD")."""

    def __init__(self, tree):
        self.t = tree
        tree.nodes.clear()

    def put(self, sock, v):
        if isinstance(v, bpy.types.NodeSocket):
            self.t.links.new(v, sock)
        elif isinstance(v, bpy.types.Node):
            self.t.links.new(v.outputs[0], sock)
        else:
            if sock.type == "RGBA" and hasattr(v, "__len__") and len(v) == 3:
                v = (*v, 1.0)
            sock.default_value = v

    def __call__(self, kind, inputs=None, **props):
        n = self.t.nodes.new(kind)
        for k, v in props.items():
            setattr(n, k, v)
        for k, v in (inputs or {}).items():
            if isinstance(k, int) or k in n.inputs:
                self.put(n.inputs[k], v)
        return n

    def math(self, op, a, b=None, c=None):
        n = self("ShaderNodeMath", operation=op)
        for i, v in enumerate((a, b, c)):
            if v is not None:
                self.put(n.inputs[i], v)
        return n.outputs[0]

    def vec(self, op, a, b=None):
        n = self("ShaderNodeVectorMath", operation=op)
        self.put(n.inputs[0], a)
        if b is not None:
            self.put(n.inputs[1], b)
        return n.outputs["Value"] if op in ("DOT_PRODUCT", "LENGTH", "DISTANCE") else n.outputs[0]

    def mix(self, f, a, b):
        n = self("ShaderNodeMix", data_type="RGBA")
        for i, v in ((0, f), (6, a), (7, b)):
            self.put(n.inputs[i], v)
        return n.outputs[2]

    def shade(self, f, a, b):
        n = self("ShaderNodeMixShader")
        for i, v in enumerate((f, a, b)):
            self.put(n.inputs[i], v)
        return n.outputs[0]

    def value(self, name, v=0.0):
        """A named number that the frame loop changes."""
        n = self("ShaderNodeValue", name=name, label=name)
        n.outputs[0].default_value = v
        return n.outputs[0]

    def out(self, shader, kind="ShaderNodeOutputMaterial"):
        n = self(kind)
        self.put(n.inputs[0], shader)


def material(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    return m, Nodes(m.node_tree)


def render_to(scene, path):
    """Write one picture. The file appears under its final name only when it is complete."""
    tmp = path[:-4] + ".part.exr"
    scene.render.filepath = tmp
    bpy.ops.render.render(write_still=True)
    if not os.path.isfile(tmp):
        raise RuntimeError("Blender did not write %s" % tmp)
    os.replace(tmp, path)
