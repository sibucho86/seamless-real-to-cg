# project.json

Everything about one video is in this file. `r2c.py init` writes the frame of it, and you fill in the rest. Write only what you
need: what is left out has the default named here. Unknown entries are reported with a suggestion, so typing mistakes show up at
once. Entries whose name starts with `_` are ignored and can hold notes.

Contents: [units, pixels, times](#units-pixels-times) · [video](#video) · [parts](#parts) · [axes](#axes) · [cut](#cut) ·
[align](#align) · [cg](#cg) · [look](#look) · [text, audio, output](#text-audio-output) · [what to run again](#what-to-run-again)

## Units, pixels, times

- Angles are degrees, times are seconds, lengths are the units of the 3D files.
- **Pixels** belong to the working size, `work_width` × `work_height` in `work/info.json`. The centre of the top left pixel is
  (0, 0), x goes right, y goes down. The rulers of `r2c.py frames --at …` show exactly these numbers, also in a magnified piece.
- There are **three clocks**:

| clock | used by | starts |
|---|---|---|
| footage | `cut`, `align.exclude`, `audio.loop`, `frames` | at the start of the video, or of `video.trim` |
| CG | everything in `cg`, `preview --at` | at `cut.in` |
| finished video | the checks, a video player | at the start. CG second t is at `cut.in + t`; the way back starts at `cut.in + cg.seconds - cut.fade` |

## video

```json
"video": {"file": "footage.mp4", "short_side": 1080, "fps": null, "trim": null}
```

| entry | meaning |
|---|---|
| `file` | the video, relative to the project folder or with the full path. It is only read |
| `short_side` | largest size to work in and to deliver (short side). Smaller videos are not enlarged. 2160 takes about four times as long as 1080 |
| `fps` | `null` takes the rate of the video. Phones record a varying one; it is made even here. A video with 60 pictures per second needs twice as many CG pictures as one with 30; `30` halves the time |
| `trim` | `[start, end]`: use only this part. Time 0 is then the start of this part |

`up` (`"z"`, `"y"`, `"-x"` or three numbers) says which way is up in the 3D files. It does not turn them; coordinates stay as they
are in the files. `table` is the height of the surface the machine stands on, measured along `up`: `"auto"` is the lowest point of
the fixed parts, `null` means that there is none (the thing is held in the hand, or hangs).

## parts

```json
"parts": {
  "base":  {"file": "parts/base.stl",  "color": "#2c3038"},
  "crank": {"file": "parts/crank.stl", "color": "#eceae4", "axis": "crank", "finish": "glossy"}
}
```

| entry | meaning |
|---|---|
| `file` | STL, OBJ, PLY, 3MF, NPZ; glTF, FBX, USD, .blend (through Blender; DAE only through Blender 4); STEP, IGES (through a CAD program) |
| `color` | the colour of the real part. Where the part can be seen at the cuts it is measured in the video, so a rough value is fine. For hidden parts this value counts |
| `finish` | `plastic` (default), `matte`, `glossy`, `metal`, `rubber` |
| `axis` | the joint this part moves with. Without it the part is fixed. Several parts may have the same axis |
| `loose` | `true` when the real part does not sit exactly where the model says (play, tilt). Parts with the same text, such as `"loose": "stand"`, shift together |
| `place` | `{"scale": 1, "rotate": [rx, ry, rz], "move": [x, y, z]}`: scale first, then turn about the x, y and z axis of the coordinate system (in this order), then move. Or a 4×4 matrix. For files that are not in the assembled position |
| `morph` | a part that changes its shape: `{"files": "parts/belt_*.npz", "axis": "crank", "period": 180}`, one file per step over one period, all with the same triangles |

All parts together must show the machine **assembled**, in one common coordinate system. That is what you get when the parts of an
assembly are exported without moving them. Files laid out for printing need `place` (see models.md).

## axes

An axis is one joint. A *free* axis gets its value from the video, usually just the crank. All others follow it.

```json
"axes": {
  "crank":  {"at": [0, 24.5, 25], "dir": "x"},
  "output": {"at": [0, 24.5, 61], "dir": "x", "follows": "crank", "ratio": "-12/36"},
  "rod":    {"kind": "slide", "dir": "z", "follows": "crank", "expr": "20*cos(crank) - 20"},
  "cam":    {"kind": "slide", "dir": "y", "follows": "crank", "curve": [[0, 0], [90, 4], [180, 0], [270, 4]]}
}
```

| entry | meaning |
|---|---|
| `at`, `dir` | any point on the axis, and its direction (`"x"`, `"-y"` or three numbers) |
| `kind` | `turn` (default, degrees) or `slide` (a length along `dir`) |
| `follows` + `ratio` | moves with another axis. Write gears as a fraction (`"-12/36"`), so that the full cycle can be worked out. Numbers only, one fraction at most. For a slide it is the length per degree: a screw that moves its nut by 2 per turn has `"2/360"` |
| `expr` | a formula with the names of other axes: `+ - * / ** %`, comparisons, `a if c else b`, `sin cos tan asin acos atan atan2 sqrt abs min max floor mod ramp(x, from, to) pi`. Angles in degrees, up to 600 characters |
| `follows` + `curve` | a table `[position, value]` for cams, with rising positions inside one turn. It is smoothed, and repeats every 360° of a turning axis, so 360 needs no entry (or the same value as 0) |
| `on` | this joint is carried by another one: a planet gear by its carrier |
| `offset` | added to the value of a following axis, to correct its phase |

**Zero** is the position in the files. Gears that mesh in the files stay in mesh.

**Direction.** A positive angle turns like a right-handed screw: when `dir` points at you, it goes anticlockwise. Give parallel
shafts the same `dir`. Then two gears that touch on the outside have a negative ratio, -(teeth of the driver)/(teeth of the driven
gear); a gear inside a ring gear, a belt and a chain have a positive one. If you turn one of the two `dir` round, the sign changes
as well.

**Where the axis is.** `r2c.py parts` suggests up to two lines per part: the middle of its round outline, and its largest hole or
shaft. For a gear both should agree. If they do not, or if there is a `-`, take the hole the shaft runs in, or the axis of a part on
the same shaft.

**Test** with `r2c.py parts --view AZ EL --hide cover --angle crank=0,15,90,200`: one picture per position, side by side. The centres
must stay, a tooth must sit in every gap, and rods must stay on their pins. `--angle` takes free axes only.

A free slide (something pushed by hand) works like a free turning axis: its value is a length, and its speed is a length per second.

**Common joints.** The capital letters stand for numbers of your machine: write `"-12/36"`, not `"-Z1/Z2"`.

| machine | the following axis |
|---|---|
| gears side by side, Z1 drives Z2 | `"ratio": "-Z1/Z2"` |
| gear inside a ring gear; belt, chain | `"ratio": "Z1/Z2"` |
| rack and pinion (module M, Z teeth) | slide, `"ratio": "(3.1416 × M × Z)/360"` worked out as a number, such as `"94.248/360"`, with the sign that fits |
| screw and nut | slide, `"ratio": "H/360"` with the lead H, which is the pitch × the number of threads. If the nut goes the wrong way in `parts --angle`, take the minus sign: it depends on the thread, and on which of the two turns |
| planetary gear, ring R fixed, sun S drives | carrier: `"follows": "sun", "ratio": "S/(S+R)"` worked out, such as `"12/60"`; planet with P teeth: `"on": "carrier", "follows": "carrier", "ratio": "-R/P"` |
| cam and follower | slide (or turn) with `curve` |
| crank, connecting rod, piston | see below |

Crank radius R, rod length L (pin to pin), and the crank pin standing P degrees from the direction of the piston in the files (here both are measured
in the turning direction of the crank):

```json
"crank":  {"at": [0, 0, 30], "dir": "-y"},
"piston": {"kind": "slide", "dir": "x", "follows": "crank",
           "expr": "R*cos(crank + P) + sqrt(L**2 - (R*sin(crank + P))**2) - X0"},
"rod":    {"at": [X0, 0, 30], "dir": "-y", "on": "piston", "follows": "crank",
           "expr": "asin(R/L*sin(P)) - asin(R/L*sin(crank + P))"}
```

X0 is the distance from the crank shaft to the piston pin in the files, `R*cos(P) + sqrt(L**2 - (R*sin(P))**2)`. The rod is carried by the piston (`on`) and
only turns about its pin. With R = 9, L = 30 and the crank pin standing straight up in the files (P = 90):

```json
"crank":  {"at": [0, 0, 30], "dir": "-y"},
"piston": {"kind": "slide", "dir": "x", "follows": "crank", "expr": "9*cos(crank + 90) + sqrt(30**2 - (9*sin(crank + 90))**2) - 28.618"},
"rod":    {"at": [28.618, 0, 30], "dir": "-y", "on": "piston", "follows": "crank", "expr": "asin(9/30) - asin(9/30*sin(crank + 90))"}
```

## cut

```json
"cut": {"in": 10.0, "out": 11.5, "fade": 0.5, "settle": 0.8}
```

`in`: the real picture starts to turn into CG. `out`: the moment of the footage the CG comes back to. The real video between the two
is left out. `fade` is the length of each crossing, `settle` the time after it (and before the way back) in which the photo on the
parts gives way to CG materials. There must be a little video before `in`, and at least `fade` seconds and one frame after `out`.

## align

```json
"align": {
  "focal_35mm": null, "focal_lock": false,
  "exclude": [{"poly": [[0, 400], [300, 420], [280, 1079], [0, 1079]], "from": 9.8, "to": 10.6}],
  "accept": [],
  "in":  {"points": [["base#17", 903, 991], [[47.5, 49, 0], 553, 825]], "angles": {}},
  "out": {"points": [], "angles": {}}
}
```

| entry | meaning |
|---|---|
| `in.points` | pairs of a place on a **fixed** part and where it is in the frame of `r2c.py frames --at in`. Six or more, not all on one plane (four is the minimum). `"base#17"` is a number from `r2c.py parts --view`; `[x, y, z]` works, too |
| `in.angles` | `{"crank": 128}` when the search finds the wrong angle. It is then looked for within 25° of this value, and the value also says which turn is meant (128 or 488) |
| `out` | the same for the second cut (`frames --at out`). Normally empty, because the camera is followed from the first one |
| `exclude` | areas to ignore: hands, cables, things that are not in the model. Without `from` and `to` for the whole video |
| `accept` | parts that may look different at the cuts, by name, or `"in"` and `"out"` for a whole cut. Without it, `preview` and `build` do not start as long as a part does not match the footage. Only with the user's consent, or when the outline is right and merely hard to see |
| `focal_35mm` | the lens as 35 mm equivalent, if the tool says that it cannot tell. Main cameras of phones have about 24-28 for photos, and 10-20 % more in video mode |
| `focal_lock` | `true`: use exactly this lens |

## cg

```json
"cg": {
  "seconds": 15.0, "speed": "auto", "period": "auto",
  "camera":  [{"t": 2.0}, {"t": 4.6, "orbit": -22, "lift": 4, "zoom": 1.25, "look": "gear"},
              {"t": 10.2, "orbit": -22, "lift": 4, "zoom": 1.25, "look": "gear"}, {"t": 12.8}],
  "effects": [{"do": "ghost", "part": "cover", "from": 1.8, "to": 12.8}],
  "labels":  [{"text": "36 teeth", "at": "gear", "from": 6.0, "to": 10.4, "offset": [190, -190]}],
  "captions": [{"text": "3 turns in, 1 turn out", "from": 7.6, "to": 11.8}]
}
```

| entry | meaning |
|---|---|
| `seconds` | length of the CG part (default 12), with both crossings. It must be longer than 2 × (`fade` + `settle`) and 4 frames, 2.8 seconds with the defaults |
| `speed` | `"auto"` goes on with the real speed. A number (degrees or length per second), `{"crank": 180}`, or a table `{"crank": [[0, 300], [5, 90], [12, 300]]}` to slow down for a detail |
| `period` | the crank must come back to the real angle. `"auto"` finds out after how many degrees all axes are back, or the picture looks the same again (equal teeth, a symmetrical wheel). Only if that is wrong, set it: `{"crank": 360}`. A rack or a screw never comes back by turning on; then the CG ends exactly where the footage goes on, and `speed` has to lead there: `[[0, 180], [5, 180], [7, -180]]` goes forward and back |

**`camera`** is a list of keys. Between two keys it moves smoothly.

| in a key | meaning |
|---|---|
| `t` | CG seconds, between `fade` and `seconds - fade` |
| `orbit`, `lift` | degrees around and above the real view |
| `zoom` | 1.25 = a quarter closer |
| `look` | a part or `[x, y, z]` to keep in the middle. A part means its middle in the files; the camera does not follow it when it moves |
| `shift` | `[x, y]` pixels on a 1920 wide picture |

What a key leaves out is **as in the real view**, not as in the key before. So `{"t": 2.0}` is the real view, and to stay close for a
while you write the same key twice, for the start and for the end.

**`effects`**: each has `do`, `part`, `from`, `to`, and `ease`, the time to come and to go (0.8). `part` is a name, a list, or a pattern:
`"tooth*"`, `["*", "!base"]` for all but the base.

| `do` | meaning |
|---|---|
| `ghost` | see-through; `amount` 0-1 (default 0.92) |
| `hide` | gone |
| `tint` | another `color`; `amount` 0-1 (default 0.85) |
| `move` | shifted `by: [x, y, z]`, for exploded views |
| `cut` | cross-section: `at` is a point on the plane, `dir` points to the side that is taken away. One direction per part |

They have to lie between `fade` and `seconds - fade`. The photo is on the parts until `fade + settle`, and again from
`seconds - fade - settle`, so keep them inside that; `preview` prints a note otherwise.

**`labels`** have a line to `at`: a part, a place on it (`"part#number"` or `["part", [x, y, z]]`), or a fixed point `[x, y, z]`. `offset` is where the text sits from there, to
the right and down, in pixels on a picture with a short side of 1080. `color` replaces `text.accent`. **`captions`** are at the bottom.
Both may have several lines (`\n`).

## look

| entry | default | meaning |
|---|---|---|
| `table_color`, `backdrop_color` | `"auto"` | taken from the video |
| `light` | `"auto"` | fitted to the video; `"studio"` is a neutral light |
| `photo` | `true` | lay the real picture on the CG at the cuts. This is what hides them |
| `samples` | 128 | render quality. 64 is often enough, 256 for dark glossy parts |
| `size` | 1.0 | 0.5 draws the CG at half the size and enlarges it: about a quarter of the time, a little softer. The video keeps its size |
| `shutter` | 0.3 | blur of moving parts while they wear the photo, as a share of the time of one frame. 0 = sharp. The CG in the middle has no motion blur |
| `denoise` | `true` | |

## text, audio, output

```json
"text":   {"font": null, "size": 1.0, "color": "#ffffff", "accent": "#ffb000"},
"audio":  {"cg": "loop", "loop": null, "file": null, "gain_db": -4},
"output": {"name": "movie", "crf": 17, "light": true, "no_text_version": false}
```

| entry | meaning |
|---|---|
| `text.font` | a font file. Without it a font of the system is used, one with Japanese letters if there is one. If the preview shows boxes instead of letters, set a font that has them |
| `audio.file` | a sound file to play under the CG. It wins over `cg` |
| `audio.cg` | `"loop"` repeats a piece of the real sound under the CG, `"none"` is silent |
| `audio.loop` | `[from, to]` in footage seconds: which piece. Without it the two seconds before `cut.in` (or after the second cut, if there is not enough) |
| `audio.gain_db` | loudness of what plays under the CG |
| `output.name` | name of the files in `out/`: `NAME.mp4`, `NAME_small.mp4`, `NAME_no_text.mp4`, `NAME_draft.mp4` |
| `output.crf` | quality of the mp4; smaller is better and larger in size |
| `output.light` | also write `NAME_small.mp4`, 1280 pixels on the long side, for phones and chats |
| `output.no_text_version` | also write one without labels and captions |

A video without sound and without `audio.file` gives a silent result.

## What to run again

| changed | run |
|---|---|
| `video` | `ingest`, `align`, then `preview` or `build` |
| `parts` (file, place, axis, loose, morph), `axes`, `up`, `table`, `cut`, `align` | `align`, then `preview` or `build` |
| `color`, `finish`, `look`, `cg`, `text`, `audio`, `output` | `preview` or `build` |

The tool notices most of this and says so. `build` draws only the pictures that change.
