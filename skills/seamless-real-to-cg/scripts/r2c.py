#!/usr/bin/env python3
"""seamless-real-to-cg: turn a real video of a machine into CG at the same camera angle, explain the inside, and come back.

Every command prints what it did, and ends with a line `NEXT: …`. Start with `python r2c.py doctor`.
"""
import argparse
import glob
import os
import re
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import r2clib  # noqa: E402,F401 - before numpy, see there
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def need_packages():
    miss = []
    for m, n in (("numpy", "numpy"), ("scipy", "scipy"), ("PIL", "Pillow")):
        try:
            __import__(m)
        except ImportError:
            miss.append(n)
    if miss:
        print("These Python packages are missing: %s" % ", ".join(miss))
        print("NEXT: run `%s -m pip install %s`, then `r2c.py doctor`." % (os.path.basename(sys.executable), " ".join(miss)))
        sys.exit(2)


def _split(files, folder, force):
    """Every separate solid becomes a file of its own in parts/."""
    from r2clib import meshio
    from r2clib.util import R2CError, say
    out = []
    for x in files:
        got = meshio.split(*meshio.load(x, folder))
        stem = os.path.splitext(os.path.basename(x))[0]
        if len(got) == 1:
            out.append(x)
            continue
        if len(got) > 300:
            raise R2CError("%s falls apart into %d pieces, so its surfaces are not joined." % (os.path.basename(x), len(got)), "Export each part as its own file, or repair the mesh first.")
        new = [os.path.join(folder, "%s_%d.stl" % (stem, k)) for k in range(1, len(got) + 1)]
        there = [f for f in new if os.path.exists(f)]
        if there and not force:
            raise R2CError("%s exists already." % there[0], "Use a new project folder, or --force to overwrite.")
        for f, (V, F) in zip(new, got):
            meshio.save_stl(f, V, F)
        out += new
        say("  %s: %d separate solids -> %s_1 … %s_%d (largest first)" % (os.path.basename(x), len(got), stem, stem, len(got)))
    return out


def cmd_init(a):
    from r2clib import footage, meshio
    from r2clib.util import R2CError, next_step, say, write_json
    folder = os.path.abspath(a.project)
    f = os.path.join(folder, "project.json")
    if os.path.exists(f) and not a.force:
        raise R2CError("%s already exists." % f, "Use `r2c.py ingest` to read the video again, or --force to start over.")
    files = [x for p in a.parts for x in (sorted(glob.glob(p)) or [p])]
    if not files:
        raise R2CError("No 3D files were given, and without the 3D model of the filmed thing there is no video.", "Ask the user for them: STL, OBJ, PLY, 3MF, STEP, IGES, glTF, FBX, USD or .blend, one file for "
                       "each part that moves on its own, or the whole assembly. They come from the CAD program or from the page the model was downloaded from. Do not make shapes up. Then: --parts FILES…")
    for x in files + [a.video]:
        if not os.path.isfile(x):
            raise R2CError("File not found: %s" % x)
    bad = [x for x in files if os.path.splitext(x)[1].lower() not in meshio.EXTENSIONS]
    if bad:
        raise R2CError("These files are not 3D files this tool can read: %s" % ", ".join(bad), "Known: " + " ".join(sorted(meshio.EXTENSIONS)))
    inside = lambda x: not os.path.relpath(os.path.abspath(x), folder).startswith("..") if os.path.splitdrive(os.path.abspath(x))[0].lower() == os.path.splitdrive(folder)[0].lower() else False
    os.makedirs(os.path.join(folder, "parts"), exist_ok=True)
    parts, greys = {}, ["#3a3d42", "#c9ccd1", "#e8e6e0", "#8f959e", "#5b6169", "#b3a68f"]
    if a.split:
        files = _split(files, os.path.join(folder, "parts"), a.force)
    for i, x in enumerate(files):
        name = "".join(c if c.isalnum() or c in "-_" else "_" for c in os.path.splitext(os.path.basename(x))[0]).strip("_") or "part%d" % i
        name = "part_" + name if name in ("in", "out") else name          # that is what the two cuts are called
        while name in parts:
            name += "_2"
        if inside(x):
            rel = os.path.relpath(os.path.abspath(x), folder)
        else:
            scene = os.path.splitext(x)[1].lower() in meshio.VIA_BLENDER     # may refer to other files next to it: take the shape, not the file
            rel = os.path.join("parts", name + (".npz" if scene else os.path.splitext(x)[1]))
            if os.path.exists(os.path.join(folder, rel)) and not a.force:
                raise R2CError("%s exists already." % os.path.join(folder, rel), "Use a new project folder, or --force to overwrite.")
            if scene:
                meshio.save_npz(os.path.join(folder, rel), *meshio.load(x, os.path.join(folder, "work", "converted")))
            else:
                shutil.copyfile(x, os.path.join(folder, rel))
        parts[name] = {"file": rel.replace("\\", "/"), "color": greys[i % len(greys)]}
    video = os.path.relpath(os.path.abspath(a.video), folder) if inside(a.video) else os.path.abspath(a.video)
    c = {"schema": 1, "title": os.path.splitext(os.path.basename(a.video))[0], "video": {"file": video.replace("\\", "/"), "short_side": a.short_side, "trim": a.trim}, "up": a.up,
         "parts": parts, "axes": {}, "cut": {"in": None, "out": None, "fade": 0.5, "settle": 0.8},
         "align": {"exclude": [], "in": {"points": [], "angles": {}}, "out": {"points": [], "angles": {}}},
         "cg": {"seconds": 12.0, "camera": [], "effects": [], "labels": [], "captions": []}}
    write_json(f, c)
    say("  %s with %d parts" % (f, len(parts)))
    info = footage.ingest(a.video, os.path.join(folder, "work"), a.short_side, None, a.trim)
    footage.tell(info)
    next_step("fill in colours, axes and which part is on which axis in project.json (references/project-file.md), then run `r2c.py parts` and `r2c.py frames`.")
    return 0


def cmd_ingest(a):
    from r2clib import footage
    from r2clib.project import Project
    from r2clib.util import next_step
    p = Project(a.project)
    v = p.c["video"]
    footage.tell(footage.ingest(os.path.join(p.dir, v["file"]), p.work, v["short_side"], v["fps"], v["trim"]))
    next_step("`r2c.py frames`")
    return 0


def cmd_demo(a):
    from r2clib import demo, footage
    from r2clib.util import R2CError, next_step, say
    if demo.occupied(a.project) and not a.force:
        raise R2CError("%s is not empty." % os.path.abspath(a.project), "Choose another folder with --project, or --force to put the practice project into this one (files of the same name are replaced).")
    demo.create(os.path.abspath(a.project))
    footage.tell(footage.ingest(os.path.join(a.project, "footage.mp4"), os.path.join(a.project, "work")))
    say("  A practice project is in %s. Its project.json is complete and shows how the entries look." % os.path.abspath(a.project))
    next_step("`r2c.py align --project %s`, then `preview`, then `build`." % a.project)
    return 0


def cmd_frames(a):
    from r2clib import align, pictures
    from r2clib.footage import Clip
    from r2clib.project import Project
    from r2clib.util import next_step
    work = os.path.join(os.path.abspath(a.project), "work")
    if a.at in ("in", "out"):                                           # the very frame `align` works on
        clip = Clip(work)
        k, out, F = align.seam_frames(Project(a.project), clip)
        pictures.one(clip, (k if a.at == "in" else out) + F // 2, a.box, a.out or os.path.join(work, "frame.png"))
    else:
        pictures.frames(work, a.start, a.end, a.at, a.box, a.count, a.out)
    next_step("choose cut.in and cut.out (seconds): everything in place, no hands over the machine, little motion blur." if a.at is None else
              "read the pixel positions off the rulers; use --box X Y W H to look closer.")
    return 0


def cmd_parts(a):
    from r2clib import pictures
    from r2clib.project import Project
    from r2clib.util import R2CError
    ang = {}
    for group in a.angle or []:
        name = None
        for w in group:                                                     # a PowerShell function hands over crank=0,40,90 in three pieces
            if "=" in w:
                name, w = w.split("=", 1)
                ang[name] = []
            w = w.strip(", ")
            try:
                ang[name] += [float(x) for x in re.split(r"\s*,\s*|\s+", w)] if w else []
            except (KeyError, ValueError):
                raise R2CError("--angle needs NAME=NUMBER or NAME=NUMBER,NUMBER,…, not %r" % w)
    if not all(ang.values()):
        raise R2CError("--angle needs NAME=NUMBER or NAME=NUMBER,NUMBER,…; there is no number after %s=." % [k for k in ang if not ang[k]][0])
    if any(len(v) > 24 for v in ang.values()):
        raise R2CError("--angle: up to 24 positions fit on one picture.")
    p = Project(a.project)
    for k in ang:
        if k not in p.axes.free:
            raise R2CError("%s is not a free axis, so it cannot be turned by hand." % k, "Free axes: %s" % (", ".join(p.axes.free) or "none yet; add them under `axes` in project.json"))
    for k in a.only or []:
        p.part_index(k)
    if a.pick is not None and (not a.view or len(a.pick) % 2 or a.names or any(len(v) > 1 for v in ang.values()) or not all(abs(v) < 1e6 for v in a.pick)):
        raise R2CError("--pick needs --view AZ EL, and pairs of numbers: X Y X Y … It works on one picture, without --names and with one value for each --angle.",
                       "Without numbers, `--view AZ EL --pick` draws rulers to read them from.")
    pictures.parts(p, a.view, a.only, ang, a.names, a.hide, None if a.pick is None else list(zip(a.pick[::2], a.pick[1::2])))
    return 0


def cmd_align(a):
    from r2clib import align
    from r2clib.project import Project
    return align.main(Project(a.project), ("in", "out", "track") if a.what == "all" else (a.what,))


def _light(p, clip, quick, device, force=False):
    from r2clib import light, shade
    f = os.path.join(p.work, "light_quick.json" if quick else "light.json")
    if force or not shade.fresh(p, f):
        light.match(p, clip, quick, device)


def cmd_preview(a):
    from r2clib import compose
    from r2clib.footage import Clip
    from r2clib.plan import Plan
    from r2clib.project import Project
    from r2clib.util import next_step, save_png, say, sheet
    p = Project(a.project)
    clip = Clip(p.work)
    plan = Plan(p, clip)                                                # first, because it says so when `align` is not complete
    plan.report()
    _light(p, clip, True, "cpu")
    scale = min(1.0, a.size / min(clip.w, clip.h))
    if a.at is not None:
        mix = compose.Mixer(p, "quick", 1.0 if a.size >= min(clip.w, clip.h) else scale)
        tiles = []
        for t in a.at:
            n = max(0, min(plan.N - 1, int(round(t * plan.fps))))
            tiles.append((mix.text(mix.screen(plan.a + n), n), "CG %.2f s" % (n / plan.fps)))
        f = os.path.join(p.work, "preview_at.png")
        save_png(f, sheet(tiles, cols=min(3, len(tiles)), width=min(2000, 1000 * len(tiles))))
        say("  %s" % f)
        next_step("look at work/preview_at.png. Without --at you get the whole video.")
        return 0
    t = time.time()
    f = os.path.join(p.work, "preview.mp4")
    compose.movie(p, {f: True}, "quick", scale, crf=23, preset="veryfast", every=max(1, round(float(clip.fps) / 15)), count=a.workers)
    tiles, mix = [], compose.Mixer(p, "quick", scale)
    for n in sorted({0, plan.F // 2, plan.F, plan.F + plan.settle} | {int(x) for x in range(0, plan.N, max(1, plan.N // 12))} | {plan.N - plan.F // 2 - 1, plan.N - 1}):
        tiles.append((mix.text(mix.screen(plan.a + n), n), "CG %.2f s" % (n / plan.fps)))
    save_png(os.path.join(p.work, "preview.png"), sheet(tiles, cols=4, width=1900))
    say("  %s and preview.png (%.0f s)" % (f, time.time() - t))
    next_step("look at work/preview.png (the story, the seams). When it is right, run `r2c.py build --draft`, then `r2c.py build`.")
    return 0


def cmd_build(a):
    from r2clib import cg, check, compose, shade
    from r2clib.footage import Clip
    from r2clib.plan import Plan
    from r2clib.project import Project
    from r2clib.util import next_step, say
    t0 = time.time()
    p = Project(a.project)
    clip, lk, o = Clip(p.work), p.c["look"], p.c["output"]
    plan = Plan(p, clip)
    plan.report()
    scale, samples = (0.5, 32) if a.draft else (1.0, int(lk["samples"]))
    folder = os.path.join(p.work, "cg_draft" if a.draft else "cg")
    todo = ("light", "render", "compose", "check") if a.what == "all" else (a.what,)
    if {"light", "render"} & set(todo) or not os.path.isfile(os.path.join(p.work, "light.json")):
        _light(p, clip, False, a.device, a.what == "light")
    if "render" in todo:
        L = shade.Light(p, final=True)
        env = os.path.join(p.work, "light", "light.hdr")
        shade.save_hdr(env, L.env())
        cams = [compose.drawn(p, c, scale) for c in plan.cams]
        vals = [p.axes.values(plan.at(n)) for n in range(plan.N)] if any(x.morph for x in p.parts) else None
        shots = cg.Shots(cams, plan.M, plan.ghost, plan.tint, plan.cut, plan.hide, plan.cut_dir, vals)
        outs = [os.path.join(folder, "%05d.exr" % n) for n in range(plan.N)]
        left = cg.render(p, L, shots, outs, [env] * plan.N, folder, samples, a.device, lk["denoise"], seconds=a.minutes * 60 - (time.time() - t0) if a.minutes else None, talk=60, reuse=True)
        if left:
            next_step("%d pictures are left. Run the same command again; it goes on where it stopped." % left)
            return 3
        say("  all %d CG pictures are ready" % plan.N)
    name = o["name"] + ("_draft" if a.draft else "")
    f = os.path.join(p.out, name + ".mp4")
    if "compose" in todo:
        outs = {f: True}
        if o["no_text_version"]:
            outs[os.path.join(p.out, name + "_no_text.mp4")] = False
        compose.movie(p, outs, "blender", scale, folder, 20 if a.draft else o["crf"], "veryfast" if a.draft else "slow", count=a.workers)
        for q in outs:
            say("  %s (%.1f MB)" % (q, os.path.getsize(q) / 1e6))
            if o["light"] and not a.draft:
                s = q[:-4] + "_small.mp4"
                compose.smaller(q, s)
                say("  %s (%.1f MB)" % (s, os.path.getsize(s) / 1e6))
    if "check" in todo:
        return check.main(p, f, "blender", scale, folder)
    next_step("`r2c.py build%s` (does whatever is still missing)" % (" --draft" if a.draft else ""))
    return 0


def moment(s):
    return s if s in ("in", "out") else float(s)


def main():
    P = argparse.ArgumentParser(prog="r2c.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    S = P.add_subparsers(dest="cmd", metavar="COMMAND")
    S.required = True

    def add(name, fn, text, project=True):
        q = S.add_parser(name, help=text, description=text)
        q.set_defaults(fn=fn)
        if project:
            q.add_argument("--project", "-p", default=".", help="folder with project.json (default: here)")
        return q

    q = add("doctor", None, "check Python, ffmpeg, Blender and fonts, draw a test picture, and say how to install what is missing", False)
    q.add_argument("--quick", action="store_true", help="do not draw the test picture")
    q.add_argument("--device", default="auto", help="auto, cpu, optix, cuda, hip, metal, oneapi")
    q = add("demo", cmd_demo, "make a small practice project (needs no video and no 3D files)", False)
    q.add_argument("--project", "-p", default="r2c-demo")
    q.add_argument("--force", action="store_true", help="overwrite a project that is there already")
    q = add("init", cmd_init, "start a project from a video and 3D files", False)
    q.add_argument("video")
    q.add_argument("--parts", nargs="+", default=[], help="3D files of the filmed thing, one per part that moves on its own")
    q.add_argument("--project", "-p", required=True)
    q.add_argument("--up", default="z", help="which way is up in the 3D files (x, y, z, -x …)")
    q.add_argument("--short-side", type=int, default=1080, help="picture size to work in (short side, default 1080)")
    q.add_argument("--trim", type=float, nargs=2, metavar=("START", "END"), help="use only this part of the video (seconds)")
    q.add_argument("--split", action="store_true", help="a 3D file holds several separate solids: make one part of each")
    q.add_argument("--force", action="store_true", help="overwrite a project that is there already")
    add("ingest", cmd_ingest, "read the video again after changing `video` in project.json")
    q = add("frames", cmd_frames, "contact sheet of the video, or one frame with pixel rulers")
    q.add_argument("--start", type=float)
    q.add_argument("--end", type=float)
    q.add_argument("--count", type=int, default=24)
    q.add_argument("--at", type=moment, metavar="SECONDS|in|out", help="one frame: a time, or `in` / `out` for the frames that `align` works on")
    q.add_argument("--box", type=float, nargs=4, metavar=("X", "Y", "W", "H"), help="with --at: look closer at this area (full-size pixels)")
    q.add_argument("--out", help="picture file to write")
    q = add("parts", cmd_parts, "pictures of the 3D model; with --view: numbered points for the alignment")
    q.add_argument("--view", type=float, nargs=2, metavar=("AZIMUTH", "ELEVATION"), help="degrees; with up = z, 0 0 looks from -y, 90 0 from +x; a higher elevation looks from further above")
    q.add_argument("--only", nargs="+", help="number only these parts")
    q.add_argument("--pick", type=float, nargs="*", metavar="X Y", help="with --view, for shapes without corners: the places on the model at these pixels of the picture; without numbers: rulers")
    q.add_argument("--names", action="store_true", help="with --view: write the part names on the picture instead of numbered points")
    q.add_argument("--hide", nargs="+", help="leave these parts out, for instance a cover that hides the mechanism")
    q.add_argument("--angle", action="append", nargs="+", metavar="AXIS=VALUE[,VALUE…]", help="move a free axis (degrees, or a length for a slide); several values give several pictures side by side")
    q = add("align", cmd_align, "find the real camera and the joint angles at both cuts, then follow them")
    q.add_argument("what", nargs="?", default="all", choices=["all", "in", "out", "track"])
    q = add("preview", cmd_preview, "the whole video in small, in about a minute, without Blender")
    q.add_argument("--at", type=float, nargs="+", help="only pictures at these CG times (seconds)")
    q.add_argument("--size", type=int, default=360, help="short side in pixels")
    q.add_argument("--workers", type=int)
    q = add("build", cmd_build, "match the light, draw the CG with Blender, put the video together, check it")
    q.add_argument("what", nargs="?", default="all", choices=["all", "light", "render", "compose", "check"])
    q.add_argument("--draft", action="store_true", help="half size and few samples: shows the real look quickly")
    q.add_argument("--minutes", type=float, help="stop drawing after this time; the same command goes on later")
    q.add_argument("--device", default="auto", help="auto, cpu, optix, cuda, hip, metal, oneapi")
    q.add_argument("--workers", type=int, help="processes for putting the video together")
    a = P.parse_args()
    if a.cmd != "doctor":                                               # the doctor looks at the packages himself, together with everything else
        need_packages()
    from r2clib.util import R2CError
    try:
        if a.cmd == "doctor":
            from r2clib import doctor
            return doctor.main(not a.quick, a.device)
        return a.fn(a) or 0
    except R2CError as e:
        print("ERROR: %s" % e)
        if e.hint:
            print("NEXT: %s" % e.hint)
        return 2


if __name__ == "__main__":
    sys.exit(main())
