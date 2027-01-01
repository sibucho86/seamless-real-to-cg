"""`r2c.py align`: real camera + joint angles at both seams, then frame by frame around them.

Writes work/align.json (numbers), work/align_in.png and work/align_out.png (pictures to look at).
"""
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import differ, fit, track
from .footage import Clip
from .meshio import landmarks
from .raster import Camera
from .util import R2CError, font, next_step, read_json, save_png, say, sheet, to_u8, write_json


def seam_frames(proj, clip):
    """Source frame numbers: (first frame of the fade into CG, first frame of the fade back, length of a fade)."""
    F = max(4, int(round(proj.c["cut"]["fade"] * float(clip.fps))))
    a, b = clip.frame_at(proj.time("in")), clip.frame_at(proj.time("out"))
    if b < a:
        raise R2CError("cut.out is before cut.in.")
    if a < 1 or b + F + 1 > clip.n:
        raise R2CError("The cuts are too close to the ends of the clip (%.2f s long)." % (clip.n / float(clip.fps)),
                       "Leave at least cut.fade seconds after cut.out, and a little before cut.in.")
    return a, b, F


def focal_guess(proj, clip):
    """Focal length in pixels: from project.json, the file, or a usual phone value. Returns (pixels, log-sd, source)."""
    mm = proj.c["align"]["focal_35mm"]
    src, sd = "project.json", 0.10
    if not mm:
        mm, src, sd = clip.info.get("focal_35mm"), "the video file", 0.10
        mm = mm * 1.12 if mm else None                                   # video mode crops the sensor a little
    if not mm:
        mm, src, sd = 30.0, "a usual phone value", 0.25
    return mm / 36.0 * max(clip.w, clip.h), sd, src


def spread(X, n):
    """n of the points X, far from each other."""
    i, d = [int(np.argmax(np.linalg.norm(X - X.mean(0), axis=1)))], np.full(len(X), np.inf)
    while len(i) < min(n, len(X)):
        d = np.minimum(d, np.linalg.norm(X - X[i[-1]], axis=1))
        i.append(int(d.argmax()))
    return X[i]


_LM = {}


def resolve_point(proj, ref):
    """[x, y, z] or "part#number" (the numbers of `r2c.py parts`)."""
    if isinstance(ref, str) and "#" in ref:
        name, n = ref.rsplit("#", 1)
        i = proj.part_index(name)
        if name not in _LM:
            _LM[name] = landmarks(proj.parts[i].V, proj.parts[i].F)
        try:
            return _LM[name][int(n)]["xyz"]
        except (ValueError, IndexError):
            raise R2CError("project.json: %s has no point number %s (0-%d)." % (name, n, len(_LM[name]) - 1))
    try:
        return np.asarray(ref, float).reshape(3)
    except (TypeError, ValueError):
        raise R2CError("project.json: a point must be [x, y, z] or \"part#number\", not %r" % (ref,))


def solve(proj, clip, key, k, cam0=None, f_known=None):
    """Camera and angles of source frame k."""
    spec, a = proj.c["align"][key], proj.c["align"]
    f0, sd, src = focal_guess(proj, clip)
    lock = bool(a["focal_lock"])
    if f_known:
        f0, sd, src = f_known, 0.004, "the other seam"
    fr = fit.Frame(clip.linear(k), track.exclude_mask(proj, clip, k))
    static = [i for i, m in enumerate(proj.moving) if not m] or None
    free = {x: float(spec["angles"].get(x, 0.0)) for x in proj.axes.free}
    notes, pts, X, px = [], spec["points"], None, None
    if spec["camera"]:
        cands = [(Camera.from_json(spec["camera"]), None)]
    elif pts:
        X, px = np.array([resolve_point(proj, p[0]) for p in pts]), np.array([p[1:3] for p in pts], float)
        cands = fit.pose_from_points(X, px, clip.w, clip.h, f0, sd, locked=lock or bool(f_known))
        if not (lock or f_known) and abs(np.log(cands[0][0].f / f0)) > 0.12:      # a few points say little about the lens: try the usual one as well
            cands.append(fit.pose_from_points(X, px, clip.w, clip.h, f0, locked=True, top=1)[0])
    elif cam0 is not None:                                              # the followed camera is held like a dozen picked points
        X = spread(np.concatenate([p.V for p, m in zip(proj.parts, proj.moving) if not m or static is None]), 12)
        px = cam0.project(X)[0]
        cands = [(cam0, np.full(len(X), 0.002 * clip.w))]
    else:
        raise R2CError("align.%s has no points yet." % key,
                       "Look at `r2c.py parts` and `r2c.py frames --at %.2f`, then write at least 6 pairs into align.%s.points." % (k / float(clip.fps), key))
    foc, jobs, noise, got = 0.0 if lock else sd, [], 0.0, []
    for cam, err in cands:
        if err is None:
            jobs.append((cam, None, None))
        elif not jobs or (np.minimum(err, 50) ** 2).mean() < 4 * (np.minimum(cands[0][1], 50) ** 2).mean() + 9:
            good = err <= max(12, 4 * np.median(err))
            noise = float(np.sqrt((err[good] ** 2).sum() / max(3, 2 * good.sum() - 7)))
            jobs.append((cam, err, (X[good], px[good], float(np.clip(1.5 * noise, 2.5, 15)))))

    probe = spread(np.concatenate([p.V for p, m in zip(proj.parts, proj.moving) if not m or static is None]), 12)

    def start(job):
        """Lay the fixed parts on the small picture, from this camera."""
        cam, err, hold = job
        S = fit.Solver(proj, fr, cam, free, points=hold)
        S.f0 = f0
        try:
            S.refine(True, foc, only=static, plan=((0.25, 6, 3.0, 8), (0.5, 6, 2.5, 4)), total=3500)
            return S.score(0.5, only=static), S, err, S.cam.project(probe)[0]
        except R2CError:                                                # this camera looks past the model
            return 0.0, S, err, None

    def finish(q):
        """Only the full picture tells edges apart that run close together."""
        q[1].refine(True, foc, only=static, plan=((1.0, 5, 2.0, 2),), total=3500)
        return q[1].score(1.0, only=static), q[1], q[2]
    with ThreadPoolExecutor(max(1, min(8, (os.cpu_count() or 2) // 2))) as ex:      # flat points can have two answers, and outlines can catch on a wrong edge: the picture decides
        seen = []
        for again in range(4 if noise > 0.004 * clip.w else 2):         # good points need few starts
            fresh, ends = [], sorted(ex.map(start, jobs), key=lambda q: -q[0])
            for q in ends:                                              # most starts end at the same few places
                if q[0] and q[0] > ends[0][0] - 0.2 and all(np.linalg.norm(q[3] - p, axis=1).max() > 0.002 * clip.w for p in seen):
                    seen.append(q[3])
                    fresh.append(q)
            got += list(ex.map(finish, fresh))
            best = max(got, key=lambda q: q[0]) if got else (0.0, None, None)
            if not noise or best[0] >= (0.75 if again == 0 else 0.70):
                break
            if again == 0:                                              # more starts around the better one of the first answers
                cam, err, hold = next(j for j in jobs if j[1] is best[2]) if best[0] else jobs[0]
            jobs = [(c, err, hold) for c in fit.other_starts(hold[0], cam, noise, f0, sd, lock or bool(f_known), 16, again)]
    score, S, err = best
    if not score:
        raise R2CError("No part is in the picture with the camera that the points give.", "Check align.%s.points (x to the right, y down, in pixels of the whole frame), `up` and the units of the files." % key)
    if pts and err is not None:
        say("  points: " + "  ".join("%d:%.0fpx" % (i, e) for i, e in enumerate(err)))
        bad = [i for i, e in enumerate(err) if e > max(12, 4 * np.median(err))]
        if bad:
            notes.append("%s: this does not fit the other points. Is it the right corner? (align.%s.points, counted from 0)" % (", ".join("point %d (%s)" % (i, pts[i][0]) for i in bad), key))
    ang = {}
    for x in proj.axes.free:
        if not fit.affected(proj, x):
            continue
        given = spec["angles"].get(x)
        r = fit.search_angle(S, x, given)
        if not r:                                                       # closed in: nothing that it moves can be seen from here
            S.free[x] = float(given or 0.0)
            notes.append("nothing that %s moves can be seen here, so it is taken as %s. Set align.%s.angles if you know better. If it comes into view during the cut, choose another moment" % (
                x, proj.value(x, S.free[x]), key))
            continue
        S.free[x] = r[0][1]
        ang[x] = [(round(p, 3), round(q, 2)) for p, q in r[:4]]
        turn = proj.axes.spec[x]["kind"] == "turn"
        again = turn and proj.axes.period(x)                            # False for what never comes round: a turn further it is somewhere else
        text = lambda v: proj.value(x, v)
        say("  %s: %s%s (score %.2f%s)" % (x, text(r[0][1]), " deg" if turn else "", r[0][0], "; next best %s, %.2f" % (text(r[1][1]), r[1][0]) if len(r) > 1 else ""))
        other = [q for q in r[1:] if (abs((q[1] - r[0][1] + 180) % 360 - 180) if again else abs(q[1] - r[0][1])) > 5 * proj.unit(x)]      # the same angle in another turn is settled later, in turns()
        if other and r[0][0] - other[0][0] < 0.03:
            notes.append("two positions of %s fit almost equally well: %s and %s. Look at the picture and set align.%s.angles" % (x, text(r[0][1]), text(other[0][1]), key))
    axes = [x for x in proj.axes.free if x in ang]
    loose = list(proj.groups)
    r = S.refine(True, foc, angles=axes)
    if loose:                                                           # only after everything else fits
        r = S.refine(True, foc, angles=axes, loose=loose, plan=((0.5, 6, 2.5, 6), (1.0, 5, 2.0, 4)), total=7000)
    # can this view tell the focal length at all? Try again with a 5 % longer and shorter lens.
    sure = True
    if not lock and not f_known:
        cost = []
        for q in (0.95, 1.05):
            T = fit.Solver(proj, fr, Camera(S.cam.f * q, S.cam.R, S.cam.t * [1, 1, q], S.cam.w, S.cam.h), S.free, S.off)
            cost.append(T.refine(True, 0.0, plan=((0.5, 5, 2.5, 5),), total=3500)["median"])
        base = S.step(0.5, 5, 2.5, gain=0)["median"]
        sure = min(cost) - base > 0.12 * clip.w / 1920
        if not sure:
            notes.append("this view cannot tell the focal length well (5 % off fits almost as well); set align.focal_35mm, and keep camera moves small")
    scale = clip.w / 1920.0
    med, hit = r["median"] / max(scale, 0.5), r["hit"]
    status = "pass" if med <= 2.0 and hit >= 0.65 else "warn" if med <= 3.5 and hit >= 0.45 else "fail"
    if hit < 0.65:
        notes.append("good fits have 65-85 % of the outline on real edges. Is the model where the real thing is? Look at the picture; correct points, `up`, joints or align.exclude")
    if not (lock or f_known) and abs(np.log(S.cam.f / f0)) > 0.4:
        status = "warn" if status == "pass" else status
        notes.append("the lens came out at %.0f mm (35 mm equiv.), which is unusual. If you know the real one, set align.focal_35mm" % (S.cam.f / max(clip.w, clip.h) * 36))
    if err is not None:
        gone = np.linalg.norm(S.cam.project(X)[0] - px, axis=1)
        was, now = (float(np.median(q[err <= max(12, 4 * np.median(err))])) for q in (err, gone))
        if now > max(8, 0.006 * clip.w) + 2 * was:
            status = "warn" if status == "pass" else status
            notes.append("the outline ended up %.0f px away from %s. One of the two is wrong: look at the picture" % (now, "your points" if pts else "where the camera was followed to"))
        elif pts and was > max(7, 0.006 * clip.w) and status != "pass":
            notes.append("the points fit each other badly (%.0f px). Pick them again on an enlarged frame (`r2c.py frames --at %s --box …`)" % (was, key))
    out = dict(frame=int(k), time=k / float(clip.fps), camera=S.cam.to_json(), angles=S.free, offsets={q: v.tolist() for q, v in S.off.items()},
               median_px=r["median"], p90_px=r["p90"], on_edge=hit, used=r["used"], focal_px=S.cam.f, focal_35mm=S.cam.f / max(clip.w, clip.h) * 36,
               focal_from=src, focal_sure=bool(sure), candidates=ang, parts={q: dict(median_px=v[0], points=v[1]) for q, v in r["parts"].items()},
               status=status, notes=notes, judged=differ.judge(S))
    poor = [q for q, v in out["judged"].items() if v["share"] < differ.POOR]
    if poor and status == "pass":
        status = out["status"] = "warn"
    say("  %s: outline error %.2f px (median), %.2f px (90 %%); %.0f %% of the outline lies on a real edge; lens %.1f mm (35 mm equiv.)  [%s]" % (
        key, r["median"], r["p90"], 100 * hit, out["focal_35mm"], status))
    worst = sorted(out["judged"].items(), key=lambda q: q[1]["share"])
    say("  part by part: %s%s" % (", ".join("%s %.0f %%" % (q, 100 * v["share"]) for q, v in worst[:8]), " (the other %d are better)" % (len(worst) - 8) if len(worst) > 8 else ""))
    if status != "fail":                                                # with a wrong camera everything is off, and that says nothing about the parts
        for fixed, text in ((True, "these parts sit a little off: %s. Real parts have play; for such a part set \"loose\": true and run align again"),
                            (False, "these parts are still off although they are loose: %s. Is the real part the same as the model? Is its joint right?")):
            off = [(q, e) for q, (e, n) in r["parts"].items() if q not in poor and n >= 30 and e > 2.6 * scale and (proj.parts[proj.part_index(q)].loose is None) == fixed]
            if off:
                notes.append(text % ", ".join("%s (%.1f px)" % o for o in off))
    for g, d in S.off.items():
        say("  %s sits %.2f deg and %.3g off its place in the model" % (g, np.degrees(np.linalg.norm(d[:3])), np.linalg.norm(d[3:])))
    for q in notes:
        say("  note: " + q)
    picture(os.path.join(proj.work, "align_%s.png" % key), clip, k, r, out)
    return out


def picture(path, clip, k, r, info):
    """The real frame with the computed outline on it: green = on the edge, yellow = about 2 px off, red = more, grey = not used."""
    from PIL import Image, ImageDraw
    im = Image.fromarray(to_u8(clip.screen(k) * 0.72 + 0.1))
    s = max(1.0, 1600 / clip.w)
    im = im.resize((round(clip.w * s), round(clip.h * s)), Image.BICUBIC)
    d = ImageDraw.Draw(im)
    S, e, w = r["S"], np.abs(r["e"]), r["w"]
    u = max(1.0, clip.w / 1920)
    for (x, y), a, c in zip((S["p"] + 0.5) * s, e / u, w):
        col = (130, 130, 130) if c < 0.15 else (40, 230, 90) if a < 1.2 else (255, 210, 0) if a < 2.5 else (255, 40, 40)
        q = 1.0 if c < 0.15 else 1.6
        d.ellipse([x - q, y - q, x + q, y + q], fill=col)
    d.rectangle([0, 0, im.width, 30], fill=(20, 20, 22))
    d.text((8, 5), "frame %d (%.2f s)   error %.2f px   lens %.1f mm   %s   green: good  yellow: ~2 px  red: off  grey: not used" % (
        k, info["time"], info["median_px"], info["focal_35mm"], info["status"]), font=font(18), fill=(255, 255, 255))
    save_png(path, im)


def follow_to(proj, clip, sol, k):
    """Carry the camera from one aligned frame to a far one."""
    kr, off = sol["frame"], {q: np.array(v) for q, v in sol["offsets"].items()}
    cam, last = Camera.from_json(sol["camera"]), 1.0
    step = max(1, abs(k - kr) // 90)
    ks = list(range(kr + step, k, step)) + [k]
    fr = fit.Frame(clip.linear(kr), track.exclude_mask(proj, clip, kr), (0.5, 0.25))
    ref = track.Reference(proj, cam, sol["angles"], off, fr)
    it = clip.linears(kr + 1, k + 1)
    want = set(ks)
    for j, lin in zip(range(kr + 1, k + 1), it):
        if j in want:
            fr = fit.Frame(lin, track.exclude_mask(proj, clip, j), (0.5, 0.25))
            cam, last, _ = ref.follow(fr, cam, track.hiding(proj, fr, cam, sol["angles"], off, still=True), steps=6)
    return cam, last


def turns(proj, clip, res):
    """A slow shaft shows which turn a fast one is in. Settle it with both seams together.

    One seam alone is often not sure. But the tracks say how far the fast shaft turns from one seam to the other, so only
    pairs that fit this count. Returns {axis: (turns to add at the first seam, turns to add at the second, sure?)}.
    """
    out, fps = {}, float(clip.fps)
    A, B = res["track_in"], res["track_out"]
    gap = (B["frames"][0] - A["frames"][-1]) / fps
    fr = {}
    for x in A["angles"]:
        n = int(round((proj.axes.period(x) or 360) / 360))
        if n < 2 or n > 240 or any(x not in res[k]["candidates"] for k in ("in", "out")):
            continue
        a, b = A["angles"][x], B["angles"][x]
        m = min(5, len(a) - 1, len(b) - 1)
        va, vb = (a[-1] - a[-1 - m]) / m * fps, (b[m] - b[0]) / m * fps
        k = None
        if gap <= 0 or abs(va - vb) / 2 * gap + 0.35 * abs(va + vb) / 2 * gap < 120:
            k = int(round((b[0] - a[-1] - (va + vb) / 2 * gap) / 360))   # whole turns the two solutions disagree by
        q = {}
        for key in ("in", "out"):
            if key not in fr:
                fr[key] = fit.Frame(clip.linear(res[key]["frame"]), track.exclude_mask(proj, clip, res[key]["frame"]))
            s, only = res[key], fit.affected(proj, x)
            S = fit.Solver(proj, fr[key], Camera.from_json(s["camera"]), s["angles"], s["offsets"])
            with ThreadPoolExecutor(6) as ex:
                q[key] = np.array(list(ex.map(lambda t: S.score(0.5, free=dict(S.free, **{x: S.free[x] + 360 * t}), only=only, total=4000), range(n))))
        if k is None:
            i, o = int(q["in"].argmax()), int(q["out"].argmax())
            s = [np.sort(v)[::-1] for v in q.values()]
            out[x] = (i, o, min(v[0] - v[1] for v in s) > 0.03, q, False)
        else:
            j = np.array([q["in"][t] + q["out"][(t - k) % n] for t in range(n)])
            i, s = int(j.argmax()), np.sort(j)[::-1]
            out[x] = (i, (i - k) % n, s[0] - s[1] > 0.02, q, True)
    return out


def turn_picture(path, proj, clip, sol, axis, n, now):
    """The place where the turns differ most, once for every turn, with the computed outline."""
    from PIL import Image, ImageDraw
    from .raster import draw, line_picture
    cam = Camera.from_json(sol["camera"])
    off = {k: np.array(v) for k, v in sol["offsets"].items()}
    val = [(sol["angles"][axis] + 360 * t) for t in range(n)][:12]
    L = [line_picture(cam, draw(cam, proj.meshes(dict(sol["angles"], **{axis: v}), off), cull=proj.cull())) > 0 for v in val]
    d = np.mean([np.logical_xor(L[0], l) for l in L[1:]], 0)
    from scipy.ndimage import uniform_filter
    w, h = clip.w // 4, clip.h // 4
    y, x = np.unravel_index(uniform_filter(d.astype(np.float32), (h, w), mode="constant").argmax(), d.shape)
    x, y = int(np.clip(x - w // 2, 0, clip.w - w)), int(np.clip(y - h // 2, 0, clip.h - h))
    real = clip.screen(sol["frame"])[y:y + h, x:x + w]
    s = 620 / w
    tiles = [(np.asarray(Image.fromarray(to_u8(real)).resize((620, round(h * s)), Image.BICUBIC)), "the real picture")]
    for v, l in zip(val, L):
        im = Image.fromarray(to_u8(real * 0.75 + 0.1)).resize((620, round(h * s)), Image.BICUBIC)
        m = Image.fromarray((l[y:y + h, x:x + w] * 255).astype(np.uint8)).resize(im.size, Image.BICUBIC)
        im.paste(Image.new("RGB", im.size, (255, 60, 200)), (0, 0), m)
        tiles.append((np.asarray(im), "%s = %.0f%s" % (axis, v % (360 * n), "  (used now)" if v == now else "")))
    save_png(path, sheet(tiles, cols=4, width=1900))


def main(proj, which=("in", "out", "track")):
    clip = Clip(proj.work)
    a, b, F = seam_frames(proj, clip)
    path = os.path.join(proj.work, "align.json")
    res = read_json(path) if os.path.isfile(path) else {}
    if res.get("stamp") != proj.stamp() or res.get("clip") != clip.info.get("revision"):
        res = {}                                                         # another model or another video: nothing of the old result is of use
    n = sum(len(p.F) for p in proj.parts)
    if n > 300000:
        say("note: the parts have %.1f million triangles together, so this takes some minutes. A coarser export is faster and usually looks the same" % (n / 1e6))
    asked = {key: proj.asked(key) for key in ("in", "out")}
    for key, k in (("in", a + F // 2), ("out", b + F // 2)):
        if key in res and (res[key]["frame"] != k or res[key].get("asked") != asked[key]):      # this cut was moved, or something else is asked of it
            del res[key]
            res.pop("track_" + key, None)
    if which == ("track",) and not ("in" in res and "out" in res):
        raise R2CError("There is nothing to follow yet, or a cut or something under `align` was changed.", "Run `r2c.py align` (without `track`).")
    if "track" in which:                                                # until the joints were looked at again, the result is not complete
        for key in ("track_in", "track_out"):
            res.pop(key, None)
    res.update(frame_in=a, frame_out=b, fade=F, stamp=proj.stamp(), clip=clip.info.get("revision"))
    if "in" in which:
        say("in: frame %d" % (a + F // 2))
        res["in"] = dict(solve(proj, clip, "in", a + F // 2), asked=asked["in"])
        res.pop("track_in", None)
    if "out" in which:
        if "in" not in res:
            raise R2CError("Solve the first seam before the second: `r2c.py align in`.")
        k = b + F // 2
        say("out: frame %d" % k)
        cam0 = None
        if not proj.c["align"]["out"]["points"] and not proj.c["align"]["out"]["camera"]:
            cam0, share = follow_to(proj, clip, res["in"], k)
            say("  followed the camera from the first seam; %.0f %% of the fixed area still matches" % (100 * share))
            if share < 0.35:
                raise R2CError("The camera could not be followed from the first seam to the second.",
                               "Write at least 6 points into align.out.points, as for align.in.")
        res["out"] = dict(solve(proj, clip, "out", k, cam0, res["in"]["focal_px"]), asked=asked["out"])
        res.pop("track_out", None)
    res["differs"], res["look"] = differ.find(proj, res)
    write_json(path, res)

    def failed():
        bad = differ.unsettled(proj, res)[0]
        if bad:
            next_step("align failed for %s: %s" % (" and ".join(bad), differ.advice(bad, {}, proj)))
        return bool(bad)
    if failed():
        return 1
    if "track" in which and "in" in res and "out" in res:
        pad, lead = 3, int(round(0.45 * float(clip.fps)))
        span = {"in": (max(0, a - pad), min(clip.n, a + F + lead)), "out": (max(0, b - lead), min(clip.n, b + F + pad))}
        for key, t in track.seams(proj, {key: (res[key],) + span[key] for key in span}).items():
            res["track_" + key] = t
        anew = {}
        for x, (i, o, sure, q, linked) in turns(proj, clip, res).items():
            n = len(q["in"])
            for key, t in (("in", i), ("out", o)):
                spec = proj.c["align"][key]
                if t and spec["angles"].get(x) is None:
                    was, cam = res[key]["angles"][x], res[key]["camera"]
                    new = (was + 360 * t) % (360 * n)
                    say("  %s at the %s seam: %.0f -> %.0f deg, because %s" % (x, "first" if key == "in" else "second", was, new,
                        "both seams together fit best that way" if linked else "this turn fits better"))
                    keep = dict(spec)
                    spec.update(angles=dict(res[key]["angles"], **{x: new}), camera=cam, points=[])
                    res[key] = dict(solve(proj, clip, key, res[key]["frame"], None, cam["f"]), asked=res[key]["asked"])
                    spec.update(keep)
                    anew[key] = (res[key],) + span[key]
            if not sure:
                for key in ("in", "out"):
                    f = os.path.join(proj.work, "align_%s_turns.png" % key)
                    turn_picture(f, proj, clip, res[key], x, n, res[key]["angles"][x])
                say("  note: it is not certain which turn %s is in (%s). Compare the tiles of work/align_in_turns.png and work/align_out_turns.png with the real picture; "
                    "if another tile fits better, write its angle into align.in.angles / align.out.angles and run align again" % (x, ", ".join("%.3f" % v for v in np.sort(q["in"] + 0)[::-1][:3])))
        if anew:                                                        # the camera and loose parts have moved with it
            for key, t in track.seams(proj, anew).items():
                res["track_" + key] = t
        for key, (k0, k1) in span.items():
            t = res["track_" + key]
            say("track %s: frames %d-%d" % (key, k0, k1 - 1))
            for x, v in t["angles"].items():
                sp = (v[-1] - v[0]) / max(1, len(v) - 1) * float(clip.fps)
                rough = float(np.abs(np.array(v) - t["raw"][x]).mean())
                say("  %s: %s -> %s (%s per second), jitter %s" % (x, *(proj.value(x, q) for q in (v[0], v[-1], sp)), proj.length(rough, 1) if proj.axes.spec[x]["kind"] == "slide" else "%.2f" % rough))
                lost = [k for k, q in zip(t["frames"], t["fit"][x]) if q < 0.7]
                if lost:
                    say("  note: %s is not sure in %d frames (%d-%d): a hand in the way, or strong blur? Choose a calmer moment, or write the hand into align.exclude" % (x, len(lost), lost[0], lost[-1]))
            say("  camera: lowest agreement %.0f %%" % (100 * min(t["share"])))
            lost = [k for k, q in zip(t["frames"], t["share"]) if q < 0.5]
            if lost:
                say("  note: the camera is not sure in %d frames (%d-%d). Something else moves in the picture, or the light changes? Write it into align.exclude, or choose a calmer moment" % (len(lost), lost[0], lost[-1]))
        res["differs"], res["look"] = differ.find(proj, res)             # a seam may have been solved again in another turn
        differ.add_joints(proj, clip, res)
        write_json(path, res)
        if failed():
            return 1
    look = res["look"]
    differ.side_by_side(os.path.join(proj.work, "align_compare.png"), proj, clip, res)
    f = os.path.join(proj.work, "align_parts.png")
    if res["differs"] or look:
        say("compared with the footage:")
        for q, v in list(res["differs"].items()) + list(look.items()):
            say("  " + differ.why(proj, q, v))
        differ.picture(f, proj, clip, res, dict(look, **res["differs"]))
        say("  %s" % f)
    elif os.path.exists(f):
        os.remove(f)
    parts = differ.unsettled(proj, res)[1]
    if parts:
        next_step(differ.advice([], parts, proj))
        return 1
    if "track_in" not in res or "track_out" not in res:
        next_step("look at work/align_%s.png: most dots must be green. Then run `r2c.py align` for the rest." % which[-1])
        return 0
    doubt = [q for q in ("in", "out") if res[q]["status"] == "warn"]
    if doubt:
        next_step("look closely at %s%s: align is not sure. Every outline must lie on the same edge of the real thing. If one does not, correct the points and run align again; if all do, go on with `r2c.py preview`." % (
            " and ".join("work/align_%s.png" % q for q in doubt), ", and at work/align_parts.png for %s" % ", ".join(look) if look else ""))
        return 0
    next_step("look at work/align_in.png and work/align_out.png: most dots must be green. %sLook at work/align_compare.png: what does the real thing have that the model lacks? It vanishes at the cut. Then run `r2c.py preview`." % (
        "Look at %s in work/align_parts.png: off at one cut. " % ", ".join(look) if look else ""))
    return 0
