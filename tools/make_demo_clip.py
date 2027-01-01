"""Make the practice clip (assets/demo/footage.mp4) and its true camera and angles (truth.json).

    python tools/make_demo_clip.py WORKDIR [--set demo|pump] [--samples 96] [--size 960x540]

`--set pump` makes the material of the first eval instead (see pump.py).

It is filmed in Blender with a different table, other lights, print layers, things that are not in the model, hand
shake, motion blur, an unknown tone curve, drifting exposure, noise and video compression - so the skill has to cope
with what real clips have. Users do not need this script; the finished clip ships with the skill.
"""
import argparse
import os
import subprocess
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.join(HERE, "..", "skills", "seamless-real-to-cg")
sys.path.insert(0, os.path.join(SKILL, "scripts"))
from r2clib import demo, exr  # noqa: E402
from r2clib.color import hex_lin, lin_to_srgb  # noqa: E402
from r2clib.project import Axes  # noqa: E402
from r2clib.raster import Camera, rot_vec  # noqa: E402
from r2clib.util import blender, ffmpeg, write_json  # noqa: E402

def crank_angle(t):
    """A hand-turned crank: about 75 degrees a second, never quite even."""
    return 52 + 75 * t + 5.0 * np.sin(1.9 * t + 0.6) + 1.6 * np.sin(5.3 * t)


DEMO = dict(shapes=demo.shapes, project=demo.PROJECT, angle=crank_angle, fps=24, seconds=5.0, lens=32, center=(9.0, 0, 33.0), eye=(66, -172, 84), roll=0.8, seed=7, tick=30,
            table="wood", wall=(0.46, 0.50, 0.50), lamps=[((-210, -230, 420), (0, 0, 20), 90, 2.0e6, (1.0, 0.86, 0.70)), ((520, -260, 260), (0, 0, 40), 320, 1.9e6, (0.74, 0.86, 1.0))],
            things=[("coin", (-62, -38, 0.9)), ("pen", (92, 20, 4))])


def cameras(q, w, h, n, rng):
    f = w * q["lens"] / 36
    c = np.array(q["center"])
    base = Camera.look_at(c + q["eye"], c, [0, 0, 1], f, w, h, roll=q["roll"])
    t = np.arange(n) / q["fps"]

    def wobble(a, freqs):
        return sum(a / q ** 0.8 * np.sin(2 * np.pi * (q * t + rng.random())) for q in freqs)

    out = []
    sh = [wobble(a, (0.35, 0.9, 1.9, 3.7)) for a in (0.0022, 0.0022, 0.0012)]
    mv = [wobble(a, (0.3, 0.7, 1.5)) for a in (0.9, 0.9, 1.1)]
    for k in range(n):
        dR = rot_vec([s[k] for s in sh])
        q = np.array([m[k] for m in mv]) + np.array([1.2, -0.4, -1.5]) * t[k]
        out.append(Camera(f, dR @ base.R, dR @ base.t + q, w, h))
    return out


def main():
    a = argparse.ArgumentParser()
    a.add_argument("work")
    a.add_argument("--set", default="demo", choices=("demo", "pump"))
    a.add_argument("--samples", type=int, default=96)
    a.add_argument("--size", default="960x540")
    a.add_argument("--jobs", type=int, default=2)
    a = a.parse_args()
    w, h = (int(x) for x in a.size.split("x"))
    os.makedirs(a.work, exist_ok=True)
    if a.set == "demo":
        q, dest, name = DEMO, os.path.join(SKILL, "assets", "demo"), "footage.mp4"
    else:
        import pump
        q, dest, name = pump.SET, os.path.join(SKILL, "evals", "video-and-stl-to-finished-clip"), os.path.join("files", "pump.mp4")
    FPS = q["fps"]
    n, rng = int(FPS * q["seconds"]), np.random.default_rng(q["seed"])
    cams = cameras(q, w, h, n, rng)
    ang = q["angle"](np.arange(n) / FPS)
    ax = Axes(q["project"]["axes"])
    parts = q["project"]["parts"]
    sh = q["shapes"]()
    data = dict(size=[w, h], names=list(sh), colors=np.array([hex_lin(parts[k]["color"]) for k in sh]), f=cams[0].f,
                R=np.stack([c.R for c in cams]), t=np.stack([c.t for c in cams]), moving=[k for k in sh if parts[k].get("axis")],
                table=q["table"], wall=q["wall"], lamps=np.array([list(p) + list(at) + [size, watts] + list(c) for p, at, size, watts, c in q["lamps"]], float),
                things=[k for k, _ in q["things"]], places=np.array([p for _, p in q["things"]], float))
    for k, (V, F) in sh.items():
        data["V_" + k], data["F_" + k] = V, F
        if parts[k].get("axis"):
            data["M_" + k] = np.stack([ax.poses({"crank": x})[parts[k]["axis"]] for x in ang])
    np.savez(os.path.join(a.work, "clip.npz"), **data)
    fr = os.path.join(a.work, "frames")
    os.makedirs(fr, exist_ok=True)
    ps = [subprocess.Popen([blender(), "-b", "--factory-startup", "--python-exit-code", "7", "-P", os.path.join(HERE, "demo_clip_blender.py"), "--",
                            os.path.abspath(os.path.join(a.work, "clip.npz")), os.path.abspath(fr), str(j), str(n), str(a.jobs), str(a.samples)],
                           stdout=open(os.path.join(a.work, "log%d.txt" % j), "w"), stderr=subprocess.STDOUT) for j in range(a.jobs)]
    if any(p.wait() for p in ps):
        sys.exit("Blender failed, see %s" % a.work)

    # the "phone": exposure, tone curve, sharpening, noise
    from scipy.ndimage import gaussian_filter
    peak = np.percentile(exr.read(os.path.join(fr, "0000.exr")).max(-1), 98)
    wav = os.path.join(a.work, "sound.wav")
    sound(wav, n / FPS, q["angle"], q["tick"], rng)
    out = os.path.join(dest, name)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    p = subprocess.Popen([ffmpeg(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (w, h), "-r", str(FPS), "-i", "-", "-i", wav,
                          "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-c:v", "libx264", "-preset", "veryslow", "-crf", "19", "-pix_fmt", "yuv420p",
                          "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "aac", "-b:a", "96k", "-map_metadata", "-1",
                          "-movflags", "+faststart", out], stdin=subprocess.PIPE)
    for k in range(n):
        x = exr.read(os.path.join(fr, "%04d.exr" % k)) / peak * 0.80 * (1 + 0.03 * np.sin(1.3 * k / FPS + 0.4))
        v = lin_to_srgb(x)
        v = v + 0.10 * (v - 0.5) * (1 - (2 * np.clip(v, 0, 1) - 1) ** 2) * 1.6              # a mild S-curve, as phones add
        v = v + 0.35 * (v - gaussian_filter(v, (0.9, 0.9, 0)))
        g = rng.normal(0, 1, v.shape[:2] + (1,)) * 0.010 + rng.normal(0, 1, v.shape) * 0.006
        p.stdin.write((np.clip(v + gaussian_filter(g, (0.45, 0.45, 0)), 0, 1) * 255 + 0.5).astype(np.uint8).tobytes())
    p.stdin.close()
    if p.wait():
        sys.exit("ffmpeg failed")
    if a.set != "demo":
        from r2clib import meshio
        os.makedirs(os.path.join(dest, "files", "parts"), exist_ok=True)
        for k, (V, F) in sh.items():
            closed, volume = meshio.check(V, F)
            assert closed and volume > 0, k
            meshio.save_stl(os.path.join(dest, "files", "parts", k + ".stl"), V, F)
    write_json(os.path.join(dest, "truth.json"),
               dict(fps=FPS, size=[w, h], crank=[round(float(x), 4) for x in ang],
                    cameras=[dict(f=round(c.f, 4), R=np.round(c.R, 8).tolist(), t=np.round(c.t, 5).tolist(), w=w, h=h) for c in cams]))
    print(out, os.path.getsize(out), "bytes")


def sound(path, seconds, angle, tick, rng, rate=48000):
    """Room tone, a soft hum that follows the speed, and a tick for every tooth."""
    t = np.arange(int(seconds * rate)) / rate
    a = angle(t)
    x = np.cumsum(rng.normal(0, 1, len(t)))
    x = (x - np.convolve(x, np.ones(2400) / 2400, "same")) * 0.00022
    x += 0.010 * np.sin(2 * np.pi * np.cumsum(70 + np.gradient(a, t) * 0.3) / rate)
    k = np.floor(a / tick)
    for i in np.nonzero(np.diff(k) != 0)[0]:
        m = min(2400, len(x) - i)
        u = np.arange(m) / rate
        x[i:i + m] += 0.10 * np.exp(-u * 260) * np.sin(2 * np.pi * (1900 + 300 * rng.random()) * u)
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


if __name__ == "__main__":
    main()
