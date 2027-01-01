"""Pictures for choosing the cuts and the matching points: `r2c.py frames` and `r2c.py parts`."""
import os

import numpy as np

from .footage import Clip
from .meshio import landmarks, round_axes, round_outline
from .raster import Camera, draw, line_picture
from .util import font, next_step, save_png, say, sheet, to_u8

PALETTE = [(255, 99, 71), (64, 156, 255), (255, 190, 0), (70, 220, 120), (214, 102, 255), (0, 220, 220), (255, 130, 200), (190, 200, 90)]


def frames(proj_work, start=None, end=None, at=None, box=None, count=24, out=None):
    clip = Clip(proj_work)
    fps = float(clip.fps)
    if at is not None:
        return one(clip, clip.frame_at(at), box, out or os.path.join(proj_work, "frame.png"))
    a = clip.frame_at(start) if start is not None else 0
    b = clip.frame_at(end) if end is not None else clip.n - 1
    ks = np.unique(np.linspace(a, b, min(count, b - a + 1)).round().astype(int))
    w = 480
    size = (w, int(round(w * clip.h / clip.w / 2)) * 2)
    step = max(1, (b - a) // 400)                                        # how much moves, how sharp it is
    prev, mot, sharp, idx = None, [], [], []
    for k, x in zip(range(a, b + 1), clip.stream(a, b + 1, size)):
        if (k - a) % step and k not in ks:
            continue
        g = x[..., 1].astype(np.float32) / 65535
        mot.append(0.0 if prev is None else float(np.abs(g - prev).mean()) * 255 / max(1, k - idx[-1]))
        sharp.append(float(np.abs(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]).mean()) * 1000)
        idx.append(k)
        prev = g
        if k in ks:
            save = clip.look.view(clip.look.decode(x))
            ks = [(k, save) if (not isinstance(q, tuple) and q == k) else q for q in ks]
    pos = {k: i for i, k in enumerate(idx)}
    tiles = [(im, "%.2f s  #%d  move %.1f  sharp %.0f" % (k / fps, k, mot[pos[k]], sharp[pos[k]])) for k, im in ks]
    out = out or os.path.join(proj_work, "frames.png")
    save_png(out, sheet(tiles, cols=4, width=1760, label_size=17))
    say("  %s" % out)
    return out


def ruled(a, x=0, y=0):
    """A picture, enlarged, with rulers. (x, y): where its top left pixel sits in the whole picture."""
    from PIL import Image, ImageDraw
    h, w = a.shape[:2]
    s = min(1600 / w, 1100 / h)
    im = Image.fromarray(a).resize((round(w * s), round(h * s)), Image.LANCZOS if s < 3 else Image.BICUBIC)
    pad = 44
    o = Image.new("RGB", (im.width + pad, im.height + pad), (22, 22, 24))
    o.paste(im, (pad, pad))
    d = ImageDraw.Draw(o, "RGBA")
    step = next(q for q in (5, 10, 20, 25, 50, 100, 200, 250, 500) if q * s >= 62)
    for v in range((x + step - 1) // step * step, x + w, step):           # a pixel's centre sits half a pixel in
        X = pad + (v - x + 0.5) * s
        d.line([X, pad - 8, X, o.height], fill=(255, 255, 255, 60), width=1)
        d.text((X, 8), str(v), font=font(17), fill=(255, 230, 120), anchor="ma")
    for v in range((y + step - 1) // step * step, y + h, step):
        Y = pad + (v - y + 0.5) * s
        d.line([pad - 8, Y, o.width, Y], fill=(255, 255, 255, 60), width=1)
        d.text((pad - 6, Y), str(v), font=font(16), fill=(255, 230, 120), anchor="rm")
    return o


def one(clip, k, box, out):
    """One frame, or a magnified piece of it, with rulers in full-size pixels."""
    x, y, w, h = [int(round(v)) for v in (box or (0, 0, clip.w, clip.h))]
    x, y = max(0, min(x, clip.w - 20)), max(0, min(y, clip.h - 20))
    w, h = min(w, clip.w - x), min(h, clip.h - y)
    save_png(out, ruled(to_u8(clip.screen(k)[y:y + h, x:x + w]), x, y))
    say("  %s  (frame %d, %.3f s; x %d-%d, y %d-%d; the numbers on the rulers are full-size pixels)" % (out, k, k / float(clip.fps), x, x + w, y, y + h))
    return out


def shaded(proj, cam, free, number_parts=None, hide=()):
    """Simple shaded drawing of the model with numbered points. hide: numbers of the parts to leave out."""
    from PIL import Image, ImageDraw
    ms = proj.meshes(free, skip=hide)
    b = draw(cam, ms, cull=proj.cull())
    L = line_picture(cam, b)
    n = b.normal()
    col = np.array([np.clip(0.25 + 0.75 * np.sqrt(p.color), 0.2, 0.92) for p in proj.parts] + [[0.93, 0.93, 0.94]], np.float32)
    lit = 0.45 + 0.55 * np.clip(n @ np.array([-0.35, -0.55, -0.76]), 0, 1)
    a = col[b.part] * np.where(b.part >= 0, lit, 1)[..., None]
    a[L == 2] *= 0.55
    a[L == 1] *= 0.25
    im = Image.fromarray(to_u8(a))
    d = ImageDraw.Draw(im)
    M = proj.matrices(free)
    shown, boxes = [], []
    names = [p.name for p in proj.parts if number_parts is None or p.name in number_parts]
    for i, p in enumerate(proj.parts):
        if i in hide or (number_parts is not None and p.name not in number_parts):
            continue
        c = PALETTE[names.index(p.name) % len(PALETTE)]
        k = 0
        for j, o in enumerate(landmarks(p.V, p.F)):
            X = M[i, :3, :3] @ o["xyz"] + M[i, :3, 3]
            (x, y), z = cam.project(X)
            if not (8 < x < cam.w - 30 and 8 < y < cam.h - 20):
                continue
            q = b.z[max(0, int(y) - 2):int(y) + 3, max(0, int(x) - 2):int(x) + 3]
            deep = o["kind"] == "circle"                                 # the centre of a hole is not on the surface
            if z > q.max() * (1.03 if deep else 1.006):
                continue
            box = (x + 5, y - 8, x + 5 + 9 * len(str(j)), y + 8)
            if any(box[0] < r[2] and r[0] < box[2] and box[1] < r[3] and r[1] < box[3] for r in boxes) or k >= 22:
                continue
            boxes.append(box)
            k += 1
            if o["kind"] == "circle":
                d.ellipse([x - 3, y - 3, x + 3, y + 3], outline=c, width=2)
            else:
                d.line([x - 4, y, x + 4, y], fill=c, width=2)
                d.line([x, y - 4, x, y + 4], fill=c, width=2)
            d.text((x + 6, y), str(j), font=font(15), fill=c, anchor="lm", stroke_width=2, stroke_fill=(10, 10, 12))
            shown.append((p.name, j, o))
    y = 6
    for i, p in enumerate(proj.parts):
        if i in hide or (number_parts is not None and p.name not in number_parts):
            continue
        d.text((8, y), p.name, font=font(17), fill=PALETTE[names.index(p.name) % len(PALETTE)], stroke_width=2, stroke_fill=(10, 10, 12))
        y += 20
    return np.asarray(im), shown


def view_camera(proj, az, el, w=1100, h=760):
    """A camera at azimuth az (0 = from -y, 90 = from +x, seen from above counter-clockwise) and elevation el."""
    up = proj.up
    a = np.cross(up, [1.0, 0, 0]) if abs(up[0]) < 0.9 else np.cross(up, [0, 1.0, 0])
    front = -a / np.linalg.norm(a)                                        # for up = z this is -y
    right = np.cross(up, front) * 1.0
    A, E = np.radians(az), np.radians(el)
    d = np.cos(E) * (np.cos(A) * front + np.sin(A) * right) + np.sin(E) * up
    dist = 2.4 * proj.size
    c = Camera.look_at(proj.center + d * dist, proj.center, up, 1.0, w, h)
    P = np.concatenate([p.V[::max(1, len(p.V) // 400)] for p in proj.parts])
    q = c.project(P)[0] - [c.cx, c.cy]                                    # fill the picture
    lo, hi = q.min(0), q.max(0)
    c.f = 0.86 * min(w / max(hi[0] - lo[0], 1e-9), h / max(hi[1] - lo[1], 1e-9))
    c.cx, c.cy = c.cx - c.f * (lo[0] + hi[0]) / 2, c.cy - c.f * (lo[1] + hi[1]) / 2
    return c


def _axis_text(p, text):
    """Lines this part is round about, as text for project.json: its outline (a gear, a wheel), and its biggest hole or shaft."""
    g = round_axes(landmarks(p.V, p.F))
    o = round_outline(p.V, [q["dir"] for q in g[:3]] + list(np.eye(3)))
    out = []
    for what, q in (("outline", o), ("hole or shaft", g[0] if g else None)):
        if q is None or (out and abs(q["dir"] @ o["dir"]) > 0.9995 and np.linalg.norm(np.cross(q["at"] - o["at"], o["dir"])) < 0.01 * o["r"]):
            continue
        i = int(np.argmax(np.abs(q["dir"])))
        d = "xyz"[i] if abs(q["dir"][i]) > 0.9999 else "[%s]" % ", ".join("%.4f" % v for v in q["dir"])
        out.append("%s through [%s] (%s)" % (d, ", ".join(text(v, 1) for v in q["at"]), what))
    return ", ".join(out) or "-"


def _names(proj, a, cam, free, hide=()):
    """Write the name of every visible part on the picture."""
    from PIL import Image, ImageDraw
    im = Image.fromarray(a)
    d = ImageDraw.Draw(im)
    b = draw(cam, proj.meshes(free, skip=hide), cull=proj.cull())
    used = []
    for i in np.argsort([-int((b.part == i).sum()) for i in range(len(proj.parts))]):
        y, x = np.nonzero(b.part == i)
        if len(y) < 30:
            continue
        k = np.argmin((x - np.median(x)) ** 2 + (y - np.median(y)) ** 2)
        n, (X, Y) = proj.parts[i].name, (int(x[k]), int(y[k]))
        L = d.textlength(n, font=font(15))
        for dy in (0, 18, -18, 36, -36, 54, -54, 72, -72):
            q = (X - L / 2 - 2, Y + dy - 9, X + L / 2 + 2, Y + dy + 9)
            if not any(q[0] < r[2] and r[0] < q[2] and q[1] < r[3] and r[1] < q[3] for r in used):
                break
        used.append(q)
        if dy:
            d.line([X, Y, X, Y + dy], fill=PALETTE[i % len(PALETTE)], width=1)
        d.text((X, Y + dy), n, font=font(15), fill=PALETTE[i % len(PALETTE)], anchor="mm", stroke_width=2, stroke_fill=(10, 10, 12))
    return np.asarray(im)


def _pick(proj, a, cam, free, hide, xy):
    """The places on the model at these pixels, and the picture with a ring at each."""
    from PIL import Image, ImageDraw
    b, im = draw(cam, proj.meshes(free, skip=hide), cull=proj.cull()), Image.fromarray(a)
    d = ImageDraw.Draw(im)
    say("  places on the model (write them as [x, y, z] into align.in.points):")
    for n, (x, y) in enumerate(xy):
        q, name = b.point(cam, x, y), chr(65 + n % 26) + ("" if n < 26 else str(n // 26))
        if q is None:
            say("    %-3s %g %g  nothing there" % (name, x, y))
            continue
        p = proj.parts[q[0]]
        say("    %-3s %g %g  %s  [%s]%s" % (name, x, y, p.name, ", ".join(proj.length(v) for v in q[1]), "   this part moves; take a fixed one" if proj.moving[q[0]] else ""))
        for r, c in ((6, (10, 10, 12)), (5, (255, 190, 0))):
            d.ellipse([x - r, y - r, x + r, y + r], outline=c, width=2)
        d.text((x + 9, y), name, font=font(17), fill=(255, 190, 0), anchor="lm", stroke_width=2, stroke_fill=(10, 10, 12))
    return np.asarray(im)


def parts(proj, view=None, only=None, angles=None, names=False, hide=None, pick=None):
    """angles: {axis: [value, …]}; several values make one picture per position, side by side. pick: pixels [(x, y), …], [] = only rulers."""
    from .plan import pick_parts
    hide = pick_parts(proj, hide) if hide else ()
    steps = max([len(v) for v in (angles or {}).values()] or [1])
    each = [{k: float(v[min(i, len(v) - 1)]) for k, v in (angles or {}).items()} for i in range(steps)]
    free, text = each[0], proj.length
    out = os.path.join(proj.work, "parts.png")
    if steps > 1:
        cols = 2 if steps in (2, 4) else 3
        c = view_camera(proj, *(view or (30, 20)), 1000, 690)
        draw_one = lambda q: shaded(proj, c, q, [], hide)[0]
        save_png(out, sheet([(_names(proj, draw_one(q), c, q, hide) if names else draw_one(q), ", ".join("%s = %g" % x for x in q.items())) for q in each], cols=cols, width=min(1950, 950 * cols)))
        todo = "every shaft has to stay in its bearing, every rod in its guide, teeth in gaps. If one does not, correct `axes`; --hide PART … takes away what is in front."
    elif view and names:
        c = view_camera(proj, *view)
        save_png(out, _names(proj, shaded(proj, c, free, [], hide)[0], c, free, hide))
        todo = "run it again without --names (and with --only PART …) to get the numbered points."
    elif view:
        c = view_camera(proj, *view)
        a, shown = shaded(proj, c, free, only if only or pick is None else (), hide)
        if shown:
            say("  points (use them as \"part#number\" in align.in.points):")
        for name, j, o in shown:
            say("    %s#%d  %s  [%s]%s" % (name, j, o["kind"], ", ".join(text(v, 1) for v in o["xyz"]), "  r=" + text(o["r"], 1) if o["r"] else ""))
        few = pick is None and sum(not proj.moving[proj.part_index(q[0])] for q in shown) < 6
        if pick:
            a = _pick(proj, a, c, free, hide, pick)
        save_png(out, ruled(a) if few or pick is not None else a)
        todo = "open work/parts.png next to the real frame (`r2c.py frames --at in`), and write at least 6 matching points into align.in.points."
        if few or pick == []:
            todo = ("there are few corners and holes on fixed parts in this view. " if few else "") + "Read places you can also find in the real frame off the rulers of work/parts.png, and get their [x, y, z] with `r2c.py parts --view %g %g --pick X Y X Y …`." % tuple(view)
    else:
        tiles = []
        for el in (20, 50):
            for az in range(0, 360, 90) if el == 50 else range(-45, 315, 90):
                c = view_camera(proj, az, el, 720, 500)
                tiles.append((shaded(proj, c, free, [], hide)[0], "--view %d %d" % (az, el)))
        save_png(out, sheet(tiles, cols=4, width=1900, label_size=18))
        say("  %d parts, size %s" % (len(proj.parts), " x ".join(text(v) for v in proj.hi - proj.lo)))
        say("    %-16s %-22s %-26s %-12s %s" % ("part", "size", "middle", "moves with", "round about (a hint for axes: dir, at)"))
        for p, m in zip(proj.parts, proj.moving):
            lo, hi = p.V.min(0), p.V.max(0)
            say("    %-16s %-22s %-26s %-12s %s%s" % (p.name, " x ".join(text(v) for v in hi - lo), "[%s]" % ", ".join(text(v) for v in (lo + hi) / 2),
                                                 str(p.axis or p.morph[1]) if m else "fixed", _axis_text(p, text), "" if p.closed else "   (not a closed solid)"))
        todo = "choose the view that looks most like the video, then run `r2c.py parts --view AZ EL` to get the numbered points."
    say("  %s" % out)
    next_step(todo)
    return out
