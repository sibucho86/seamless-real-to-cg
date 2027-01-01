"""Read the footage. The original file is never changed.

`ingest` makes a working copy with a constant frame rate, upright, in the output size and lossless. From then on
"frame k" means the same picture in every step, whatever the phone wrote (variable frame rate, rotation flags ...).
"""
import hashlib
import json
import os
import subprocess
from fractions import Fraction

import numpy as np

from .color import Look, luma
from .util import R2CError, ffmpeg, ffprobe, read_json, say, write_json

COMMON_FPS = [Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30), Fraction(48),
              Fraction(50), Fraction(60000, 1001), Fraction(60), Fraction(120)]


def probe(path):
    r = subprocess.run([ffprobe(), "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode:
        raise R2CError("ffprobe could not read %s: %s" % (path, r.stderr.decode("utf-8", "replace").strip()))
    return json.loads(r.stdout.decode("utf-8", "replace"))


def describe(path):
    """The facts that matter, as a plain dict. Private tags (place, device owner ...) are left out on purpose."""
    d = probe(path)
    v = next((s for s in d["streams"] if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    if not v:
        raise R2CError("%s has no video." % path)
    a = next((s for s in d["streams"] if s.get("codec_type") == "audio"), None)
    rot = 0
    for s in v.get("side_data_list", []):
        rot = int(round(float(s.get("rotation", rot)))) if "rotation" in s else rot
    rot = int(v.get("tags", {}).get("rotate", rot)) % 360
    w, h = int(v["width"]), int(v["height"])
    sar = v.get("sample_aspect_ratio", "1:1").split(":")
    sar = float(sar[0]) / float(sar[1]) if len(sar) == 2 and float(sar[0]) > 0 and float(sar[1]) > 0 else 1.0
    w = int(round(w * sar))
    if rot in (90, 270):
        w, h = h, w
    avg, r_ = Fraction(v.get("avg_frame_rate") or "0/1" if v.get("avg_frame_rate") != "0/0" else "0/1"), Fraction(v.get("r_frame_rate") if v.get("r_frame_rate") not in (None, "0/0") else "30/1")
    tr = v.get("color_transfer", "")
    kind = "hlg" if tr == "arib-std-b67" else "pq" if tr == "smpte2084" else "sdr"
    tags = {k.lower(): x for s in (v, d["format"]) for k, x in s.get("tags", {}).items()}
    foc = next((x for k, x in tags.items() if "focal_length.35mm" in k or "focallengthin35mm" in k), None)
    return dict(width=w, height=h, rotation=rot, avg_fps=float(avg or r_), fps=str(avg or r_), nominal_fps=str(r_),
                variable=bool(avg and abs(float(avg) / float(r_) - 1) > 0.002), seconds=float(v.get("duration") or d["format"].get("duration") or 0),
                codec=v.get("codec_name"), pix_fmt=v.get("pix_fmt"), kind=kind, primaries=v.get("color_primaries", ""),
                matrix=v.get("color_space", ""), range=v.get("color_range", ""), transfer=tr,
                audio=None if not a else dict(rate=int(a.get("sample_rate", 48000)), channels=int(a.get("channels", 2))),
                focal_35mm=float(foc) if foc else None)


def pick_fps(info, want=None):
    if want:
        return Fraction(str(want)).limit_denominator(1001)
    f = info["avg_fps"]
    best = min(COMMON_FPS, key=lambda q: abs(float(q) - f))
    return best if abs(float(best) / f - 1) < 0.02 else Fraction(f).limit_denominator(1001)


def _revision(path, *settings):
    """Changes when the video or the way it was read changes; everything that was measured in it is tied to this."""
    size = os.path.getsize(path)
    h = hashlib.sha1(repr([size, settings]).encode())
    with open(path, "rb") as f:
        h.update(f.read(1 << 20))
        f.seek(max(0, size - (1 << 20)))
        h.update(f.read())
    return h.hexdigest()[:12]


def ingest(src, work, short_side=1080, fps=None, trim=None, peak=None):
    """Make work/footage.mkv, work/audio.wav and work/info.json."""
    info = describe(src)
    if trim and not 0 <= trim[0] < trim[1]:
        raise R2CError("video.trim must be [start, end] in seconds, not %r" % (trim,))
    rate = pick_fps(info, fps)
    s = min(1.0, short_side / min(info["width"], info["height"])) if short_side else 1.0
    w, h = (int(round(x * s / 2)) * 2 for x in (info["width"], info["height"]))
    mat = {"bt2020nc": "bt2020", "bt2020c": "bt2020", "smpte170m": "smpte170m", "bt470bg": "bt470", "bt709": "bt709"}.get(
        info["matrix"], "bt2020" if info["kind"] != "sdr" else "bt709" if min(info["width"], info["height"]) >= 700 else "smpte170m")
    rng = "pc" if info["range"] in ("pc", "jpeg", "full") or str(info["pix_fmt"]).startswith("yuvj") else "tv"
    deep = info["kind"] != "sdr" or "10" in str(info["pix_fmt"]) or "12" in str(info["pix_fmt"])
    os.makedirs(work, exist_ok=True)
    for old in ("info.json", "look.json"):                            # nothing of an earlier video may stay in use
        if os.path.exists(os.path.join(work, old)):
            os.remove(os.path.join(work, old))
    cut = ["-ss", str(trim[0]), "-t", str(trim[1] - trim[0])] if trim else []
    out = os.path.join(work, "footage.mkv")
    vf = "fps=%d/%d,scale=%d:%d:flags=lanczos+accurate_rnd+full_chroma_int,setsar=1" % (rate.numerator, rate.denominator, w, h)
    cmd = [ffmpeg(), "-v", "error", "-y"] + cut + ["-i", src, "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", vf,
           "-pix_fmt", "yuv420p10le" if deep else "yuv420p", "-c:v", "ffv1", "-level", "3", "-g", "1", "-slices", "12",
           "-slicecrc", "0", "-map_metadata", "-1", out]
    _run(cmd)
    wav = os.path.join(work, "audio.wav")
    if info["audio"]:
        _run([ffmpeg(), "-v", "error", "-y"] + cut + ["-i", src, "-map", "0:a:0", "-vn", "-ac", "2", "-ar", "48000",
              "-af", "aresample=async=1:first_pts=0", "-c:a", "pcm_s16le", "-map_metadata", "-1", wav])
    elif os.path.exists(wav):
        os.remove(wav)
    r = subprocess.run([ffprobe(), "-v", "error", "-count_packets", "-select_streams", "v:0", "-show_entries",
                        "stream=nb_read_packets", "-of", "csv=p=0", out], stdout=subprocess.PIPE)
    n = int(r.stdout.decode().strip().split(",")[0])
    info.update(work_width=w, work_height=h, work_fps="%d/%d" % (rate.numerator, rate.denominator), frames=n, yuv_matrix=mat, yuv_range=rng,
                revision=_revision(src, short_side, str(rate), trim))
    write_json(os.path.join(work, "info.json"), info)
    clip = Clip(work)
    if info["kind"] != "sdr":                                         # brightest real tone: sets the top of the HDR view
        ys = [np.percentile(luma(clip.look.decode(clip.raw(k)[::4, ::4])), 99.9) for k in np.linspace(0, n - 1, 12).astype(int)]
        clip.look.peak = float(np.clip(peak or np.median(ys), 1.4, 6.0))
    write_json(os.path.join(work, "look.json"), clip.look.to_json())
    return info


def _run(cmd):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode:
        raise R2CError("ffmpeg failed: %s" % r.stderr.decode("utf-8", "replace").strip()[-800:])


class Clip:
    """Frame access to the working copy."""

    def __init__(self, work):
        p = os.path.join(work, "info.json")
        if not os.path.isfile(p):
            raise R2CError("The footage has not been read yet.", "Run `r2c.py init` (or `r2c.py ingest`) first.")
        self.info = read_json(p)
        self.path = os.path.join(work, "footage.mkv")
        self.w, self.h, self.n = self.info["work_width"], self.info["work_height"], self.info["frames"]
        self.fps = Fraction(self.info["work_fps"])
        lk = os.path.join(work, "look.json")
        self.look = Look.from_json(read_json(lk)) if os.path.isfile(lk) else Look(self.info["kind"])
        self.work = work
        self._flow = (-99, None, None)                                   # next frame, size, running program

    def frame_at(self, seconds):
        return int(np.clip(round(float(seconds) * float(self.fps)), 0, self.n - 1))

    def _pipe(self, k0, n, size=None):
        w, h = size or (self.w, self.h)
        num, den = self.fps.numerator, self.fps.denominator
        # the frames get new times, one after the other: without this, those after the first came one frame late from ffmpeg 9.1 (Windows and macOS)
        vf = "setpts=N*%d/(%d*TB),scale=%d:%d:in_color_matrix=%s:in_range=%s:out_range=pc:flags=%s+accurate_rnd+full_chroma_int,format=rgb48le" % (
            den, num, w, h, self.info["yuv_matrix"], self.info["yuv_range"], "area" if size else "bicubic")
        t = max(0.0, (k0 - 0.5) / float(self.fps))
        return subprocess.Popen([ffmpeg(), "-v", "error", "-ss", "%.6f" % t, "-i", self.path, "-frames:v", str(n), "-vf", vf,
                                 "-r", "%d/%d" % (num, den), "-f", "rawvideo", "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=w * h * 6)

    def stream(self, k0, k1, size=None):
        """16-bit RGB frames k0 … k1-1, one after the other."""
        k0, k1 = int(max(0, k0)), int(min(self.n, k1))
        if k1 <= k0:
            return
        w, h = size or (self.w, self.h)
        p = self._pipe(k0, k1 - k0, size)
        try:
            for k in range(k0, k1):
                b = p.stdout.read(w * h * 6)
                if len(b) < w * h * 6:
                    p.kill()
                    raise R2CError("Frame %d could not be read from %s. %s" % (k, self.path, p.stderr.read().decode("utf-8", "replace").strip()[-300:]), "Run `r2c.py ingest` again.")
                yield np.frombuffer(b, "<u2").reshape(h, w, 3)
        finally:
            p.kill()                                                    # first, or it complains about the closed pipe
            p.stdout.close()
            p.stderr.close()
            p.wait()

    def raw(self, k, size=None):
        """16-bit RGB frame k. Who asks for one frame after the other gets them from one running program."""
        at, was, g = self._flow
        a = None
        if g and was == size and 0 <= k - at < 6:
            for _ in range(at, k + 1):
                a = next(g, None)
        if a is None:
            if g:
                g.close()
            g = self.stream(k, k + (48 if was == size and 0 <= k - at < 6 else 1), size)
            a = next(g, None)
            if a is None:
                raise R2CError("There is no frame %d; the clip has %d." % (k, self.n))
        self._flow = (k + 1, size, g)
        return a

    def walk(self, a, b):
        """(number, linear picture) from frame a to frame b, both included, forwards or backwards, with few pictures in memory."""
        if b >= a:
            for k, x in enumerate(self.stream(a, b + 1), a):
                yield k, self.look.decode(x)
        for hi in range(a, b - 1, -8) if b < a else ():
            lo = max(b, hi - 7)
            block = list(self.stream(lo, hi + 1))
            for k in range(hi, lo - 1, -1):
                yield k, self.look.decode(block.pop())

    def linear(self, k, size=None):
        """Frame k as linear light."""
        return self.look.decode(self.raw(k, size))

    def linears(self, k0, k1, size=None):
        for a in self.stream(k0, k1, size):
            yield self.look.decode(a)

    def screen(self, k, size=None):
        """Frame k the way it will look in the finished video (0-1)."""
        if self.look.kind == "sdr":                                     # the view only undoes the decoding
            return self.raw(k, size).astype(np.float32) / 65535
        return self.look.view(self.linear(k, size))


def tell(info):
    say("  %d x %d, %.3f fps%s, %.2f s, %s, %s%s" % (
        info["width"], info["height"], info["avg_fps"], " (variable)" if info["variable"] else "", info["seconds"], info["codec"],
        {"sdr": "SDR", "hlg": "HDR (HLG)", "pq": "HDR (PQ)"}[info["kind"]], "" if info["audio"] else ", no sound"))
