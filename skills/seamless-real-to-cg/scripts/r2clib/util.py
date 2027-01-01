"""Small helpers shared by every step: errors, external programs, images, polygons."""
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

from . import BEFORE
try:
    import numpy as np
except ImportError:                                                      # `doctor` has to be able to say so
    np = None

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BLENDER_MIN = (4, 1)


class R2CError(Exception):
    """A problem the user (or the agent) can fix. `hint` says what to do next."""

    def __init__(self, message, hint=""):
        super().__init__(message)
        self.hint = hint

    def __reduce__(self):                                                # keeps the hint on the way out of another process
        return type(self), (str(self), self.hint)


def say(*parts):
    try:
        print(*parts, flush=True)
    except OSError:                                                     # the reader has gone (`… | head`); the work goes on
        sys.stdout = open(os.devnull, "w")


def _bash():
    """Is the terminal one of the bash kind? On Windows that is so in Git Bash; otherwise it is taken for PowerShell."""
    return os.name != "nt" or bool(os.environ.get("MSYSTEM") or os.environ.get("SHELL"))


def quoted(text):
    """One word for the terminal, whatever signs are in it."""
    text = text.replace("\\", "/") if os.name == "nt" else text
    if re.match(r"^[\w/:.%+-]+$", text):
        return text
    return shlex.quote(text) if _bash() else "'%s'" % re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", text)      # PowerShell takes typographic quotes for quotes


def typed(path, *names):
    """How to start this program from a terminal: by a short name if that finds this one, otherwise by its path."""
    same = lambda a, b: os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))      # not samefile: the Python of a venv is a link to the other one
    for n in names:
        if shutil.which(n) and same(shutil.which(n), path):
            return n
    home, full = os.path.expanduser("~"), os.path.abspath(path)
    if os.path.normcase(full).startswith(os.path.normcase(home) + os.sep):      # without the name of the user
        rest = full[len(home):].replace("\\", "/") if os.name == "nt" else full[len(home):]
        if re.match(r"^[\w/:.+-]+$", rest):
            return "~" + rest                                            # needs no quotes, in any shell
        word = '"$HOME%s"' % rest if not re.search('["$`\\\\\u201c\u201d\u201e]', rest) else quoted(full)
    else:
        word = quoted(full)
    return word if _bash() or word[0] not in "\"'" else "& " + word      # `&` is for PowerShell


def next_step(text):
    """Every step ends with one line that says what to do next."""
    say("NEXT: " + text)


# ---------------------------------------------------------------- external programs

def _first(paths):
    for p in paths:
        if p and os.path.isfile(p):
            return p
    return None


def find_ffmpeg(name="ffmpeg"):
    """ffmpeg / ffprobe: R2C_FFMPEG (a folder or the file), then PATH, then the usual places."""
    exe = name + (".exe" if os.name == "nt" else "")
    env = os.environ.get("R2C_FFMPEG")
    cand = []
    if env:
        cand += [os.path.join(env, exe), os.path.join(os.path.dirname(env), exe)]
    cand.append(shutil.which(name))
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        cand += [os.path.join(local, "Microsoft", "WinGet", "Links", exe), os.path.join("C:\\ffmpeg\\bin", exe)]
        cand += sorted(glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages", "*FFmpeg*", "*", "bin", exe)))
    else:
        cand += ["/opt/homebrew/bin/" + name, "/usr/local/bin/" + name, "/usr/bin/" + name, "/snap/bin/" + name]
    return _first(cand)


def ffmpeg():
    p = find_ffmpeg("ffmpeg")
    if not p:
        raise R2CError("ffmpeg was not found.", "Run `r2c.py doctor` to see how to install it.")
    return p


def ffprobe():
    p = find_ffmpeg("ffprobe")
    if not p:
        raise R2CError("ffprobe was not found (it comes with ffmpeg).", "Run `r2c.py doctor`.")
    return p


def _version_key(path):
    return [int(x) for x in re.findall(r"\d+", os.path.basename(os.path.dirname(path)) or path)] or [0]


def blender_candidates():
    """Every Blender that can be found, best guess first."""
    out = [os.environ.get("R2C_BLENDER")]
    if os.name == "nt":
        found = []
        for base in {os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramW6432", ""),
                     os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")}:
            if base:
                found += glob.glob(os.path.join(base, "Blender Foundation", "Blender*", "blender.exe"))
                found += glob.glob(os.path.join(base, "blender*", "blender.exe"))
        out += sorted(set(found), key=_version_key, reverse=True)
        out.append(shutil.which("blender"))
        out += glob.glob(r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe")
    elif sys.platform == "darwin":
        home = os.path.expanduser("~")
        for base in ("/Applications", os.path.join(home, "Applications")):
            out += sorted(glob.glob(os.path.join(base, "Blender*.app", "Contents", "MacOS", "Blender")), reverse=True)
        out.append(shutil.which("blender"))
    else:
        home = os.path.expanduser("~")
        out.append(shutil.which("blender"))
        for base in ("/opt", home, os.path.join(home, "apps"), os.path.join(home, "Applications")):
            out += sorted(glob.glob(os.path.join(base, "blender*", "blender")), reverse=True)
        out.append("/snap/bin/blender")
    seen, res = set(), []
    for p in out:
        if p and os.path.isfile(p) and os.path.realpath(p) not in seen:
            seen.add(os.path.realpath(p))
            res.append(p)
    return res


def blender_version(path):
    """(major, minor, patch) or None."""
    try:
        o = subprocess.run([path, "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        m = re.search(r"Blender (\d+)\.(\d+)(?:\.(\d+))?", o.stdout.decode("utf-8", "replace"))
        return tuple(int(x or 0) for x in m.groups()) if m else None
    except (OSError, subprocess.SubprocessError):
        return None


def blenders():
    """[(path, version)] of every Blender that runs. The first is the one to use: R2C_BLENDER, or else the first that is new enough."""
    got = [(p, v) for p, v in ((p, blender_version(p)) for p in blender_candidates()) if v]
    want = os.environ.get("R2C_BLENDER")
    if got and not (want and os.path.realpath(want) == os.path.realpath(got[0][0])):
        got.sort(key=lambda q: q[1] < BLENDER_MIN)
    return got


_BLENDER = []


def blender():
    if not _BLENDER:
        got = blenders()
        if not got:
            raise R2CError("Blender was not found.", "Run `r2c.py doctor`, or set R2C_BLENDER to the full path of the program.")
        if got[0][1] < BLENDER_MIN:
            raise R2CError("Blender %d.%d.%d is too old; 4.1 or newer is needed." % got[0][1], "Run `r2c.py doctor` to see how to install a newer one next to it.")
        _BLENDER.append(got[0][0])
    return _BLENDER[0]


def memory_gb():
    """Memory this program may use, or None when the system does not say."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("size", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [(k, ctypes.c_uint64) for k in "abcdefg"]
            s = Status(ctypes.sizeof(Status))
            return s.a / 2 ** 30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else None
        n = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        if os.path.isfile("/sys/fs/cgroup/memory.max"):                 # a container may have less than the computer
            with open("/sys/fs/cgroup/memory.max") as f:
                n = min(n, int(f.read()))
        return n / 2 ** 30
    except (OSError, ValueError, AttributeError):
        return None


def find_cad():
    """Command-line CAD programs that can turn STEP into STL: {name: path}. None of them is needed if you have meshes."""
    out = {}
    sc = os.environ.get("R2C_SOLIDCRAFT") or shutil.which("solidcraft-cli")
    if not sc and os.name == "nt":
        base = [os.environ.get("ProgramFiles", ""), os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"), "C:\\"]
        hits = [p for b in base if b for p in glob.glob(os.path.join(b, "*olid*raft*", "solidcraft-cli.exe"))]
        sc = sorted(hits)[-1] if hits else None
    if not sc:
        hits = glob.glob("/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli")
        sc = hits[0] if hits else None
    if sc and os.path.isfile(sc):
        out["solidcraft"] = sc
    fc = os.environ.get("R2C_FREECAD") or shutil.which("freecadcmd") or shutil.which("FreeCADCmd")
    if not fc:
        pat = [r"C:\Program Files\FreeCAD*\bin\freecadcmd.exe", r"C:\Program Files\FreeCAD*\bin\FreeCADCmd.exe"] if os.name == "nt" \
            else ["/Applications/FreeCAD*.app/Contents/Resources/bin/freecadcmd", "/Applications/FreeCAD*.app/Contents/MacOS/FreeCADCmd"]
        hits = [p for q in pat for p in glob.glob(q)]
        fc = sorted(hits)[-1] if hits else None
    if fc and os.path.isfile(fc):
        out["freecad"] = fc
    return out


def environment():
    """The environment for the programs we start: how it was before r2clib changed it."""
    return {k: v for k, v in dict(os.environ, **BEFORE).items() if v is not None}


def run_blender(script, args, log=None, quiet=False, hint="Read the message above."):
    """Run scripts/blender/<script> inside Blender without a window. Lines that start with `R2C ` are shown."""
    cmd = [blender(), "-b", "--factory-startup", "--python-exit-code", "7",
           "-P", os.path.join(SCRIPTS, "blender", script), "--"] + [str(a) for a in args]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=dict(environment(), PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))
    lines = []
    for raw in p.stdout:
        line = raw.decode("utf-8", "replace").rstrip()
        lines.append(line)
        if line.startswith("R2C ") and not quiet:
            say("  " + line[4:])
    p.wait()
    if log:
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    if p.returncode:
        tail = "\n".join(x for x in lines[-25:] if x.strip())
        raise R2CError("Blender stopped with code %d while running %s:\n%s" % (p.returncode, script, tail),
                       hint + (" The whole log is in %s." % log if log else ""))
    return lines


# ---------------------------------------------------------------- files

def read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        raise R2CError("File not found: %s" % path)
    except json.JSONDecodeError as e:
        raise R2CError("%s is not valid JSON: line %d, column %d: %s" % (path, e.lineno, e.colno, e.msg))


def _plain(o):
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, np.generic):
        return o.item()
    raise TypeError(type(o))


def write_json(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=_plain)
        f.write("\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------- pictures

def to_u8(a):
    return (np.clip(np.asarray(a, np.float32), 0, 1) * 255 + 0.5).astype(np.uint8)


def save_png(path, a):
    """a: H×W×3 (0-1 float or uint8), or a PIL image."""
    from PIL import Image
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    im = a if hasattr(a, "save") else Image.fromarray(a if a.dtype == np.uint8 else to_u8(a))
    im.save(path)
    return path


FONT_FILES = {
    "nt": ["YuGothB.ttc", "meiryob.ttc", "BIZ-UDGothicB.ttc", "msgothic.ttc", "segoeuib.ttf", "arialbd.ttf"],
    "darwin": ["/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc",
               "/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/System/Library/Fonts/Helvetica.ttc"],
    "posix": ["/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
              "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Bold.ttc",
              "/usr/share/fonts/truetype/noto/NotoSansJP-Bold.ttf", "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"],
}


USUAL_FONTS = ("cjk", "sansjp", "gothic", "takao", "mplus", "dejavusans", "liberationsans", "notosans-", "opensans", "roboto", "ubuntu", "freesans", "lato")


def _font_elsewhere(bases=("/usr/share/fonts", "/usr/local/share/fonts", "~/.local/share/fonts", "~/.fonts")):
    """Every Linux has its fonts in other folders. All that can serve, the best first: with Japanese letters, bold rather than regular."""
    found = []
    for base in bases:
        for d, _, files in os.walk(os.path.expanduser(base)):
            for f in files:
                n = f.lower().replace(" ", "")
                kind = [i for i, w in enumerate(USUAL_FONTS) if w in n]
                if kind and n.endswith((".ttf", ".ttc", ".otf")) and not any(w in n for w in ("mono", "serif", "italic", "oblique", "condensed", "light", "thin")):
                    found.append((kind[0], "bold" not in n, f, os.path.join(d, f)))
    return [q[3] for q in sorted(found)]


def _readable(path):
    from PIL import ImageFont
    try:
        return os.path.isfile(path) and ImageFont.truetype(path, 20).path == path      # instead of a damaged file Pillow takes one of the same name from the system
    except OSError:                                                         # damaged, or a kind of font Pillow does not know
        return False


def find_font(path=None):
    """A bold font that can draw the labels. Japanese fonts come first because they also hold Latin letters."""
    if path:
        if _readable(path):
            return path
        raise R2CError("The font file %s: %s" % ("cannot be read" if os.path.isfile(path) else "was not found", path))
    if os.name == "nt":
        base = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        cand = [os.path.join(base, f) for f in FONT_FILES["nt"]]
    else:
        cand = FONT_FILES["darwin" if sys.platform == "darwin" else "posix"]
    return next(filter(_readable, cand), None) or (next(filter(_readable, _font_elsewhere()), None) if os.name != "nt" else None)


_FONTS = {}


def _heavy(f):
    """A variable font (Noto Sans JP from Google Fonts, for example) starts with its thinnest letters. Labels need bold ones."""
    try:
        f.set_variation_by_axes([min(a["maximum"], max(a["minimum"], 700)) if "weight" in str(a["name"]).lower() else a["default"] for a in f.get_variation_axes()])
    except (OSError, AttributeError, NotImplementedError):                  # a font with one weight only, or a FreeType that cannot change it
        pass
    return f


def font(size, path=None):
    from PIL import ImageFont
    key = (round(size), path)
    if key not in _FONTS:
        f = find_font(path)
        try:
            _FONTS[key] = _heavy(ImageFont.truetype(f, max(6, round(size))) if f else ImageFont.load_default(max(6, round(size))))
        except TypeError:                                                   # before Pillow 10.1 its own font had only one size
            _FONTS[key] = ImageFont.load_default()
    return _FONTS[key]


def check_font(path=None):
    """For labels and captions: their letters are measured, and that needs a real font. To be called before the long render."""
    from PIL import ImageFont
    if not isinstance(font(20, path), ImageFont.FreeTypeFont):
        raise R2CError("There is no font to write the labels and captions with.",
                       "Set `text.font` in project.json to a font file, or install one (Ubuntu: sudo apt-get install fonts-noto-cjk).")


def polygon_mask(polys, w, h):
    """True inside any of the polygons (lists of [x, y] in full-size pixels)."""
    from PIL import Image, ImageDraw
    im = Image.new("L", (w, h))
    d = ImageDraw.Draw(im)
    for q in polys or []:
        if len(q) >= 3:
            d.polygon([(float(x), float(y)) for x, y in q], fill=255)
    return np.asarray(im) > 0


def sheet(tiles, cols=None, width=1600, label_size=18):
    """Put several pictures (array, caption) on one sheet, same size each, with a caption bar."""
    from PIL import Image, ImageDraw
    n = len(tiles)
    cols = cols or max(1, int(np.ceil(np.sqrt(n))))
    first = Image.fromarray(tiles[0][0] if tiles[0][0].dtype == np.uint8 else to_u8(tiles[0][0]))
    tw = width // cols
    th = round(tw * first.height / first.width)
    bar = label_size + 8
    rows = int(np.ceil(n / cols))
    out = Image.new("RGB", (tw * cols, (th + bar) * rows), (24, 24, 26))
    d = ImageDraw.Draw(out)
    for i, (a, cap) in enumerate(tiles):
        im = Image.fromarray(a if a.dtype == np.uint8 else to_u8(a)).convert("RGB").resize((tw - 4, th - 4), Image.LANCZOS)
        x, y = (i % cols) * tw, (i // cols) * (th + bar)
        out.paste(im, (x + 2, y + bar))
        d.text((x + 6, y + 3), str(cap), font=font(label_size), fill=(255, 255, 255))
    return out


def smooth01(x):
    """Smootherstep: 0 → 1 with zero speed and zero acceleration at both ends."""
    x = np.clip(x, 0.0, 1.0)
    return x * x * x * (x * (6 * x - 15) + 10)


def ramp(x, a, b):
    """0 before a, 1 after b, smooth in between (a > b gives the mirrored ramp)."""
    if a == b:
        return (np.asarray(x, float) >= a).astype(float)
    return smooth01((np.asarray(x, float) - a) / (b - a))


def key_curve(keys, t):
    """Value of [[time, value], ...] at times t. Smooth between keys, flat outside them."""
    keys = sorted((float(a), float(b)) for a, b in keys)
    t = np.asarray(t, float)
    v = np.full(t.shape, keys[0][1])
    for (t0, v0), (t1, v1) in zip(keys[:-1], keys[1:]):
        v = np.where(t >= t0, v0 + (v1 - v0) * ramp(t, t0, t1), v)
    return v
