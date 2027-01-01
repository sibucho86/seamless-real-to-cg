"""Is the 3D model what was filmed?

The outline as a whole can fit although one part is of another version: the rest outvotes it. So every part is looked at by
itself. Small differences are normal: real parts have play, prints shrink, and blur or a shadow can spoil one of the two
pictures. But if most of the outline of a part lies on no real edge at both cuts, it is another part than the filmed one, or
the real thing does not have it. `align` names these parts and draws work/align_parts.png; `preview` and `build` wait until
that is settled, or until the name stands in align.accept.
"""
import os

import numpy as np

from . import fit
from .raster import Camera, draw
from .util import R2CError, save_png, sheet, to_u8

ENOUGH = 300                                                              # only parts with that much visible outline are judged (pixels at 1920 wide)
POOR, GOOD = 0.5, 0.6                                                     # share of the outline on real edges: too little; fits
PLAY = 3.0, 0.015                                                         # what play can explain: degrees, and a shift as a share of the size of the model
SEAMS = ("in", "out")


def shares(S):
    """{part number: (share of its outline that lies on real edges, its visible length in pixels at 1920 wide)}"""
    O, b = fit.outline_points(S.cam, S.p, S.out, S.free, S.off, None, 20000)
    if O is None:
        return {}
    _, _, hit = fit.measure(O, S.frame.img[1.0], S.frame.ok[1.0], 5)
    w, free, out, area = np.where(O["fold"], 0.4, 1.0), np.isfinite(hit), {}, np.bincount(b.part[b.part >= 0].ravel(), minlength=len(S.p.parts))
    for i, n in O["count"].items():
        if area[i] < 60 * (S.frame.w / 1920) ** 2:                       # a thin plate seen from its edge has a long outline, and nothing in between
            continue
        mine = O["part"] == i
        m = mine & free                                                  # what hands and other things in align.exclude cover does not count
        if m.any():
            out[i] = float((hit[m] * w[m]).sum() / w[m].sum()), 2.0 * n * m.sum() / mine.sum() * 1920 / S.frame.w
    return out


def _with_play(S, i):
    """How well part i would fit if it sat a little beside its place: (share, turn in degrees, shift)."""
    name = S.p.names[i]
    T = fit.Solver(S.p.loosened([name]), S.frame, S.cam, S.free, S.off)
    try:
        T.refine(camera=False, loose=[name], only=[i], plan=((0.5, 8, 3.0, 8), (1.0, 5, 2.0, 5)), total=2500)
    except R2CError:                                                    # too little of it is in the picture for that
        return 0.0, 0.0, 0.0
    return (shares(T).get(i, (0.0, 0))[0],) + size_of(T.off[name])


def size_of(d):
    """An offset [turn (3, radians), shift (3)] as (degrees, length)."""
    return float(np.degrees(np.linalg.norm(d[:3]))), float(np.linalg.norm(d[3:]))


def _is_play(proj, turn, shift, times=1.0):
    return turn <= times * PLAY[0] and shift <= times * PLAY[1] * proj.size


def judge(S):
    """One seam: {part name: dict(share, length[, play])} for all parts that can be seen well enough. play: only for a poor one that fits once it may sit a little beside its place."""
    out = {}
    for i, (share, length) in shares(S).items():
        if length < ENOUGH:
            continue
        q = out[S.p.names[i]] = dict(share=share, length=round(length))
        if share < POOR and not S.p.parts[i].loose:
            better, turn, shift = _with_play(S, i)
            if better >= GOOD and _is_play(S.p, turn, shift, 1.5):       # one cut alone is measured roughly; `find` wants the other one to agree
                q["play"] = [round(better, 3), round(turn, 2), float("%.3g" % shift)]
    return out


def joints(proj, clip, res):
    """Do the driven parts stand and move as their joints say? Their angle is measured in the footage, without the joint, and compared.

    A wrong ratio, or a wrong sign, can fit at a cut by chance, so each part is followed a little away from the cut as well.
    Returns {axis: dict(off={seam: how much further the real part is}, moves=None or dict(seam, seconds, model, real))}, only for axes that differ.
    """
    from .track import exclude_mask
    out = {}
    for x, a in proj.axes.spec.items():
        only, off, got, u = [i for i, p in enumerate(proj.parts) if p.axis == x], {}, [], proj.unit(x)
        if not a["needs"] or not only:
            continue
        q, turn, held = proj.freed(x), a["kind"] == "turn", {proj.parts[i].loose for i in only} - {None}
        small = (2.5 + (PLAY[0] if held else 0)) * u                     # below that it is play, or the limit of what can be measured
        for key in SEAMS:
            s, t = res[key], res["track_" + key]
            if not any(proj.names[i] in s["judged"] for i in only) or s["frame"] not in t["frames"]:
                continue
            here, n = t["frames"].index(s["frame"]), len(t["frames"])
            d = 1 if n - 1 - here >= here else -1                        # towards the longer side
            free = [dict(s["angles"], **{k: v[j] for k, v in t["angles"].items()}) for j in range(n)]
            model = [proj.axes.values(f)[x] for f in free]
            js = [here]
            while 0 <= js[-1] + d < n and abs(model[js[-1]] - model[here]) < 32 * u:      # small steps, so that teeth are not mixed up
                j = js[-1] + d
                while 0 <= j + d < n and abs(model[j + d] - model[js[-1]]) <= 5 * u and (
                        abs(model[j] - model[js[-1]]) < 3 * u or (model[j + d] - model[j]) * (model[j] - model[js[-1]]) >= 0):      # the point where it turns back counts most
                    j += d
                js.append(j)
            js = js[:12]
            real, first, path, lost = model[here], None, [], True
            for m, j in enumerate(js):
                k = t["frames"][j]
                guess = real + (model[j] - model[js[m - 1]] if m else 0.0)
                S = fit.Solver(q, fit.Frame(clip.linear(k), exclude_mask(proj, clip, k), (0.5, 0.25)), Camera.from_json(t["cameras"][j]), dict(free[j], **{x: guess}),
                               {g: np.array(s["offsets"][g] if g in held else v[j]) for g, v in t["offsets"].items()})
                cand = fit.search_angle(S, x, near=guess, span=12 if m else 24) + ([] if m else fit.search_angle(S, x, period=360 if turn else None))
                cand = [(v, w + 360 * round((guess - w) / 360) if turn else w) for v, w in cand]
                if not cand:
                    break                                                # it went behind something
                best = max(cand)[0]
                v, real = min((c for c in cand if c[0] >= best - 0.05), key=lambda c: abs(c[1] - guess))         # much looks alike: the nearest one
                if first is None:
                    now, share = S.score(0.5, only=only, total=2500), max(s["judged"].get(proj.names[i], {}).get("share", 0) for i in only)
                    if abs(real - guess) > small and v - now > 0.1:      # it fits better elsewhere, but does it fit there?
                        F = fit.Solver(q, fit.Frame(clip.linear(k), exclude_mask(proj, clip, k)), S.cam, dict(free[j], **{x: real}), S.off)
                        new, old = shares(F), shares(fit.Solver(q, F.frame, F.cam, dict(free[j], **{x: guess}), F.off))
                        there, seen = max([new.get(i, (0, 0))[0] for i in only]), [sum(v.get(i, (0, 0))[1] for i in only) for v in (new, old)]
                        if there > max(GOOD, share + 0.1) and seen[0] > 0.7 * seen[1]:       # not merely hidden there
                            off[key], share = real - guess, there
                    elif abs(real - guess) > 6 * u:
                        real = guess
                    first = v, real
                    if share < GOOD:
                        break                                            # another shape: its movement cannot be measured with this one
                if v < 0.7 * first[0]:
                    break                                                # lost: a hand, or blur
                path.append((model[j] - model[here], real - first[1], k))
            else:
                lost = False
            path = path[:-1] if lost else path                           # the last one before it was lost may be off already
            if path:
                should, did, k = max(path, key=lambda q: max(abs(q[0]), abs(q[1])))      # the far end: something that goes to and fro is back at the start in the end
                if max(abs(should), abs(did)) > 6 * u if not lost else max(abs(should), abs(did), abs(did - should)) > 12 * u:      # a piece that breaks off early says little
                    got.append(dict(seam=key, seconds=(k - s["frame"]) / float(clip.fps), model=should, real=did))
        ratio = [g["real"] / g["model"] if abs(g["model"]) > 1e-9 else np.inf for g in got]
        moves = None
        if got and all(abs(g["real"] - g["model"]) > max(small, 0.12 * abs(g["model"])) for g in got) and len({r > 1 for r in ratio}) == 1:
            moves = {k: v if k == "seam" else round(v, 6) for k, v in max(got, key=lambda g: abs(g["model"])).items()}
        if off or moves:
            out[x] = dict(off={k: round(v, 6) for k, v in off.items()}, moves=moves)
    return out


def add_joints(proj, clip, res):
    """Put what `joints` finds into res["differs"] (or into res["look"], if only one cut speaks for it)."""
    for x, g in joints(proj, clip, res).items():
        for p in proj.parts:
            k = next((k for k in list(g["off"]) + list(SEAMS) if p.name in res[k]["judged"]), None)
            if p.axis == x and k:
                stop = g["moves"] or len(g["off"]) == len(SEAMS)          # a movement is measured over many pictures; a place at one cut may be a mistake
                res["look"].pop(p.name, None)
                (res["differs"] if stop else res["look"])[p.name] = dict(res[k]["judged"][p.name], seam=k, play=None, bent=None, axis=x, joint=g)


def find(proj, res):
    """Both seams together: (parts that fit at neither, parts that are off at one of them), each as {part: dict(share, seam, play, bent, joint)}.

    Only the first ones stop the work. One seam alone can be spoilt by blur or a shadow, so there it is enough to look.
    """
    out, look = {}, {}
    for name in sorted({n for k in SEAMS if k in res for n in res[k].get("judged", {})}):
        q = {k: res[k]["judged"][name] for k in SEAMS if k in res and name in res[k].get("judged", {})}
        g = proj.parts[proj.part_index(name)].loose
        bent = {j: size_of(np.array(res[j]["offsets"][g])) for j in q if g and g in res[j]["offsets"]}
        bent = {j: b for j, b in bent.items() if not (b[0] <= 2 * PLAY[0] and b[1] <= 2 * PLAY[1] * proj.size)}
        poor = [j for j, v in q.items() if v["share"] < POOR]
        off = [j for j in q if j in poor or j in bent]
        if off:
            k = max(off, key=lambda j: q[j]["length"])
            play = [q[j].get("play") for j in poor]
            play = q[k].get("play") if all(play) and any(_is_play(proj, *v[1:]) for v in play) else None
            (out if len(off) == len(SEAMS) else look)[name] = dict(
                share=q[k]["share"], length=q[k]["length"], seam=k, seams={j: v["share"] for j, v in q.items()}, play=play,
                bent=max(bent.values()) if bent else None, joint=None)
    return out, look


def why(proj, name, q):
    """One finding as a sentence."""
    if q["joint"]:
        x, off, g = q["axis"], q["joint"]["off"], q["joint"]["moves"]
        turn, r = proj.axes.spec[x]["kind"] == "turn", proj.axes.spec[x]["ratio"]
        size = lambda v: proj.value(x, v) + (" deg" if turn else "")
        if g:
            return "%s moves differently than in the footage: from cut.%s to %.2f s %s it, it %s %s in the model and %s in the footage. The footage is right%s" % (
                name, g["seam"], abs(g["seconds"]), "before" if g["seconds"] < 0 else "after", "turns by" if turn else "moves by", size(g["model"]), size(g["real"]),
                ": a `ratio` of about %.2f would fit axis %s" % (float(r) * g["real"] / g["model"], x) if r and abs(g["model"]) > proj.unit(x) else ", so look at the formula or the curve of axis %s" % x)
        same = len(off) == 2 and abs(off["in"] - off["out"]) < 2.5 * proj.unit(x)
        return "%s stands elsewhere than its joint says: %s. The footage is right, so correct %s of axis %s" % (
            name, " and ".join("%s further at cut.%s" % (size(d), k) for k, d in off.items()), "`offset`" if same else "`offset` or `ratio`, or the formula,", x)
    if q["bent"]:
        return "%s had to be turned by %.1f deg and shifted by %s to lie on the picture. That is more than play" % (name, q["bent"][0], proj.length(q["bent"][1], 1))
    at = lambda poor: ["%.0f %% at cut.%s" % (100 * v, k) for k, v in q["seams"].items() if (v < POOR) == poor]
    return "%s does not match the picture: only %s of its outline lies on real edges%s%s" % (
        name, " and ".join(at(True)), " (but %s)" % at(False)[0] if at(False) else "", "; it would be %.0f %% with a turn of %.1f deg and a shift of %s" % (
            100 * q["play"][0], q["play"][1], proj.length(q["play"][2], 1)) if q["play"] else ", and a little play does not explain it")


def unsettled(proj, res):
    """(seams that failed, parts that differ), without those that were agreed to in align.accept."""
    ok = proj.c["align"]["accept"]
    return [k for k in SEAMS if res.get(k, {}).get("status") == "fail" and k not in ok], {n: q for n, q in res.get("differs", {}).items() if n not in ok}


def agreed(proj, res):
    """What was let through by hand, as text."""
    ok = proj.c["align"]["accept"]
    return ["the whole picture at cut.%s" % k for k in SEAMS if res.get(k, {}).get("status") == "fail" and k in ok] + \
           ["%s (%.0f %%)" % (n, 100 * q["share"]) for n, q in res.get("differs", {}).items() if n in ok]


def advice(seams, parts, proj):
    """What to do now, as one text."""
    if seams:
        k = seams[0]
        return ("look at work/align_%s.png. First check what you can correct: points on the wrong corner, `up`, parts that are not in their place, the angle of the crank, a hand in the picture. "
                "If all of that is right and the outlines still do not lie on the real thing, then the model is not what was filmed: make no video, show the user this picture, and ask for the right 3D files or "
                "for other footage. (Only if every outline lies on its edge and is just hard to see, dark on dark: \"accept\": [\"%s\"] under `align`.)" % (k, k))
    joint = [n for n, q in parts.items() if q["joint"]]
    play, other = [n for n, q in parts.items() if q["play"] and n not in joint], [n for n, q in parts.items() if not q["play"] and n not in joint]
    out = []
    if joint:
        out.append("correct the joint of %s in project.json (work/align_parts.png shows where it is), so that the model moves like the real thing, and run align again. If no value fits, the model is "
                   "another version: ask the user." % ", ".join(joint))
    if play:
        out.append("%set \"loose\": true on %s, because real parts have play, and run align again." % ("Then s" if out else "s", ", ".join(play)))
    if other:
        out.append("%sopen work/align_parts.png and compare %s with the real picture. Is it in its place, and is its joint right? Otherwise correct that. Does the real thing not have it? If it is small, or was "
                   "plainly taken off for filming, take it out of `parts` and tell the user; if not, ask first. "
                   "Is the real one another version, or is something missing in the model that covers it? Stop here, show the user this picture, and ask for the right file. If there is none and the user "
                   "agrees that it changes its shape at the cuts, or if its outline is right and only hard to see (dark on dark), write \"accept\": [%s] under `align`. Until then `preview` and `build` do not start."
                   % ("Then " if out else "", ", ".join(other), ", ".join("\"%s\"" % n for n in other)))
    return " ".join(out)


def side_by_side(path, proj, clip, res):
    """The real picture next to the model from the same camera. What does one of them show that the other does not have?"""
    from .pictures import shaded
    tiles = []
    for k in SEAMS:
        if k in res:
            tiles += [(clip.screen(res[k]["frame"]), "cut.%s: the real picture" % k), (shaded(proj, Camera.from_json(res[k]["camera"]), res[k]["angles"], ())[0], "the model from the same side")]
    save_png(path, sheet(tiles, cols=2, width=1900, label_size=20))


def picture(path, proj, clip, res, differs):
    """A row for every part in question: the real picture, the outline of the model on it, and the model from the same side."""
    from PIL import Image, ImageDraw
    from .pictures import shaded
    tiles = []
    for name, q in sorted(differs.items(), key=lambda x: -x[1]["length"])[:8]:
        i, s = proj.part_index(name), res[q["seam"]]
        cam, off = Camera.from_json(s["camera"]), {k: np.array(v) for k, v in s["offsets"].items()}
        y, x = np.nonzero(draw(cam, proj.meshes(s["angles"], off), cull=proj.cull()).part == i)
        if not x.size:
            continue
        w = int(max(1.6 * (x.max() - x.min()), 2.1 * (y.max() - y.min()), cam.w / 6))
        h, x0, y0 = w * 3 // 4, int(x.max() + x.min() - w) // 2, int(y.max() + y.min()) // 2 - w * 3 // 8

        def cut(a):
            out = np.full((h, w, 3), 24, np.uint8)                       # the box may reach over the rim of the picture
            X, Y = max(0, -x0), max(0, -y0)
            b = a[max(0, y0):max(0, y0 + h), max(0, x0):max(0, x0 + w)]
            out[Y:Y + b.shape[0], X:X + b.shape[1]] = b
            return Image.fromarray(out).resize((640, 480), Image.BICUBIC)
        real = to_u8(clip.screen(s["frame"]))
        S = fit.Solver(proj, fit.Frame(clip.linear(s["frame"])), cam, s["angles"], off)
        O, _ = fit.outline_points(cam, proj, S.out, S.free, S.off, [i], 4000)
        hit = fit.measure(O, S.frame.img[1.0], S.frame.ok[1.0], 5)[2]
        im = cut(to_u8(clip.screen(s["frame"]) * 0.72 + 0.1))
        d = ImageDraw.Draw(im)
        for (u, v), good in zip((O["p"] + 0.5 - [x0, y0]) * 640 / w, hit > 0.5):
            d.ellipse([u - 1.7, v - 1.7, u + 1.7, v + 1.7], fill=(40, 230, 90) if good else (255, 40, 40))
        tiles += [(np.asarray(cut(real)), "%s: the real picture at cut.%s" % (name, q["seam"])),
                  (np.asarray(im), "its outline in the model: %.0f %% on real edges (green)" % (100 * q["share"])),
                  (np.asarray(cut(shaded(proj, cam, s["angles"], ())[0])), "the model from the same side")]
    if tiles:
        save_png(path, sheet(tiles, cols=3, width=1800, label_size=18))
    elif os.path.exists(path):                                          # nothing of them is in the picture: no old one in its place
        os.remove(path)
