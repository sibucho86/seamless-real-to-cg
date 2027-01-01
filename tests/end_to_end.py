"""The whole way on this computer, with the practice material: demo, parts, frames, align, preview, build, checks.

    python tests/end_to_end.py WORKDIR [--device cpu] [--size 0.5] [--samples 8]

The practice clip was made with a known camera and known angles, so the alignment can be compared with the truth.
The build is stopped once on purpose and has to go on where it stopped. Ends with exit code 0 if everything is right.
A few minutes with a graphics card, about 10-20 without. WORKDIR must not contain a practice project yet.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "skills", "seamless-real-to-cg", "scripts")
sys.path.insert(0, SCRIPTS)
import r2clib  # noqa: E402,F401 - before numpy
from r2clib import demo, differ, footage, meshio, project, raster, util  # noqa: E402

import numpy as np  # noqa: E402

bad = []
sys.stdout.reconfigure(encoding="utf-8", errors="replace")               # like r2c.py, which writes to the same place


def check(good, text):
    print("  [%s] %s" % ("pass" if good else "FAIL", text), flush=True)
    if not good:
        bad.append(text)


def r2c(*args, code=0):
    print("\n$ r2c.py " + " ".join(args), flush=True)
    t = time.time()
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "r2c.py")] + list(args), env=util.environment())
    check(r.returncode == code, "r2c.py %s ends with %d (%.0f s)" % (args[0], r.returncode, time.time() - t))
    if r.returncode != code:
        sys.exit("stopped")


def off(points, a, b):
    """How far apart two cameras see the machine: median and largest distance in pixels."""
    d = np.linalg.norm(a.project(points)[0] - b.project(points)[0], axis=1)
    return np.median(d), d.max()


def alignment(folder):
    truth, p = util.read_json(os.path.join(demo.ASSETS, "truth.json")), project.Project(folder)
    A, X = util.read_json(os.path.join(p.work, "align.json")), np.concatenate([q.V for q in p.parts])
    cycle = p.axes.period("crank")                                       # three turns: then the gear is back, too
    near = lambda v: (np.asarray(v) + cycle / 2) % cycle - cycle / 2
    for key in ("in", "out"):
        k, cam = A[key]["frame"], raster.Camera.from_json(A[key]["camera"])
        true = raster.Camera.from_json(truth["cameras"][k])
        med, most = off(X, cam, true)
        turn = np.degrees(np.arccos(np.clip((np.trace(cam.R @ true.R.T) - 1) / 2, -1, 1)))
        d = float(near(A[key]["angles"]["crank"] - truth["crank"][k]))
        check(med < 0.5 and most < 1.5, "%s: the machine sits %.2f px off (median), %.2f px at most" % (key, med, most))
        check(abs(cam.f / true.f - 1) < 0.02 and turn < 0.3, "%s: lens %+.1f %%, camera turned by %.2f deg" % (key, 100 * (cam.f / true.f - 1), turn))
        check(abs(d) < 1.0, "%s: crank %+.2f deg, in the right turn of three" % (key, d))
        t = A["track_" + key]
        e = [off(X, raster.Camera.from_json(c), raster.Camera.from_json(truth["cameras"][f]))[0] for c, f in zip(t["cameras"], t["frames"])]
        a = np.abs(near(np.array(t["angles"]["crank"]) - [truth["crank"][f] for f in t["frames"]]))
        check(max(e) < 0.5 and a.max() < 1.5, "%s: %d frames followed, %.2f px and %.2f deg off at worst" % (key, len(e), max(e), a.max()))


def another_model(folder, good):
    """The same footage with a model that is not what was filmed: a smaller cover, and a gear that turns the wrong way."""
    shutil.copytree(good, folder, ignore=shutil.ignore_patterns("align*", "preview*", "cg*", "out"))
    f = os.path.join(folder, "project.json")
    c = util.read_json(f)
    V, F = meshio.load(os.path.join(folder, c["parts"]["cover"]["file"]))
    mid = (V.min(0) + V.max(0)) / 2
    meshio.save_stl(os.path.join(folder, c["parts"]["cover"]["file"]), mid + (V - mid) * 0.88, F)
    c["axes"]["output"]["ratio"] = "12/36"
    util.write_json(f, c)
    r2c("align", "-p", folder, code=1)
    bad_ones = util.read_json(os.path.join(folder, "work", "align.json"))["differs"]
    check({"cover", "pointer"} <= set(bad_ones) <= {"cover", "pointer", "gear"}, "names the parts that are not what was filmed: %s" % ", ".join(sorted(bad_ones)))
    text = differ.why(project.Project(folder), "pointer", bad_ones["pointer"]) if "pointer" in bad_ones else ""
    check("about -0.3" in text, "measures the ratio in the footage: %s" % text)
    check(os.path.isfile(os.path.join(folder, "work", "align_parts.png")), "draws them")
    r2c("preview", "-p", folder, "--at", "1", code=2)
    c["align"]["accept"] = sorted(bad_ones)
    util.write_json(f, c)
    r2c("preview", "-p", folder, "--at", "1")


def pictures(path, js, w, h):
    """Some frames of a video, grey."""
    vf = "select='%s',scale=%d:%d,format=gray,tile=1x%d" % ("+".join("eq(n,%d)" % j for j in js), w, h, len(js))
    r = subprocess.run([util.ffmpeg(), "-v", "error", "-i", path, "-vf", vf, "-frames:v", "1", "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
    return np.frombuffer(r.stdout, np.uint8).reshape(len(js), h, w).astype(float)


def results(folder):
    p = project.Project(folder)
    clip, c = footage.Clip(p.work), p.c
    fps, n0 = float(clip.fps), clip.frame_at(c["cut"]["in"])
    seen = {}
    for name, text in (("demo.mp4", True), ("demo_small.mp4", True), ("demo_no_text.mp4", False), ("demo_no_text_small.mp4", False)):
        d = footage.probe(os.path.join(p.out, name))
        v, a = (next((s for s in d["streams"] if s["codec_type"] == k), {}) for k in ("video", "audio"))
        want = clip.n - (clip.frame_at(c["cut"]["out"]) - n0) + round(c["cg"]["seconds"] * fps) - round(c["cut"]["fade"] * fps)
        check((v["width"], v["height"]) == (clip.w, clip.h) and int(v["nb_frames"]) == want, "%s: %s x %s, %s frames" % (name, v["width"], v["height"], v["nb_frames"]))
        check(abs(float(a.get("duration", 0)) - want / fps) < 0.1, "%s: %s s of sound" % (name, a.get("duration")))
        e = c["cg"]["captions"][0]
        seen[name] = pictures(os.path.join(p.out, name), [n0 // 2, n0 + round((e["from"] + e["to"]) / 2 * fps)], clip.w // 2, clip.h // 2)
    for end in ("", "_small"):
        d = np.abs(seen["demo%s.mp4" % end] - seen["demo_no_text%s.mp4" % end])
        check(d[0].mean() < 1 and d[1][-d.shape[1] // 5:].max() > 60, "demo_no_text%s.mp4 is the same without the caption" % end)


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("work")
    a.add_argument("--device", default="auto")
    a.add_argument("--size", type=float, default=0.5)
    a.add_argument("--samples", type=int, default=8)
    a = a.parse_args()
    p = os.path.join(a.work, "demo")
    print("Python %s, numpy %s, %s" % (sys.version.split()[0], np.__version__, sys.platform))
    r2c("demo", "-p", p)
    r2c("parts", "-p", p, "--view", "30", "20", "--names")
    r2c("frames", "-p", p)
    r2c("frames", "-p", p, "--at", "in")
    r2c("align", "-p", p)
    alignment(p)
    another_model(os.path.join(a.work, "another"), p)
    r2c("preview", "-p", p)
    f = os.path.join(p, "project.json")
    c = util.read_json(f)
    c.setdefault("look", {}).update(size=a.size, samples=a.samples)
    c.setdefault("output", {}).update(no_text_version=True)
    util.write_json(f, c)
    r2c("build", "-p", p, "--device", a.device, "--minutes", "0.01", code=3)         # stops after the first picture ...
    cg = os.path.join(p, "work", "cg")
    first = {x: os.path.getmtime(os.path.join(cg, x)) for x in os.listdir(cg) if x.endswith(".exr")}
    r2c("build", "-p", p, "--device", a.device)                                       # ... and goes on
    check(first and all(os.path.getmtime(os.path.join(cg, x)) == t for x, t in first.items()), "%d finished pictures were not drawn again" % len(first))
    for q in util.read_json(os.path.join(p, "out", "report.json"))["items"]:
        check(q["status"] != "fail", "%s: %s" % (q["name"], q["value"]))
    results(p)
    print("\nRESULT: " + ("%d of the checks failed: %s" % (len(bad), "; ".join(bad)) if bad else "everything is right"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
