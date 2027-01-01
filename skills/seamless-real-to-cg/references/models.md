# Getting the 3D shapes

Read this when there are no 3D files, when they are only STEP or IGES, when one file holds everything, when the parts are not where they belong, or when
`align` says that a part is not what was filmed.

Contents: [which files](#which-files) · [STEP and IGES](#step-and-iges) · [one file for everything](#one-file-for-the-whole-assembly) ·
[not in the assembled position](#files-that-are-not-in-the-assembled-position) · [no model](#there-is-no-model) ·
[the model is not what was filmed](#the-model-is-not-what-was-filmed) · [parts that change their shape](#parts-that-change-their-shape)

## Which files

Best: one file for each part that moves on its own, all exported from the assembly without moving anything, so that they share one coordinate
system. Fixed parts of different colours should be separate, too.

| format | needs |
|---|---|
| STL, OBJ, PLY, 3MF, NPZ (`V`, `F` arrays) | nothing |
| glTF/GLB, FBX, USD, .blend | Blender (needed anyway). They arrive with z up |
| DAE (Collada) | Blender 4. From version 5.0 on Blender cannot read it any more; ask for GLB, OBJ or STL instead |
| STEP, IGES | a CAD program, see below |

An STL that was made for printing is fine; its resolution is normally more than enough. Very fine files only cost time: `align` took half a minute with
3,000 triangles and four minutes with 860,000, and found the same. Small parts that cannot be seen in the video can stay away. But what can be seen
and is missing in the model vanishes at the cut.

**Check the size** in the table of `r2c.py parts`. Any unit will do, as long as it is the same for all files. If one file is in inches or metres,
give it a `"place": {"scale": 25.4}` or `1000`.

## STEP and IGES

Two free programs can convert them, and the tool finds them by itself when they are installed (`doctor` shows which):

- **SolidCraft** (MIT or Apache-2.0; Windows, macOS, Linux): <https://solidcraft.io/download>
- **FreeCAD** (LGPL): <https://www.freecad.org/downloads.php>

If it sits in an unusual place, set `R2C_SOLIDCRAFT` to `solidcraft-cli` or `R2C_FREECAD` to `freecadcmd`. Nothing has to be installed if the user can
export STL from their own CAD program (SolidWorks, Fusion, Onshape and so on all can). That is usually the quickest way, so ask first.

## One file for the whole assembly

`init VIDEO --parts assembly.stl --split -p PROJECT` makes a part of every separate solid and keeps them in place. They are called `assembly_1`,
`assembly_2`, …, the largest first. Look at `parts --view 30 20 --names` and rename them in project.json. Parts that move together get the same
`axis`; they do not have to be one file. Solids that touch each other stay apart as long as they do not share corners. If two parts were merged in
the export (one skin around both), they cannot be separated here; export them again one by one.

## Files that are not in the assembled position

Typical for files from a model site: every part lies flat on the print bed. Give each of them a `place` (see project-file.md):

1. Start with the largest fixed part, and leave it where it is.
2. Turn the next part with `rotate` until it stands the right way. Look at `parts --view`.
3. Run `parts` again. It prints the axis and the middle of round features *after* the turn. `move` is the difference between its hole and the hole it
   belongs to.
4. Repeat for every part, and compare the assembled model with the video from two sides.

If the user has the CAD file, exporting the assembly again is much faster than this.

## There is no model

The model has to come from the user. Do not start without it, and do not guess shapes: invented ones would explain a machine that does not exist. Ask once, and
say what would help:

> To change to CG I need the 3D model of what is in the video: STL, OBJ, 3MF or STEP, one file for each part that moves, also those inside, in the assembled
> position. It is usually in the CAD program it was designed in, on the page it was downloaded from, or in the CAD library of the manufacturer.

Before you ask, run `doctor` and look at the video, so that the same message can say what has to be installed and whether the footage will do (`frames` needs a
project, so use ffmpeg):

```
ffmpeg -i VIDEO -vf "fps=4,scale=480:-2,tile=5x8" -frames:v 1 overview.png
```

Respect the licence of a downloaded model.

Only if the user says that there is no model **and** asks you to draw one, draw the parts. What the video shows has to be exact. The inside can be simplified
as long as it is right in principle; then say so in the video or in the text that goes with it.

1. Get real measurements from the user: overall size, shaft distances, diameters, tooth counts. A photo from the front with a ruler next to it helps.
2. Draw the parts in a CAD program. SolidCraft has a command line (`solidcraft-cli run FILE --out part.stl`) and an MCP server, so an agent can draw in
   it; FreeCAD can be driven by Python. For simple parts (plates, shafts, gears) a short Python script that writes an STL is enough:
   `scripts/r2clib/demo.py` has functions for extrusions with holes and for gears (`extrude`, `circle`, `slot`, `gear`, `join`), and
   `scripts/r2clib/meshio.py` has `save_stl`.
3. Put them together in one coordinate system, and compare `parts --view` with real pictures from two sides before any matching.

Measure from the picture only as a last resort: `align` shows whether a shape fits, but it does not correct wrong shapes.

## The model is not what was filmed

People improve a part after printing it, or film another variant. `align` looks for that by itself:

- **Shape and place.** For every part that can be seen well it says how much of its outline lies on real edges. Small differences pass. If it is less than half at
  *both* cuts, and a little play does not explain it, the part is named.
- **Movement.** The angle of a driven part is measured in the footage and compared with its joint, if the part can be seen well and moves far enough around the
  cuts. A wrong direction, a `ratio` that is more than about 12 % off and a wrong `offset` are named, with the value that would fit.
- **Not seen:** parts that are hidden at both cuts or show only a few short edges, joints that hardly move there, and things that the real machine has and the
  model lacks. `build` lists the parts it could not judge. For these there is
  `work/align_compare.png`, the real picture next to the model. If the user changed the design after filming, ask about the inside, too.

`work/align_parts.png` shows each part in question three times: in the real picture, with its outline from the model (green: on a real edge), and as the model has it.
Go through the possible reasons in this order, because the first ones you can settle yourself:

1. The part is not in its place, or its joint is wrong: correct `place`, `ratio`, `offset`.
2. It has play: `"loose": true`.
3. It is right, but dark on dark, so there are no edges to find: `"accept": ["name"]` under `align`.
4. The real machine does not have it. If it is small, or was plainly taken off for filming, take it out of `parts`, and tell the user. If not, ask first: the file
   may belong to another version.
5. It is another version. Stop, show the user the picture, and ask for the right file. If there is none, the user decides whether this part may change its shape at
   the cuts. Only then write it into `accept`. It stays in `out/report.json` as a reminder, and you say it again at the end.

If nothing fits at all, it is another machine. Then do not make the video.

## Parts that change their shape

Belts, springs, membranes, flexible rings: make a row of meshes over one period with the **same** triangles in the same order (only the corners move),
and use `morph`:

```json
"belt": {"file": "parts/belt_00.npz", "morph": {"files": "parts/belt_*.npz", "axis": "crank", "period": 360}}
```

20-60 steps per period are enough; in between it is interpolated. NPZ files are written with `numpy.savez(name, V=corners, F=triangles)`.
