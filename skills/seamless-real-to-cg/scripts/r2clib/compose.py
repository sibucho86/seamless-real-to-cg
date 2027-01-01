"""Put everything together: footage, photo on the shapes, CG, text and sound -> finished video."""
import hashlib
import json
import multiprocessing
import os
import subprocess
import time
import wave

import numpy as np

from . import exr, shade
from .footage import Clip
from .photo import Photo
from .plan import Plan
from .project import Project
from .util import R2CError, ffmpeg, font, memory_gb, ramp, say, to_u8


def drawn(proj, cam, scale):
    """The camera of a CG picture. look.size makes the CG smaller (or larger) than the video; a draft is small enough already."""
    c = cam.scaled(scale * (float(proj.c["look"]["size"]) if scale >= 1 else 1.0))
    c.w, c.h = c.w // 2 * 2, c.h // 2 * 2
    return c


class Mixer:
    """Makes the finished pictures (screen values 0-1) one by one."""

    def __init__(self, proj, source="blender", scale=1.0, cg_dir=None):
        self.p, self.clip = proj, Clip(proj.work)
        self.plan = pl = Plan(proj, self.clip, quiet=True)
        self.light, self.source, self.scale = shade.Light(proj, final=source == "blender"), source, scale
        self.cg_dir = cg_dir or os.path.join(proj.work, "cg")
        c = pl.cams[0].scaled(scale)
        self.w, self.h = c.w // 2 * 2, c.h // 2 * 2
        self.total = pl.a + pl.N + self.clip.n - pl.b - pl.F
        self.size = None if (self.w, self.h) == (self.clip.w, self.clip.h) else (self.w, self.h)
        self._photo = {}
        self.exposure = np.exp(np.log(max(self.light.exposure[1], 1e-3)) * ramp(pl.n, pl.F, pl.N - pl.F))
        self.tracks = [self._track(e) for e in pl.labels]

    # ------------------------------------------------------------ what is shown when

    def where(self, j):
        """Output frame j -> ("real", source frame) or ("cg", n)."""
        pl = self.plan
        if j < pl.a:
            return "real", j
        if j < pl.a + pl.N:
            return "cg", j - pl.a
        return "real", pl.b + pl.F + j - pl.a - pl.N

    def photo(self, n):
        key = "in" if self.plan.from_in[n] else "out"
        if key not in self._photo:
            self._photo[key] = self.load_photo(key)
        return self._photo[key]

    def _photo_file(self, key):
        A = self.plan.A
        mark = hashlib.sha1(json.dumps([A[key], A["track_" + key], self.scale, self.p.c["align"]["exclude"], self.p.stamp()], sort_keys=True).encode()).hexdigest()[:16]
        return os.path.join(self.p.work, "photo", "%s_%s.npz" % (key, mark))

    def load_photo(self, key):
        f = self._photo_file(key)
        if os.path.isfile(f):
            return Photo.load(f, self.p)
        ph = Photo(self.p, self.clip, self.plan.A[key], self.plan.A["track_" + key], self.scale)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        for old in os.listdir(os.path.dirname(f)):                      # only the newest one of this seam is of use
            if old.startswith(key + "_") and old.endswith(".npz"):
                os.remove(os.path.join(os.path.dirname(f), old))
        ph.save(f)
        return ph

    def moments(self, n):
        """Moments inside frame n that are averaged: for smooth edges, and so that fast parts are as blurred as in the footage."""
        pl, s, quick = self.plan, self.p.c["look"]["shutter"], self.source == "quick"
        k = int(np.clip(np.ceil(pl.motion_px(n) * self.scale * s / 1.6), 1, 2 if quick else 8)) if s else 1
        each = 1 if quick else -(-4 // k)                               # at least four pictures
        return [float(np.clip(n + s * ((i + 0.5) / k - 0.5), 0, pl.N - 1)) for i in range(k) for _ in range(each)]

    def cg(self, n):
        """The drawn picture (linear), without the photo."""
        if self.source == "quick":
            return shade.preview(self.plan, n, self.scale, self.light)[:self.h, :self.w]
        f = os.path.join(self.cg_dir, "%05d.exr" % n)
        if not os.path.isfile(f):
            raise R2CError("CG picture %d has not been drawn yet." % n, "Run `r2c.py build render` until it says that all pictures are done.")
        a, c = exr.read(f), drawn(self.p, self.plan.cams[0], self.scale)
        if a.shape[:2] != (c.h, c.w):
            raise R2CError("The CG pictures were drawn in another size.", "Run `r2c.py build render` again.")
        if (c.w, c.h) != (self.w, self.h):
            from PIL import Image
            a = np.stack([np.asarray(Image.fromarray(np.ascontiguousarray(a[..., i])).resize((self.w, self.h), Image.BICUBIC)) for i in range(3)], -1).clip(0)
        return a

    def linear(self, n, photo=True):
        """CG frame n with the photo on it, as linear light."""
        pl = self.plan
        out = self.clip.look.soften(self.cg(n) * np.float32(self.exposure[n]))
        if photo and pl.photo[n] > 0:
            views, morph = [], any(p.morph for p in self.p.parts)
            for x in self.moments(n):
                vals = self.p.axes.values(pl.at(x, True)) if morph else None
                views.append((pl.camera(x).scaled(self.scale), pl.pose(x, True), [p.shape(vals) for p in self.p.parts] if morph else None))
            c, w = self.photo(n).paint(views, pl.ghost[n])
            c, w = c[:self.h, :self.w], w[:self.h, :self.w]
            a = (w * np.float32(pl.photo[n]))[..., None]
            out = out * (1 - a) + c * a
        return out

    def screen(self, j):
        """Finished picture of output frame j without text."""
        kind, n = self.where(j)
        if kind == "real":
            return self.clip.screen(n, self.size)
        pl = self.plan
        out = self.clip.look.view(self.linear(n)) if pl.real[n] < 0.999 else 0
        if pl.real[n] > 0:
            out = out * (1 - pl.real[n]) + self.clip.screen(pl.source(n), self.size) * pl.real[n]
        return np.asarray(out, np.float32)

    # ------------------------------------------------------------ text

    def _track(self, e):
        """Where a label points to, for every CG frame; the box follows slowly so that it stays readable."""
        pl, P = self.plan, np.zeros((self.plan.N, 2))
        for n in range(pl.N):
            X = e["X"] if e["i"] is None else pl.M[n, e["i"], :3, :3] @ e["X"] + pl.M[n, e["i"], :3, 3]
            P[n] = pl.cams[n].project(X)[0]
        k = max(1, int(0.35 * pl.fps))
        pad = np.pad(P, ((k, k), (0, 0)), "edge")
        g = np.hanning(2 * k + 3)[1:-1]
        slow = np.stack([np.convolve(pad[:, i], g / g.sum(), "valid") for i in range(2)], 1)
        return P * self.scale, slow * self.scale

    def text(self, img, n):
        """Draw labels and captions of CG frame n onto a picture."""
        from PIL import Image, ImageDraw
        pl, tx = self.plan, self.p.c["text"]
        on = [(e, t) for e, t in zip(pl.labels, self.tracks) if e["u"][n] > 0.003]
        cap = [e for e in pl.captions if e["u"][n] > 0.003]
        if not on and not cap:
            return img
        u = self.h / 1080 if self.w >= self.h else self.w / 1080         # sizes are given for a 1080 line picture
        accent = tuple(int(x) for x in to_u8(_screen(tx["accent"])))
        color = tuple(int(x) for x in to_u8(_screen(tx["color"])))
        size = 36 * u * tx["size"]
        for e, (P, slow) in on:
            a = float(e["u"][n])
            acc = accent if not e["color"] else tuple(int(x) for x in to_u8(_screen(e["color"])))
            la = Image.new("RGBA", (self.w * 2, self.h * 2), acc + (0,))
            d, f = ImageDraw.Draw(la), font(size * 2, tx["font"])
            x, y = P[n] * 2
            bx, by = (slow[n] + np.array(e["offset"]) * u) * 2
            l, t, r, b = d.multiline_textbbox((0, 0), e["text"], font=f, spacing=size * 0.5)
            px, py = 0.55 * size * 2, 0.32 * size * 2
            w, h = r - l + 2 * px, b - t + 2 * py
            m = 24 * u * 2
            x0 = float(np.clip(bx - (w if e["offset"][0] < 0 else 0), m, max(m, self.w * 2 - m - w)))
            y0 = float(np.clip(by - h / 2, m, max(m, self.h * 2 - m - h)))
            ex = x0 if x < x0 else x0 + w if x > x0 + w else x            # the line ends at the nearest side of the box
            ey = y0 + h / 2 if not x0 <= x <= x0 + w else (y0 if y < y0 else y0 + h)
            d.line([x, y, ex, ey], fill=acc + (255,), width=max(2, int(round(3 * u * 2))))
            q = 6 * u * 2
            d.ellipse([x - q, y - q, x + q, y + q], fill=acc + (255,), outline=(255, 255, 255, 255), width=max(1, int(1.5 * u * 2)))
            d.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=0.28 * size * 2, fill=(18, 20, 24, 205))
            d.rectangle([x0 + 0.28 * size * 2, y0 + h - 3 * u * 2, x0 + w - 0.28 * size * 2, y0 + h], fill=acc + (255,))
            d.multiline_text((x0 + px - l, y0 + py - t), e["text"], font=f, fill=color + (255,), spacing=size * 0.5, align="left")
            img = _over(img, la, a)
        for e in cap:
            la = Image.new("RGBA", (self.w * 2, self.h * 2), (0, 0, 0, 0))
            d, f = ImageDraw.Draw(la), font(size * 1.15 * 2, tx["font"])
            l, t, r, b = d.multiline_textbbox((0, 0), e["text"], font=f, spacing=size * 0.6, align="center")
            fit = min(1.0, 0.92 * self.w * 2 / max(1, r - l))
            if fit < 1:                                                  # too long for one line: make it smaller
                f = font(size * 1.15 * 2 * fit, tx["font"])
                l, t, r, b = d.multiline_textbbox((0, 0), e["text"], font=f, spacing=size * 0.6, align="center")
            px, py = 0.8 * size * 2, 0.42 * size * 2
            x0, y0 = self.w - (r - l) / 2, self.h * 2 * 0.945 - (b - t) - py
            d.rounded_rectangle([x0 - px, y0 - py, x0 + r - l + px, y0 + b - t + py], radius=0.35 * size * 2, fill=(18, 20, 24, 190))
            d.multiline_text((x0 - l, y0 - t), e["text"], font=f, fill=color + (255,), spacing=size * 0.6, align="center")
            img = _over(img, la, float(e["u"][n]))
        return img


def _screen(c):
    from .color import hex_lin, lin_to_srgb
    return lin_to_srgb(hex_lin(c))


def _over(img, layer, alpha):
    """Put a layer of twice the size on the picture."""
    box = layer.getbbox()
    if not box:
        return img
    x0, y0, x1, y1 = box[0] // 2 * 2, box[1] // 2 * 2, min(layer.width, box[2] // 2 * 2 + 2), min(layer.height, box[3] // 2 * 2 + 2)
    a = np.asarray(layer.crop((x0, y0, x1, y1)), np.float32) / 255
    a[..., :3] *= a[..., 3:]
    a = a.reshape((y1 - y0) // 2, 2, (x1 - x0) // 2, 2, 4).mean((1, 3))
    s = (slice(y0 // 2, y1 // 2), slice(x0 // 2, x1 // 2))
    img = img.copy()
    img[s] = img[s] * (1 - a[..., 3:] * alpha) + a[..., :3] * alpha
    return img


# ---------------------------------------------------------------- several processes

_M = None
TAGS = "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"                # newer ffmpeg takes the tags from the pictures


def _start(folder, source, scale, cg_dir):
    global _M
    _M = Mixer(Project(folder), source, scale, cg_dir)


def _build_photo(key):
    _M.load_photo(key)
    return key


def _finish(img, j):
    """8 bit with a little noise, so that smooth backgrounds do not show steps."""
    r = np.random.default_rng(j)
    noise = (r.random(img.shape[:2], np.float32) + r.random(img.shape[:2], np.float32) - 1)[..., None]
    return (np.clip(img * 255 + 0.5 + 0.6 * noise, 0, 255)).astype(np.uint8)


def _picture(job):
    j, variants = job
    img = _M.screen(j)
    kind, n = _M.where(j)
    out = []
    for text in variants:
        out.append(_finish(_M.text(img, n) if text and kind == "cg" else img, j).tobytes())
    return out


def workers(want=None, megapixels=2.1):
    """How many processes: what was asked for, or what the processor and the memory can carry."""
    want = want or int(os.environ.get("R2C_WORKERS", 0) or 0)
    n, gb = os.cpu_count() or 2, memory_gb() or 8
    return want or max(1, min(10 if megapixels < 1 else 6, n // 2 if megapixels < 1 else n // 3, int(0.6 * gb / (0.15 + 0.55 * megapixels))))


def pictures(proj, frames, source, scale, cg_dir, variants=(True,), count=None):
    """Finished pictures of the given output frames, in order, made by several processes."""
    frames = list(frames)
    k = min(count or 1, max(1, len(frames) // 4))
    if k <= 1:
        _start(proj.dir, source, scale, cg_dir)
        for j in frames:
            yield _picture((j, variants))
        return
    with multiprocessing.get_context("spawn").Pool(k, _start, (proj.dir, source, scale, cg_dir)) as pool:
        if proj.c["look"]["photo"]:
            pool.map(_build_photo, ["in", "out"], 1)
        for r in pool.imap(_picture, [(j, variants) for j in frames], max(1, min(12, len(frames) // (4 * k)))):      # neighbours together: reading goes faster
            yield r


# ---------------------------------------------------------------- sound

def _read_wav(path):
    with wave.open(path, "rb") as f:
        a = np.frombuffer(f.readframes(f.getnframes()), "<i2").reshape(-1, f.getnchannels()).astype(np.float32) / 32768
    return a if a.shape[1] == 2 else np.repeat(a[:, :1], 2, 1)


def _loop(seg, n, sr):
    """Repeat a piece of sound without audible joints."""
    x = min(len(seg) // 3, int(0.4 * sr))
    out, w = np.zeros((n + len(seg), 2), np.float32), np.sin(np.linspace(0, np.pi / 2, x, dtype=np.float32))[:, None]
    p = 0
    while p < n:
        s = seg.copy()
        if p:
            s[:x] *= w
        s[-x:] *= w[::-1]
        out[p:p + len(s)] += s
        p += len(s) - x
    return out[:n]


def soundtrack(mix, path):
    """Real sound at both ends; in the CG part a loop of the real room, a file, or silence. Returns the path or None."""
    p, pl, clip, c, sr = mix.p, mix.plan, mix.clip, mix.p.c["audio"], 48000
    src = os.path.join(p.work, "audio.wav")
    real = _read_wav(src) if os.path.isfile(src) else None
    if os.path.isfile(path):
        os.remove(path)
    if real is None and not c["file"]:
        return None
    at = lambda k: int(round(k / pl.fps * sr))
    n, a, e, f = at(mix.total), at(pl.a), at(pl.a + pl.N), at(pl.F)
    out = np.zeros((n, 2), np.float32)
    w = np.sin(np.linspace(0, np.pi / 2, f, dtype=np.float32))[:, None]
    if real is not None:
        h = real[:a + f].copy()
        if len(h) == a + f:
            h[a:] *= w[::-1]
        out[:len(h)] += h
        t = real[at(pl.b):at(pl.b) + n - (e - f)].copy()
        t[:f] *= w[:len(t[:f])]
        out[e - f:e - f + len(t)] += t
    bed = None
    if c["file"]:
        q = subprocess.run([ffmpeg(), "-v", "error", "-i", os.path.join(p.dir, c["file"]), "-f", "s16le", "-ac", "2", "-ar", str(sr), "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if q.returncode or not q.stdout:
            raise R2CError("The sound file could not be read: %s" % c["file"])
        bed = np.frombuffer(q.stdout, "<i2").reshape(-1, 2).astype(np.float32) / 32768
        bed = _loop(bed, e - a, sr) if len(bed) < e - a else bed[:e - a].copy()
    elif c["cg"] == "loop" and real is not None:
        t0, t1 = c["loop"] or max((max(0.0, pl.a / pl.fps - 2.0), pl.a / pl.fps), ((pl.b + pl.F) / pl.fps, min((pl.b + pl.F) / pl.fps + 2.0, clip.n / pl.fps)),
                                  key=lambda q: round(min(q[1] - q[0], 1.0), 2))      # just before the first cut; after the second one if there is too little
        seg = real[int(t0 * sr):int(t1 * sr)]
        if len(seg) > 0.3 * sr:
            bed = _loop(seg, e - a, sr)
        else:
            say("  note: there is too little real sound to repeat (%.1f s), so the CG part is silent. Set audio.loop to [from, to] in seconds, or audio.file" % (len(seg) / sr))
    if bed is not None:
        bed = bed * np.float32(10 ** (c["gain_db"] / 20))
        bed[:f] *= w
        bed[-f:] *= w[::-1]
        out[a:a + len(bed)] += bed
    m = np.abs(out).max()
    if m > 0.98:
        out *= 0.98 / m
    with wave.open(path, "wb") as g:
        g.setnchannels(2)
        g.setsampwidth(2)
        g.setframerate(sr)
        g.writeframes((out * 32767).astype("<i2").tobytes())
    return path


# ---------------------------------------------------------------- writing

class Writer:
    def __init__(self, path, w, h, fps, crf, sound=None, preset="slow"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path, self.tmp = path, path[:-4] + ".part.mp4"
        cmd = [ffmpeg(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (w, h), "-r", "%d/%d" % (fps.numerator, fps.denominator), "-i", "-"]
        if sound:
            cmd += ["-i", sound, "-c:a", "aac", "-b:a", "192k"]
        cmd += ["-vf", "scale=in_range=pc:out_range=tv:out_color_matrix=bt709:flags=accurate_rnd+full_chroma_int,format=yuv420p," + TAGS, "-c:v", "libx264",
                "-preset", preset, "-crf", str(crf), "-profile:v", "high", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-color_range", "tv", "-map_metadata", "-1", "-movflags", "+faststart", self.tmp]
        self.q = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)

    def put(self, b):
        try:
            self.q.stdin.write(b)
        except OSError:
            self.close()

    def close(self):
        try:
            self.q.stdin.close()
        except OSError:
            pass
        err = self.q.stderr.read().decode("utf-8", "replace")
        if self.q.wait():
            raise R2CError("ffmpeg could not write %s: %s" % (self.path, err.strip()[-600:]))
        os.replace(self.tmp, self.path)


def smaller(src, dst, long_side=1280, crf=25):
    """A light copy for phones and chats."""
    r = subprocess.run([ffmpeg(), "-v", "error", "-y", "-i", src, "-vf", "scale='if(gt(iw,ih),min(%d,iw),-2)':'if(gt(iw,ih),-2,min(%d,ih))':flags=lanczos,%s" % (long_side, long_side, TAGS),
                        "-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                        "-c:a", "aac", "-b:a", "128k", "-map_metadata", "-1", "-movflags", "+faststart", dst], stderr=subprocess.PIPE)
    if r.returncode:
        raise R2CError("ffmpeg could not write %s: %s" % (dst, r.stderr.decode("utf-8", "replace")[-400:]))


def movie(proj, outs, source="blender", scale=1.0, cg_dir=None, crf=17, preset="slow", every=1, count=None):
    """outs: {path: with text?}. every=2 uses every second frame only (same length, half the frame rate). Returns the Mixer."""
    mix = Mixer(proj, source, scale, cg_dir)
    if source == "blender":
        miss = [n for n in range(mix.plan.N) if not os.path.isfile(os.path.join(mix.cg_dir, "%05d.exr" % n))]
        if miss:
            raise R2CError("%d CG pictures are still missing." % len(miss), "Run `r2c.py build render` again; it goes on where it stopped.")
    sound = soundtrack(mix, os.path.join(proj.work, "sound.wav"))
    frames = range(0, mix.total, every)
    W = [Writer(p, mix.w, mix.h, mix.clip.fps / every, crf, sound, preset) for p in outs]
    t0 = last = None                                                    # the first picture takes long: the helpers have to start
    for i, r in enumerate(pictures(proj, frames, source, scale, cg_dir, tuple(outs.values()), workers(count, mix.w * mix.h / 1e6))):
        for w, b in zip(W, r):
            w.put(b)
        if t0 is None:
            t0 = last = time.time()
        if time.time() - last > 20:
            last = time.time()
            say("  %d of %d frames, about %.0f s left" % (i + 1, len(frames), (last - t0) / i * (len(frames) - i - 1)))
    for w in W:
        w.close()
    return mix
