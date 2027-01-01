"""`r2c.py check`: measure the finished video, and make one picture to look at."""
import os
import subprocess
from fractions import Fraction

import numpy as np

from .color import delta_e, lab, srgb_to_lin
from .compose import Mixer
from .differ import agreed
from .footage import probe
from .track import exclude_mask
from .util import ffmpeg, next_step, quoted, save_png, say, sheet, to_u8, typed, write_json


def _decode(path, vf, shape, more=()):
    r = subprocess.run([ffmpeg(), "-v", "error", "-i", path, "-vf", vf] + list(more) + ["-f", "rawvideo", "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    n = len(r.stdout) // int(np.prod(shape))
    return np.frombuffer(r.stdout, np.uint8)[:n * int(np.prod(shape))].reshape((n,) + shape), r.returncode == 0 and not r.stderr.strip()


def _small(path, w, h):
    """The whole video in small, as screen values 0-255 (grey), and whether it could be read without errors."""
    w2 = 320
    h2 = int(round(w2 * h / w / 2)) * 2
    return _decode(path, "scale=%d:%d:flags=area,format=gray" % (w2, h2), (h2, w2))


def _frames(path, js, w, h):
    """Some pictures of the finished file in full size."""
    vf = "select='%s',scale=in_color_matrix=bt709:in_range=tv:out_range=pc:flags=bicubic+accurate_rnd+full_chroma_int,format=rgb24,tile=1x%d" % ("+".join("eq(n,%d)" % j for j in js), len(js))
    a = _decode(path, vf, (len(js) * h, w, 3), ["-frames:v", "1"])[0]       # one above the other in one picture, so that ffmpeg cannot drop or double any
    return a[0].reshape(len(js), h, w, 3) if len(a) else []


def seam(mix, n):
    """Numbers and pictures for the middle of a fade: real frame against CG, with and without the photo."""
    clip, pl = mix.clip, mix.plan
    k = pl.source(n)
    real = clip.screen(k, mix.size)
    full, bare = (clip.look.view(mix.linear(n, photo=q)) for q in (True, False))
    use = np.ones(real.shape[:2], bool)
    bad = exclude_mask(mix.p, clip, k)
    if bad is not None:
        y, x = np.mgrid[:mix.h, :mix.w]
        use = ~bad[np.minimum((y * clip.h / mix.h).astype(int), clip.h - 1), np.minimum((x * clip.w / mix.w).astype(int), clip.w - 1)]
    L = [lab(srgb_to_lin(a)) for a in (real, full, bare)]
    e1, e2 = delta_e(L[0], L[1]), delta_e(L[0], L[2])
    light = abs(float((L[0][..., 0] - L[1][..., 0])[use].mean()))
    return dict(median=float(np.median(e1[use])), p95=float(np.percentile(e1[use], 95)), bare=float(np.median(e2[use])), light=light), real, full, bare, e1


def main(proj, movie, source="blender", scale=1.0, cg_dir=None):
    mix = Mixer(proj, source, scale, cg_dir)
    pl, fps = mix.plan, float(mix.clip.fps)
    items = []

    def item(name, value, good, ok, advice=""):
        items.append(dict(name=name, value=value, good=good, status="pass" if ok is True else "fail" if ok is False else "warn", advice="" if ok is True else advice))

    judged = {q for k in ("in", "out") for q in pl.A[k].get("judged", {})}
    rest = [q.name for q in proj.parts if q.name not in judged]
    let, look = agreed(proj, pl.A), ["%s at cut.%s" % (k, q["seam"]) for k, q in pl.A.get("look", {}).items()]
    item("model against footage", "; ".join(([", ".join(let) + " accepted"] if let else []) + (["not sure of " + ", ".join(look)] if look else []) +
                                            ["%d of %d parts can be seen well%s" % (len(judged), len(proj.parts), "" if let or look else ", and fit")] +
                                            (["not seen well: " + ", ".join(rest[:6]) + (", ..." if len(rest) > 6 else "")] if rest else [])),
         "every part that can be seen fits", None if let or look else True,
         " ".join((["What was accepted (align.accept) does not look like the filmed one. It changes its shape at the cuts: say so when you hand over the video."] if let else []) +
                  (["%s: off at this cut. Look at work/align_parts.png and at this cut in the video. If you can see a jump, move the cut or correct the part." % ", ".join(look)] if look else [])))
    d = probe(movie)
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    F, clean = _small(movie, v["width"], v["height"])
    F = F.astype(np.int16)
    again = "The video is not complete. Run `r2c.py build compose` again."
    item("number of frames", len(F), mix.total, clean and len(F) == mix.total, again)
    rate = float(Fraction(v.get("avg_frame_rate", "0/1")) if v.get("avg_frame_rate") != "0/0" else 0)
    item("frame rate", "%.3f" % rate, "%.3f" % fps, abs(rate - fps) < 0.01, again)
    if len(F) != mix.total or (v["width"], v["height"]) != (mix.w, mix.h):
        item("picture size", "%d x %d" % (v["width"], v["height"]), "%d x %d" % (mix.w, mix.h), (v["width"], v["height"]) == (mix.w, mix.h), again)
        return _finish(proj, movie, items, pl, fps)
    # does the file really show what it should? Real footage, both fades, and the whole story
    mid = [int(n) for n in np.linspace(pl.F + pl.settle, pl.N - 1 - pl.F - pl.settle, 8).round()]
    js = sorted({pl.a // 2, pl.a + pl.F // 2, pl.a + pl.N - pl.F + pl.F // 2, (pl.a + pl.N + mix.total - 1) // 2} | {pl.a + n for n in mid})
    got = dict(zip(js, _frames(movie, js, mix.w, mix.h)))
    off = [99.0] if len(got) < len(js) else []
    for j, a_ in got.items():
        kind, n = mix.where(j)
        want = mix.screen(j)
        off.append(float(np.abs((mix.text(want, n) if kind == "cg" else want) * 255 - a_).mean()))
    item("file against plan", "%.1f of 255" % max(off), "up to 4", max(off) <= 4, again)
    item("colour tags", "%s/%s/%s" % (v.get("color_primaries"), v.get("color_transfer"), v.get("color_space")), "bt709/bt709/bt709",
         all(v.get(k) == "bt709" for k in ("color_primaries", "color_transfer", "color_space")))
    private = [k for s in d["streams"] + [d["format"]] for k in s.get("tags", {}) if k.lower() not in ("language", "handler_name", "vendor_id", "encoder", "major_brand", "minor_version", "compatible_brands", "duration")]
    item("private data in the file", ", ".join(private) or "none", "none", not private)
    if a:
        off = float(a.get("duration", 0)) - mix.total / fps
        item("sound length", "%+.3f s" % off, "within 0.05 s", abs(off) < 0.05)
    elif mix.clip.info["audio"] or proj.c["audio"]["file"]:
        item("sound", "missing", "present", False, again)
    tiles = []
    for key, n in (("in", pl.F // 2), ("out", pl.N - pl.F + pl.F // 2)):
        r, real, full, bare, e = seam(mix, n)
        item("seam %s: colour difference" % key, "%.1f (95 %%: %.1f)" % (r["median"], r["p95"]), "up to 3 (12)", True if r["median"] <= 3 and r["p95"] <= 12 else None if r["median"] <= 6 and r["p95"] <= 22 else False,
             "Look at out/check.png. Edges that are off: align again. Hands or cables: add them to align.exclude or choose another cut.")
        item("seam %s: without the photo" % key, "%.1f" % r["bare"], "for information", True)
        item("seam %s: brightness" % key, "%.1f" % r["light"], "up to 1.5", True if r["light"] <= 1.5 else None if r["light"] <= 3 else False, "The exposure of the footage changes at the cut; choose a calmer moment.")
        tiles += [(real, "%s: real" % key), (full, "%s: CG with the photo" % key), (bare, "%s: CG alone" % key), (np.repeat(np.clip(e / 20, 0, 1)[..., None], 3, 2), "difference (white = 20)")]
    # sudden changes: every step from one frame to the next against its neighbourhood
    s = np.array([np.abs(F[j + 1] - F[j]).mean() for j in range(len(F) - 1)])
    lo, hi = pl.a - 2, pl.a + pl.N + 2
    jump, flash = [], []
    for j in range(max(1, lo), min(len(s) - 1, hi)):
        near = np.r_[s[max(0, j - 6):j], s[j + 1:j + 7]]
        if s[j] > 2.5 * np.median(near) + 0.8:
            jump.append(round((j + 1) / fps, 2))
        over = np.abs(F[j + 1] - F[j - 1]).mean()
        if min(s[j - 1], s[j]) > 2.2 * over + 0.8:
            flash.append(round(j / fps, 2))
    item("sudden jumps", jump or "none", "none", True if not jump else None, "Look at these moments (seconds in the finished video).")
    item("single odd frames", flash or "none", "none", True if not flash else False, "Look at these moments; delete work/cg/<frame>.exr to draw a picture again.")
    white = lambda q: float((q >= 253).mean() * 100) if len(q) else 0.0
    w_real, w_cg = white(np.concatenate([F[:pl.a], F[pl.a + pl.N:]])[::3]), white(F[pl.a + pl.F:pl.a + pl.N - pl.F][::3])
    item("burnt-out white", "CG %.1f %%, real %.1f %%" % (w_cg, w_real), "CG not much more than real", True if w_cg <= w_real + 1.5 else None, "The CG is too bright: choose a darker look.table_color or look.backdrop_color.")
    tiles += [(got[pl.a + n], "CG %.1f s" % (n / fps)) for n in mid]
    save_png(os.path.join(proj.out, "check.png"), sheet([(to_u8(x) if x.dtype != np.uint8 else x, t) for x, t in tiles], cols=4, width=2000, label_size=18))
    return _finish(proj, movie, items, pl, fps)


def _finish(proj, movie, items, pl, fps):
    write_json(os.path.join(proj.out, "report.json"), dict(video=os.path.basename(movie), items=items))
    for q in items:
        say("  [%s] %-32s %s   (good: %s)" % (q["status"], q["name"], q["value"], q["good"]))
        if q["advice"]:
            say("         -> " + q["advice"])
    say("  to look at both cuts frame by frame, in full size:")
    for key, j in (("in", pl.a), ("out", pl.a + pl.N - pl.F)):
        say("    %s -y -ss %.3f -i %s -vf setpts=N/FRAME_RATE/TB -frames:v %d %s" % (typed(ffmpeg(), "ffmpeg"), max(0.0, j - 3.5) / fps, quoted(movie), pl.F + 6, quoted(os.path.join(proj.work, "cut_%s_%%02d.png" % key))))
    bad = [q for q in items if q["status"] == "fail"]
    next_step("open out/check.png and watch %s. %s" % (os.path.relpath(movie, proj.dir).replace("\\", "/"), "These points failed: " + ", ".join(q["name"] for q in bad) if bad else "If both look right, the video is finished."))
    return 1 if bad else 0
