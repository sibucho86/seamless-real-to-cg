"""Quick checks of single pieces (about 10 seconds, no Blender): formulas, cycles, file checks, axes, and that nothing is overwritten.

    python tests/small.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import zipfile

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "seamless-real-to-cg", "scripts")
sys.path.insert(0, SCRIPTS)
import r2clib  # noqa: E402,F401 - before numpy
from r2clib import compose, demo, differ, doctor, fit, footage, meshio, plan, project, util  # noqa: E402
from r2clib.util import R2CError  # noqa: E402

import numpy as np  # noqa: E402

bad = []
sys.stdout.reconfigure(encoding="utf-8", errors="replace")               # not every terminal has every letter


def check(good, text, more=""):
    print("  [%s] %s  %s" % ("pass" if good else "FAIL", text, more), flush=True)
    if not good:
        bad.append(text)


def error(f):
    """The message when f refuses, or None."""
    try:
        f()
    except R2CError as e:
        return str(e)
    return None


def formulas():
    axes = lambda e: project.Axes({"a": {}, "b": {"expr": e}})
    t = time.time()
    for e in ("9**9**9", "a**a**a**a", "sin(1,2)", "(" * 300 + "a" + ")" * 300, "a+" * 400 + "a", "__import__('os')", "a.real", "1/0*a", "1e308*10*a"):
        check(error(lambda: axes(e).values({"a": 50.0})) is not None, "refuses the formula %s" % e[:24])
    check(time.time() - t < 3, "formulas are refused quickly")
    check(abs(axes("30*sin(a/2)").values({"a": 60})["b"] - 15) < 1e-9, "a usual formula")


def cycles():
    full = lambda **k: project.Axes(dict({"a": {}}, **k)).period("a")
    for text, got, want in (
            ("gears 12:36", full(b={"follows": "a", "ratio": "-12/36"}), 1080),
            ("one axis", full(), 360),
            ("gears 17:31", full(b={"follows": "a", "ratio": "-17/31"}), 360 * 31),
            ("two stages", full(b={"follows": "a", "ratio": "-12/36"}, c={"follows": "b", "ratio": "-10/25"}), 5400),
            ("half speed in a formula", full(b={"expr": "30*sin(a/2)"}), 720),
            ("a formula after a ratio", full(b={"follows": "a", "ratio": "1/4"}, c={"expr": "10*cos(b)", "kind": "slide"}), 1440),
            ("a cam", full(b={"follows": "a", "curve": [[0, 0], [180, 8], [270, 3]], "kind": "slide"}), 360),
            ("a slide that never comes back", full(b={"follows": "a", "ratio": 0.1, "kind": "slide"}), None),
            ("a screw in metres", full(b={"expr": "0.002*a/360", "kind": "slide"}), None),
            ("a crank that creeps on", full(b={"expr": "1000*cos(a) + a/360", "kind": "slide"}), None),
            ("a crank in metres", full(b={"expr": "0.002*cos(a)", "kind": "slide"}), 360),
            ("a formula without a value at some angles", full(b={"expr": "a/(360 - a)"}), None),
            ("two ratios that never meet", full(b={"expr": "a*1.41421356"}, c={"expr": "a*1.7320508"}), None)):
        check(got == want, "full cycle: %s" % text, "%s" % got)


def joints():
    """The recipes of references/project-file.md: parts that touch must move alike where they touch."""
    e, place = 1e-3, lambda M, x: M[:3, :3] @ np.asarray(x, float) + M[:3, 3]

    def speed(ax, free, x, body, X):
        """How fast the material of `body` moves that is at the place X when the free axis stands at x."""
        m = place(np.linalg.inv(ax.poses({free: x})[body]), X)
        return (place(ax.poses({free: x + e})[body], m) - place(ax.poses({free: x - e})[body], m)) / (2 * e)
    s, p, r = 12, 18, 48
    ax = project.Axes({"sun": {}, "carrier": {"follows": "sun", "ratio": "%d/%d" % (s, s + r)},
                       "planet": {"at": [(s + p) / 2, 0, 0], "on": "carrier", "follows": "carrier", "ratio": "-%d/%d" % (r, p)}})
    d = lambda x: np.array([np.cos(np.radians(x * s / (s + r))), np.sin(np.radians(x * s / (s + r))), 0])
    slip = max(max(np.abs(speed(ax, "sun", x, "planet", d(x) * r / 2)).max(), np.abs(speed(ax, "sun", x, "sun", d(x) * s / 2) - speed(ax, "sun", x, "planet", d(x) * s / 2)).max())
               for x in (0.0, 77.0, 290.0))
    check(slip < 1e-6, "a planet rolls between sun and ring", "%.0e" % slip)
    R, L, P = 9.0, 30.0, 90.0
    x0 = R * np.cos(np.radians(P)) + np.sqrt(L * L - (R * np.sin(np.radians(P))) ** 2)
    ax = project.Axes({"crank": {"at": [0, 0, 30], "dir": "-y"},
                       "piston": {"kind": "slide", "dir": "x", "follows": "crank", "expr": "%g*cos(crank + %g) + sqrt(%g**2 - (%g*sin(crank + %g))**2) - %.9f" % (R, P, L, R, P, x0)},
                       "rod": {"at": [x0, 0, 30], "dir": "-y", "on": "piston", "follows": "crank", "expr": "asin(%g/%g*sin(%g)) - asin(%g/%g*sin(crank + %g))" % (R, L, P, R, L, P)}})
    pin = [R * np.cos(np.radians(P)), 0, 30 + R * np.sin(np.radians(P))]
    gap = max(np.linalg.norm(place(q["crank"], pin) - place(q["rod"], pin)) for q in (ax.poses({"crank": x}) for x in (0, 50, 135, 260)))
    check(gap < 1e-6, "a connecting rod stays on both pins", "%.0e" % gap)
    lead = project.Axes({"a": {"dir": "z"}, "b": {"kind": "slide", "dir": "z", "follows": "a", "ratio": "2.5/360"}}).poses({"a": 360})["b"][2, 3]
    check(abs(lead - 2.5) < 1e-9, "a screw moves its nut by the lead", "%.3f" % lead)
    rack = project.Axes({"a": {"dir": "-y"}, "b": {"kind": "slide", "dir": "x", "follows": "a", "ratio": "94.248/360"}})
    check(not rack.period("a"), "a rack never comes back by turning on", "%s" % rack.period("a"))
    cam = lambda q: project.Axes({"a": {}, "b": {"kind": "slide", "follows": "a", "curve": q}})
    check(error(lambda: cam([[0, 0], [360, 8]])) is not None and error(lambda: cam([[0, 1], [90, 4], [360, 1]])) is None and error(lambda: cam([[0, 0], [180, 1000], [360, 1]])) is not None,
          "a curve has to come back to where it began")
    for q in ("1/0", "x", "1/2/3", ""):
        check(error(lambda: project.Axes({"a": {}, "b": {"follows": "a", "ratio": q}})) is not None, "refuses the ratio %r" % q)


def settings(folder):
    f = os.path.join(folder, "project.json")
    with open(f, encoding="utf-8") as q:
        text = q.read()

    def change(**k):
        c = json.loads(text)
        for a, v in k.items():
            c[a] = v if not isinstance(v, dict) else dict(c.get(a, {}), **v)
        with open(f, "w", encoding="utf-8") as q:
            json.dump(c, q)
        return project.Project(folder)
    for n in ("../x", "a/b", "a\\b", "", ".", "..", "c:x", "a?b", 5, None):
        check(error(lambda: change(output={"name": n})) is not None, "refuses the file name %r" % (n,))
    check(error(lambda: change(output={"name": "歯車 2"})) is None, "takes a Japanese file name")
    check(error(lambda: change(look={"size": 0})) is not None, "refuses look.size 0")
    for q in ([{"poly": [[0, 0], [9, 9]]}], [{"from": 1}], [{"poly": [[0, 0], [9, 0], [9, 9]], "form": 1}]):
        check(error(lambda: change(align={"exclude": q})) is not None, "refuses align.exclude %s" % json.dumps(q))
    for q in (["nope"], [3], "nope", ["cover", "x"]):
        check(error(lambda: change(align={"accept": q})) is not None, "refuses align.accept %s" % json.dumps(q))
    check(error(lambda: change(align={"accept": ["cover", "in"]})) is None and change(align={"accept": "cover"}).c["align"]["accept"] == ["cover"], "takes align.accept")
    m = error(lambda: change(loook={"size": 1}))
    check(m is not None and "look" in m, "names the key that was probably meant", m or "")
    os.makedirs(os.path.join(folder, "out"), exist_ok=True)
    shutil.copyfile(os.path.join(folder, "footage.mp4"), os.path.join(folder, "out", "f.mp4"))
    check(error(lambda: change(video={"file": "out/f.mp4"})) is not None, "refuses a video in the folder for results")
    with open(f, "w", encoding="utf-8") as q:
        q.write(text)
    p = project.Project(folder)
    was = p.asked("in")
    p.c["align"]["in"]["points"] = []
    check(p.asked("in") != was, "notices changed points")


def files(folder):
    ns = 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"'

    def write(name, body):
        path = os.path.join(folder, name)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("3D/3dmodel.model", "<model %s>%s</model>" % (ns, body))
        return path
    loop = write("loop.3mf", '<resources><object id="1"><components><component objectid="2"/></components></object>'
                             '<object id="2"><components><component objectid="1"/></components></object></resources><build><item objectid="1"/></build>')
    check(error(lambda: meshio.load(loop, folder)) is not None, "refuses a 3MF that contains itself")
    mesh = '<mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/><vertex x="0" y="0" z="1"/></vertices>' \
           '<triangles><triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="1" v3="3"/><triangle v1="1" v2="2" v3="3"/><triangle v1="0" v2="3" v3="2"/></triangles></mesh>'
    twice = write("twice.3mf", '<resources><object id="1">%s</object><object id="2"><components><component objectid="1"/>'
                               '<component objectid="1" transform="1 0 0 0 1 0 0 0 1 5 0 0"/></components></object></resources><build><item objectid="2"/></build>' % mesh)
    V, F = meshio.load(twice, folder)
    check(len(F) == 8 and abs(V[:, 0].max() - 6) < 1e-6, "reads a 3MF that uses one part twice")
    solids = demo.shapes()
    two = os.path.join(folder, "two.stl")
    meshio.save_stl(two, *demo.join(solids["gear"], (solids["pinion"][0] + [200, 0, 0], solids["pinion"][1])))
    got = meshio.split(*meshio.load(two, folder))
    check(len(got) == 2, "splits a file with two solids", "%d" % len(got))
    for k, x in (("gear", 18.0), ("pinion", -18.0)):                      # the gear has five decorative holes: its outline tells the axis
        V, F = solids[k]
        o = meshio.round_outline(V, list(np.eye(3)))
        check(o is not None and abs(o["at"][0] - x) < 0.05 and abs(o["at"][2] - 37.5) < 0.05 and abs(o["dir"][1]) > 0.999, "finds the axis of the %s" % k)
    return two


def r2c(*a):
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "r2c.py")] + list(a), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def model(folder):
    """No 3D model, or another one than the filmed one. (tests/end_to_end.py does this with real pictures.)"""
    base = os.path.join(folder, "demo")
    code, text = r2c("init", os.path.join(base, "footage.mp4"), "-p", os.path.join(folder, "nothing"))
    check(code == 2 and "No 3D files" in text and "Ask the user" in text and not os.path.exists(os.path.join(folder, "nothing", "project.json")), "`init` without 3D files does not start")
    code, text = r2c("parts", "-p", base, "--view", "0", "0", "--pick", "500", "400", "3", "3")
    check(code == 0 and "nothing there" in text and "[" in text.split("nothing there")[0], "`parts --pick` tells places on a part")
    q = fit.fair([(0.95, 100.0), (0.90, 1000.0)])
    check(q[1] > q[0], "a place where the part is hidden is not taken for a better fit")

    p = project.Project(base)
    one = lambda share, **k: dict(k, share=share, length=900)
    seam = lambda status="pass", **parts: dict(status=status, offsets={}, judged=parts)
    play = dict(play=[0.8, 1.0, 0.5])
    off, look = differ.find(p, {"in": seam(cover=one(0.2, **play), crank=one(0.3), base=one(0.9)), "out": seam(cover=one(0.3, **play), crank=one(0.8), base=one(0.4996))})
    check(set(off) == {"cover"} and set(look) == {"crank", "base"}, "only a part that is off at both cuts stops the work", "%s / %s" % (sorted(off), sorted(look)))
    half = [differ.find(p, r)[0] for r in ({"in": seam(cover=one(0.2))}, {"in": seam(cover=one(0.2)), "out": seam(crank=one(0.9))})]
    check(half == [{}, {}], "one cut alone does not stop the work")
    res = {"in": seam("fail"), "out": seam(), "differs": off}
    seams, parts = differ.unsettled(p, res)
    check(seams == ["in"] and set(parts) == {"cover"} and "loose" in differ.advice([], parts, p) and "20 % at cut.in and 30 % at cut.out" in differ.why(p, "cover", parts["cover"]),
          "it says what is not settled, and what to do", differ.why(p, "cover", parts["cover"]))
    off = differ.find(p, {"in": seam(cover=one(0.2, **play)), "out": seam(cover=one(0.3))})[0]
    check("loose" not in differ.advice([], off, p), "play has to explain both cuts")
    p.c["align"]["accept"] = ["cover", "in"]
    check(differ.unsettled(p, res) == ([], {}) and len(differ.agreed(p, res)) == 2, "what was accepted does not stop it, and is not forgotten")


class Racked(plan.Plan):
    """Only the part of a Plan that decides how far the free axis turns, for a crank that drives a rack (or nothing)."""

    def __init__(self, speed, a=(40.0, 1.5), b=(300.0, 1.5), N=240, F=12, rack=True):
        axes = {"crank": {"dir": "-y"}, "rack": {"kind": "slide", "dir": "x", "follows": "crank", "ratio": "94.248/360"}}
        axes = project.Axes(axes if rack else {"crank": axes["crank"]})
        track = lambda at, k0: dict(frames=list(range(k0 - 5, k0 + 2 * F)), angles={"crank": [at[0] + at[1] * (k - k0) for k in range(k0 - 5, k0 + 2 * F)]}, offsets={})
        self.p = types.SimpleNamespace(axes=axes, c={"cg": {"speed": speed, "period": "auto"}}, parts=[], groups={}, unit=lambda x: 1.0, value=lambda x, v: "%.1f" % v)
        self.A, self.N, self.F, self.fps, self.settle, self.notes, self.n = dict(track_in=track(a, 30), track_out=track(b, 90)), N, F, 30.0, 15, [], np.arange(N)
        self.a, self.b, self.goal = 30, 90, b[0]
        self._angles()

    def _look_alike(self, x, full):
        return full, None


def no_way_round():
    """What never looks the same again has to arrive at the real position itself, not one turn before or after it."""
    for text, speed in (("at the real speed", "auto"), ("there and back", {"crank": [[0, 60], [5, 60], [7, -30]]})):
        q = Racked(speed)
        check(abs(q.free["crank"][q.N - q.F] - q.goal) < 1e-6 and not q.skip["crank"] and any("rack" in n for n in q.notes), "a rack ends where the footage goes on, %s" % text,
              "%.3f" % q.free["crank"][q.N - q.F])
    q = Racked({"crank": [[0, 60], [5, 60], [7, -30]]}, (0.0, 0.0), (-50.0, 0.0))
    d = np.sign(np.diff(q.free["crank"][q.F:q.N - q.F + 1]).round(6))
    check((np.diff(d[d != 0]) != 0).sum() == 1 and abs(q.free["crank"][q.N - q.F] + 50) < 1e-6 and any("-50.0" in n for n in q.notes), "there and back turns round once, and it says what does not add up")
    q = Racked({"crank": [[0, 45], [1, 45], [1.5, 0], [6, 0], [6.5, 45], [8, 45]]}, (0.0, 1.5), (80.0, 1.5))
    d = np.diff(q.free["crank"])
    check(d.min() > -1e-6 and np.abs(d[75:150]).max() < 1e-6 and abs(q.free["crank"][q.N - q.F] - 80) < 1e-6, "a stop in the middle stays one, and nothing turns back", "%.2f" % d.min())
    q = Racked(0, (0.0, 1.5), (300.0, 1.5))
    top = np.abs(np.diff(q.free["crank"])).max() * q.fps
    far = [Racked("auto", (0.0, v), (4.0, v), rack=False).skip["crank"] for v in (-0.01, 0.0, 0.01)]
    check(not any(far), "what stands still does not make a whole turn to get 4 degrees further", str(far))
    check(top < 120 and any("adds up to" in n for n in q.notes), "a stop that cannot be does not make it race, and is not kept quiet", "%.0f deg per second" % top)


def far_turns():
    """A crank on a rack is somewhere else after a turn, although it looks almost the same there."""
    axes = project.Axes({"crank": {"dir": "-y"}, "rack": {"kind": "slide", "dir": "x", "follows": "crank", "ratio": "94.248/360"}})
    good = lambda a, fine: max(h * np.exp(-((a - m) / 12) ** 2) for m, h in ((30.0, 0.80), (390.0, 0.78 + 0.1 * fine)))      # only the full picture shows which one it is
    S = types.SimpleNamespace(free={"crank": 0.0}, cam=None, frame=types.SimpleNamespace(w=1920), step=lambda *a, **k: None,
                              p=types.SimpleNamespace(axes=axes, unit=lambda x: 1.0, size=200.0))
    S.score = lambda s, free=None, seen=False, **k: (good((free or S.free)["crank"], s > 0.3), 500)
    was, fit.affected = fit.affected, lambda p, a: [0]
    try:
        r = fit.search_angle(S, "crank")
    finally:
        fit.affected = was
    check(r and abs(r[0][1] - 390) < 3 and any(abs(v - 30) < 3 for _, v in r), "tells 30 from 390 degrees where a turn makes a difference", str([(round(p, 2), round(v)) for p, v in r]))


def typing():
    exe = sys.executable
    check(util.typed(exe, "no-such-program") not in ("no-such-program", ""), "a program without a short name is called by its path", util.typed(exe, "no-such-program").replace(os.path.expanduser("~"), "~"))
    home, bash = os.path.expanduser("~"), util._bash
    try:
        for kind in ([True, False] if os.name == "nt" else [True]):
            util._bash = lambda: kind
            shell = shutil.which("bash" if kind else "powershell")
            if not shell or "system32" in shell.lower() and kind:        # that one starts a Linux
                continue
            word = util.typed(os.path.join(home, "a b", "x"))
            check(os.path.basename(home) not in word and (word[:2] == "& ") == (not kind), "a path with a space, for %s" % os.path.basename(shell), word)
            for path in (os.path.join(home, "a b", "x"), os.path.join(os.path.abspath(os.sep), "it's $HOME (1)", "gear\u2019s$(echo 1) %d `x`.mp4"), os.path.join(os.path.abspath(os.sep), "plain", "歯車_1.mp4")):
                text = util.typed(path) if path.startswith(home) else util.quoted(path)
                text = text[2:] if text[:2] == "& " else text
                r = subprocess.run([shell, "-c" if kind else "-Command", ("printf %%s %s" if kind else "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Write-Output %s") % text], stdout=subprocess.PIPE)
                got = r.stdout.decode("utf-8", "replace").strip().replace("\\", "/")
                got = got[1:2].upper() + ":" + got[2:] if kind and os.name == "nt" and got[:1] == "/" else got      # /c/Users of Git Bash
                check(got == path.replace("\\", "/"), "the terminal gets the path as it is", text)
    finally:
        util._bash = bash
    for text, cmd in doctor.install_help("python", False):
        check("numpy>=" in cmd and "-m pip install" in cmd and os.path.basename(os.path.expanduser("~")) not in cmd.replace("~", ""), "the install command does not show the name of the user", cmd)


def overwriting(folder, two):
    base = os.path.join(folder, "demo")
    check(r2c("demo", "-p", base)[0] == 2, "`demo` keeps a project that is there")
    own = os.path.join(folder, "own")
    os.makedirs(own)
    with open(os.path.join(own, "footage.mp4"), "w") as f:
        f.write("precious")
    with open(os.path.join(own, "footage.mp4")) as f:
        check(r2c("demo", "-p", own)[0] == 2 and f.read() == "precious", "`demo` keeps files that are there")
    for args, name in (((), "two.stl"), (("--split",), "two_1.stl")):
        q = os.path.join(folder, "new%d" % len(args))
        os.makedirs(os.path.join(q, "parts"))
        keep = os.path.join(q, "parts", name)
        with open(keep, "w") as f:
            f.write("precious")
        code, text = r2c("init", os.path.join(base, "footage.mp4"), "--parts", two, "-p", q, *args)
        with open(keep) as f:
            check(code == 2 and f.read() == "precious", "`init %s` keeps files that are there" % " ".join(args))
        code, text = r2c("init", os.path.join(base, "footage.mp4"), "--parts", two, "-p", q, "--force", *args)
        check(code == 0 and "NEXT:" in text, "`init --force %s` goes on" % " ".join(args))
    for a, text in ((("--angle", "output=3"), "an axis that follows another one"), (("--only", "gera"), "a part that does not exist")):
        code, out = r2c("parts", "-p", base, *a)
        check(code == 2 and "ERROR:" in out, "`parts` refuses %s" % text)
    sheet, seen = os.path.join(base, "work", "parts.png"), []
    for a, text in ((["crank=0,40,-90"], "several positions"), (["crank=0", "40", "-90"], "them in pieces, as a PowerShell function hands them over"), (["crank=0 40 -90"], "them in one piece with spaces")):
        code, out = r2c("parts", "-p", base, "--hide", "cover", "--angle", *a)
        with open(sheet, "rb") as f:
            seen.append(f.read())
        check(code == 0 and seen[-1] == seen[0], "`parts` draws %s" % text)
    for a in (["40"], ["crank="], ["crank=x"], ["crank=0,,30"], ["crank=0", "--angle", "40"]):
        code, out = r2c("parts", "-p", base, "--angle", *a)
        check(code == 2 and "ERROR:" in out, "`parts` refuses --angle %s" % " ".join(a))


def frames(folder):
    """Every frame must be the one that was asked for, wherever reading begins. Each picture of these videos is as bright as its number says."""
    if not util.find_ffmpeg("ffmpeg") or not util.find_ffmpeg("ffprobe"):
        print("  (without ffmpeg the reading of frames cannot be checked)")
        return
    w, h, n = 64, 48, 70
    grey = b"".join(bytes([20 + 3 * k]) * (w * h) + bytes([128]) * (w * h // 2) for k in range(n))
    number = lambda x: int(round((float(x.mean()) / 65535 * 219 - 4) / 3))
    for fps in ("24", "30000/1001", "60"):
        src, work = (os.path.join(folder, "numbers_%s%s" % (fps.split("/")[0], x)) for x in (".mp4", ""))
        subprocess.run([util.ffmpeg(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", "%dx%d" % (w, h), "-r", fps, "-i", "-", "-c:v", "libx264", "-crf", "8", src], input=grey, check=True)
        footage.ingest(src, work)
        clip = footage.Clip(work)
        wrong = [] if clip.n == n else ["%d frames" % clip.n]
        for k in (0, 1, 2, 23, 40, 66):
            got = [number(x) for x in clip.stream(k, k + 6)]
            if got != list(range(k, min(k + 6, n))):
                wrong.append("from %d: %s" % (k, got))
        one = (10, 11, 12, 13, 12, 50, 51, 9)
        got = tuple(number(clip.raw(k)) for k in one)
        check(not wrong and got == one, "frames of a video with %s per second are the ones that were asked for" % fps, "; ".join(wrong) or ("" if got == one else str(got)))


def fonts():
    from PIL import ImageFont
    with tempfile.TemporaryDirectory() as d:
        names = ["NotoColorEmoji.ttf", "NotoSansMonoCJKjp-Bold.otf", "DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSansMono-Bold.ttf", "NotoSerifCJK-Bold.ttc", "NotoSansCJK-Regular.ttc", "NotoSansCJK-Bold.ttc"]
        for i, n in enumerate(names):
            os.makedirs(os.path.join(d, str(i % 3)), exist_ok=True)
            open(os.path.join(d, str(i % 3), n), "w").close()
        found = util._font_elsewhere([d, os.path.join(d, "nothing here")])
        got = [os.path.basename(f) for f in found]
        check(got == ["NotoSansCJK-Bold.ttc", "NotoSansCJK-Regular.ttc", "DejaVuSans-Bold.ttf", "DejaVuSans.ttf"], "fonts in other folders", "%s" % got)
        check(not any(map(util._readable, found)) and "cannot be read" in (error(lambda: util.find_font(found[0])) or ""), "a damaged font file is not used")
    kind = types.SimpleNamespace(get_variation_axes=lambda: [dict(minimum=100, default=100, maximum=900, name=b"Weight"), dict(minimum=75, default=100, maximum=125, name=b"Width")])
    kind.set_variation_by_axes = lambda v: setattr(kind, "got", v)
    check(util._heavy(kind).got == [700, 100] and util._heavy(None) is None, "a font with many weights is used in bold")
    was, kept = util.find_font, dict(util._FONTS)
    try:
        util.find_font = lambda path=None: None
        util._FONTS.clear()
        big = util.font(40)
        if isinstance(big, ImageFont.FreeTypeFont):
            check(big.size == 40 and error(util.check_font) is None, "without a font of the system the one of Pillow is used")
        else:
            check(error(util.check_font) is not None, "without any font the message says so")
    finally:
        util.find_font = was
        util._FONTS.clear()
        util._FONTS.update(kept)


def workers():
    was = compose.memory_gb
    try:
        for gb, mp, most in ((8, 2.1, 3), (4, 2.1, 1), (None, 2.1, 3)):
            compose.memory_gb = lambda: gb
            check(1 <= compose.workers(None, mp) <= most, "processes for %s GB" % gb, "%d" % compose.workers(None, mp))
    finally:
        compose.memory_gb = was
    ask = "import os, sys; sys.path.insert(0, sys.argv[1]); import r2clib; print(os.environ['OPENBLAS_NUM_THREADS'], r2clib.BEFORE['OPENBLAS_NUM_THREADS'])"
    got = subprocess.run([sys.executable, "-c", ask, SCRIPTS], env=dict(os.environ, OPENBLAS_NUM_THREADS="2"), stdout=subprocess.PIPE).stdout.decode().split()
    check(got == ["1", "2"], "one thread for the matrix library, whatever the computer is set to", " ".join(got))


def main():
    t, folder = time.time(), tempfile.mkdtemp(prefix="r2c_small_")
    try:
        formulas()
        cycles()
        joints()
        no_way_round()
        far_turns()
        typing()
        demo.create(os.path.join(folder, "demo"))
        settings(os.path.join(folder, "demo"))
        model(folder)
        overwriting(folder, files(folder))
        frames(folder)
        fonts()
        workers()
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    print("\nRESULT: %s (%.0f s)" % ("%d of the checks failed: %s" % (len(bad), "; ".join(bad)) if bad else "everything is right", time.time() - t))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
