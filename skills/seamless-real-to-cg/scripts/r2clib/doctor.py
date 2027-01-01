"""Is this computer ready? Looks for every program, really tries each one, and says how to install what is missing.

It never installs anything by itself.
"""
import locale
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time

from .util import BLENDER_MIN, SCRIPTS, blenders, find_cad, find_ffmpeg, find_font, next_step, say, typed

WIN, MAC = os.name == "nt", sys.platform == "darwin"


def ja():
    for v in (os.environ.get("R2C_LANG"), os.environ.get("LC_ALL"), os.environ.get("LANG")):
        if v and v.lower()[:2] in ("ja", "en"):
            return v.lower().startswith("ja")
    try:
        if WIN:
            import ctypes
            return ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x11
        return (locale.getlocale()[0] or "").lower().startswith("ja")
    except (AttributeError, ValueError, OSError):
        return False


def tidy(path):
    """A path without the name of the person, so that the report can be shown to others."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if os.path.normcase(path).startswith(os.path.normcase(home) + os.sep) else path


def _run(cmd, timeout=180):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError) as e:
        return -1, str(e)


def python_packages():
    need = {}
    for mod, pip, low in (("numpy", "numpy", (1, 21)), ("scipy", "scipy", (1, 7)), ("PIL", "Pillow", (9, 0))):
        try:
            m = __import__(mod)
            v = tuple(int(x) for x in m.__version__.split(".")[:2])
            need[pip] = (m.__version__, v >= low)
        except ImportError:
            need[pip] = (None, False)
    return need


def install_help(what, j):
    """Commands for this system: [(text, command or None)]."""
    if what == "python":
        exe, short = typed(sys.executable, *(["python"] if WIN else ["python3", "python"])), "-%d.%d" % sys.version_info[:2]
        if WIN and exe != "python" and shutil.which("py"):
            r, o = _run(["py", short, "-c", "import sys; print(sys.executable)"], 20)
            if r == 0 and os.path.normcase(o.strip()) == os.path.normcase(sys.executable):
                exe = "py " + short
        with open(os.path.join(os.path.dirname(SCRIPTS), "requirements.txt"), encoding="utf-8") as f:
            need = " ".join('"%s"' % x.strip() for x in f if x.strip())
        return [(("Python の部品（numpy, scipy, Pillow）" if j else "Python packages (numpy, scipy, Pillow)") + ("  PowerShell:" if exe[0] == "&" else ""), "%s -m pip install %s" % (exe, need))]
    if what == "blender":
        r = [("winget（LTS 版）" if j else "winget (LTS)", "winget install -e --id BlenderFoundation.Blender.LTS.4.5")] if WIN else \
            [("Homebrew", "brew install --cask blender")] if MAC else \
            [("Snap（LTS 版）" if j else "Snap (LTS)", "sudo snap install blender --classic --channel=4.5lts/stable")]
        return r + [("または公式サイト https://www.blender.org/download/ から入れる" if j else "or download it from https://www.blender.org/download/", None)]
    if what == "ffmpeg":
        if WIN:
            return [("winget", "winget install -e --id Gyan.FFmpeg"), ("入れたあと、ターミナルを開き直す" if j else "open a new terminal afterwards", None)]
        if MAC:
            return [("Homebrew", "brew install ffmpeg")]
        return [("Debian / Ubuntu", "sudo apt install ffmpeg"),
                ("Fedora: RPM Fusion（https://rpmfusion.org/）の ffmpeg。標準の ffmpeg-free には H.264 の書き出し（libx264）が無い" if j else
                 "Fedora: ffmpeg from RPM Fusion (https://rpmfusion.org/); the standard ffmpeg-free has no H.264 encoder (libx264)", None)]
    if what == "cad":
        cmd = "winget install -e --id bherbruck.SolidCraft" if WIN else "brew install --cask tangency-labs/tap/solidcraft" if MAC else None
        return [("無料の SolidCraft（https://solidcraft.io/download）。FreeCAD でもよい" if j else "SolidCraft (free, https://solidcraft.io/download); FreeCAD works, too", cmd)]
    return []


def main(deep=True, device="auto"):
    j = ja()
    t = (lambda a, b: a) if j else (lambda a, b: b)
    ok, missing = True, []

    def row(good, name, text, must=True):
        mark = "OK  " if good else (t("無し", "MISS") if must else t("任意", "opt "))
        say("  [%s] %-9s %s" % (mark, name, text))
        return good or not must

    say(t("必要なもの", "Needed"))
    v = sys.version_info
    ok &= row(v >= (3, 8), "Python", "%s  (%s)" % (platform.python_version(), tidy(sys.executable)))
    for k, (ver, good) in python_packages().items():
        if not row(good, k, ver or t("入っていない", "not installed")):
            ok = False
            missing.append("python")
    ff, fp = find_ffmpeg("ffmpeg"), find_ffmpeg("ffprobe")
    if ff and fp:
        _, o = _run([ff, "-hide_banner", "-encoders"])
        _, o2 = _run([ff, "-hide_banner", "-decoders"])
        ver = _run([ff, "-version"])[1].split("\n")[0].split(" ")[2:3]
        lack = [x for x in ("libx264", "ffv1", "aac") if x not in o] + [x for x in ("hevc", "h264") if x not in o2]
        if not lack and _run([ff, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=128x72:rate=5:duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "null", "-"])[0]:
            lack = [t("H.264 の書き出しに失敗", "writing H.264 fails")]
        good = not lack
        ok &= row(good, "ffmpeg", "%s  (%s)%s" % (" ".join(ver), tidy(ff), "" if good else t("  使えない機能: ", "  lacks: ") + ", ".join(lack)))
        if lack:
            missing.append("ffmpeg")
    else:
        ok = row(False, "ffmpeg", t("見つからない", "not found")) and ok
        missing.append("ffmpeg")
    found = blenders()
    good = bool(found) and found[0][1] >= BLENDER_MIN
    if found:
        ok &= row(good, "Blender", "%d.%d.%d  (%s)%s" % (found[0][1] + (tidy(found[0][0]), "" if good else t("  4.1 以上が要る", "  4.1 or newer is needed"))))
        for p, x in found[1:]:
            say("         %s %d.%d.%d  (%s)  %s" % ((t("ほかに", "also"),) + x + (tidy(p), t("使うなら R2C_BLENDER に指定", "set R2C_BLENDER to use it"))))
    else:
        ok = row(False, "Blender", t("見つからない", "not found")) and ok
    if not good:
        missing.append("blender")

    for k in ("R2C_FFMPEG", "R2C_BLENDER", "R2C_SOLIDCRAFT", "R2C_FREECAD"):
        if os.environ.get(k) and not os.path.exists(os.environ[k]):
            say("  " + t("注意: %s に書いてある場所に何も無い: %s", "note: %s is set, but there is nothing at %s") % (k, tidy(os.environ[k])))

    say(t("あれば使うもの", "Used if present"))
    cad = find_cad()
    row(bool(cad), "3D CAD", ", ".join("%s (%s)" % (k, tidy(p)) for k, p in cad.items()) if cad else
        t("無し。STL / OBJ / 3MF などの形のデータがあれば要らない（STEP しか無いとき、形から作るときだけ）", "none; not needed when you have STL / OBJ / 3MF (only for STEP files, or to draw the parts yourself)"), False)
    f = find_font()
    row(bool(f), t("書体", "font"), tidy(f or "") or t("日本語の書体が見つからない。text.font で指定する", "no font found; set text.font"), False)
    free = shutil.disk_usage(os.path.expanduser("~")).free / 1e9
    row(free > 10, t("空き容量", "disk"), "%.0f GB%s" % (free, "" if free > 10 else t("（10 GB 以上ほしい）", " (10 GB or more is better)")), False)

    if deep and good and "python" not in missing:
        say(t("実際に1枚描いてみる", "Drawing one real picture"))
        from .util import R2CError, run_blender
        d = tempfile.mkdtemp(prefix="r2c_")
        try:
            t0 = time.time()
            lines = run_blender("selftest.py", [os.path.join(d, "t.exr"), device], quiet=True)
            from . import exr
            a = exr.read(os.path.join(d, "t.exr"))
            sec = [float(x.split()[2]) for x in lines if x.startswith("R2C seconds")]
            dev = next((x[len("R2C device "):] for x in lines if x.startswith("R2C device ")), "?")
            good = a.shape == (270, 480, 3) and 0.02 < a.mean() < 2
            ok &= row(good, t("描画", "render"), t("%s、480×270 を %.2f 秒", "%s, 480x270 in %.2f s") % (dev, sec[-1] if sec else time.time() - t0))
            if sec:
                m = sec[-1] * 16 * (1.9 if dev == "CPU" else 1.1) * 300 / 60        # measured against real projects
                say("         " + t("目安: 1920×1080 の CG 10 秒（30 fps）で約 %s", "estimate: about %s for 10 s of CG at 1920x1080, 30 fps") % (
                    t("%d 分", "%d min") % max(1, round(m)) if m < 90 else t("%.1f 時間", "%.1f hours") % (m / 60)))
                if dev == "CPU":
                    say("         " + t("GPU が見つからないので遅い。project.json の look.size を 0.5 にすると約 1/4 の時間になる", "no GPU found, so this is slow; \"look\": {\"size\": 0.5} in project.json takes about a quarter of the time"))
        except R2CError as e:
            ok = row(False, t("描画", "render"), str(e).strip().splitlines()[-1][:160])
            say("         " + t("GPU のドライバーを新しくするか、--device cpu を試す", "update the graphics driver, or try --device cpu"))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    if missing:
        say(t("入れかた（入れるかどうかは持ち主が決める）", "How to install (the owner of the computer decides)"))
        for k in dict.fromkeys(missing):
            for text, cmd in install_help(k, j):
                say("  - " + {"ffmpeg": "ffmpeg: ", "blender": "Blender: "}.get(k, "") + text + ("\n      " + cmd if cmd else ""))
    say("RESULT: " + (t("準備ができている", "ready") if ok else t("足りないものがある", "something is missing")))
    next_step(t("`r2c.py init` で始める（練習は `r2c.py demo`）", "`r2c.py init`, or `r2c.py demo` to practise") if ok else
              t("持ち主に聞いてから入れて、もう一度 `r2c.py doctor`", "ask the owner, install what is missing, then run `r2c.py doctor` again"))
    return 0 if ok else 1
