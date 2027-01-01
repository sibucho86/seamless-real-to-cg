---
name: seamless-real-to-cg
description: >-
  Make a video that goes from real footage to matching 3D CG and back with no visible cut, to explain what happens
  inside a machine, mechanism, product or 3D-printed object. Input: the footage, and the 3D model of what was filmed
  (STL, OBJ, 3MF, STEP, glTF). Covers the whole job from zero: finding out which free software is missing (Blender,
  ffmpeg, Python packages; CAD only for STEP), checking the model against the footage, matching camera, motion and
  light, see-through and cutaway views, labels, rendering, sound and checks. Use it whenever someone wants an explainer,
  X-ray or cutaway video that starts from real footage, a match cut or a live-action-to-CG transition, even if they have
  not mentioned a 3D model yet, and also to repair such a video (double edges at the cut, wrong light). Typical requests:
  「実写から3DCGにシームレスにつないで」
  「現実の動画がそのままCGに切り替わって中の仕組みを説明する動画」「同じ画角でCGに切り替えて」「CGとの境目を直して」.
  Not for AI-generated video, renders without footage, ordinary video editing or plain CAD conversion.
license: MIT; the files in scripts/blender are GPL-3.0-or-later (see LICENSE and scripts/blender/LICENSE)
---

# Real video → CG at the same angle → real video

The result is one mp4: real footage, CG that takes over at the same camera position and in the same light, an explanation of
the inside, and the real footage again.

**Why the cut cannot be seen.** Around both cuts the tool works out the real camera and the joint angles, frame by frame. Then
it lays the *real picture* on the CG shapes, the table and the background. At the cut the CG looks like the photo because it
wears the photo; only afterwards the photo gives way to CG materials. This is only as good as the shapes sit on the picture: a
few pixels off, and the viewer sees double edges. So step 4 deserves the most care, and you open the pictures of every step
yourself. Numbers tell you what is clearly wrong. Whether it is good, you have to see.

**What is only in the footage** goes with the photo: a wall, a cable, a tool on the table. Between the cuts the model stands alone on a
plain table in front of a plain background; `look` sets their colours, but it cannot keep the wall. That is how it is meant: the camera can move then,
and no footage shows what is behind the machine. Tell the user when you show the preview.

**Let the commands make all the pictures**, up to the finished mp4. A script of your own that renders the parts and pastes them over the footage may look quicker,
but all that hides the cuts is in `preview` and `build`: the photo on the shapes, shadows, blur, grain, sound, and the checks at the end. If
something cannot be done with the entries of `project.json`, tell the user what is not possible instead of building around it.

`R2C` stands for `python "<folder of this SKILL.md>/scripts/r2c.py"` (or `python3`, `py -3`). Every command ends with a line
`NEXT:` that says how to go on. Exit codes: 0 done, 1 a check did not pass, 2 something has to be corrected first (the message
says what), 3 not all pictures are drawn yet: run the same command again.

| step | command (each with `-p PROJECT`) | open | go on when |
|---|---|---|---|
| 0 | `doctor` (no project needed) | | it says "ready" |
| 1 | `init VIDEO --parts FILES…` | | the project folder is there |
| 2 | `parts`, `parts --view 30 20 --hide cover --angle crank=0,40,90` | `work/parts.png` | colours and joints are filled in, and the model moves like the real machine |
| 3 | `frames` | `work/frames.png` | `cut.in` and `cut.out` are chosen |
| 4 | `parts --view AZ EL`, `frames --at in`, `align` | `work/align_in.png`, `work/align_out.png`, `work/align_compare.png` | the outlines lie on the real edges at both cuts, and the model is what was filmed |
| 5 | `preview` | `work/preview.png`, `work/preview.mp4` | the story is right, and the user has seen it |
| 6 | `build light`, `build --draft`, `build` | `work/light.png`, then the draft | light and colours fit the real picture |
| 7 | (`build` ends with the checks) | `out/check.png`, the video itself | you have looked at both cuts in full size |

## 0. What is needed

**From the user**, asked once at the start, in one message: the video (the original from the phone or camera, not a small copy from a
chat), the 3D model of what is in it, what the viewer should understand in the end, and what the video is for (length, language,
with or without text). Find out the rest yourself from the files and the
picture: joints, tooth counts, matching points. Ask again only when the material contradicts itself (see the table below).
Numbers and names on the screen must come from the user or from the model; do not make any up.

Only STEP, one file for everything, or parts that are not assembled: [references/models.md](references/models.md).

**On the computer:**

```
R2C doctor
```

It looks for every program, really tries ffmpeg and Blender by drawing a test picture, and prints the install commands for this
system for what is missing. What is there already is used as it is; nothing has to be installed twice. Needed are Blender,
ffmpeg and three Python packages. A CAD program is needed only if the shapes exist only as STEP or IGES, or have to be drawn
first. If there is no Python at all, or for other systems and slow computers, see
[references/software.md](references/software.md). Installing software is the owner's decision: say what is missing and why, show
the commands, and wait for a yes.

**First time?** `R2C demo -p r2c-demo` makes a practice project from a small bundled clip. `align`, `preview` and
`build --draft` with `-p r2c-demo` turn it into a complete video in a few minutes. Its `project.json` is finished and good to
copy from.

### If the 3D model is missing, or is not what was filmed

The CG shows exactly the shapes it gets. So there is no video without them, and none with the wrong ones that pretends to be right.

| what you find | what you do |
|---|---|
| no 3D files | Do not start the project, and do not make shapes up. Ask for them once: STL, OBJ, 3MF or STEP, one file for each part that moves, also those inside, in the assembled position. They come from the CAD program, or from the page the model was downloaded from. What you can do before that, and what to do if there is no model: [references/models.md](references/models.md) |
| other colours or units, parts as they lie on the print bed, one file for everything | Go on, and correct it yourself (step 2) |
| small things the model lacks: screws, labels, cables | Go on. They fade away with the photo. Say so when you show the preview |
| it moves differently: direction, ratio, position | The footage is right. Correct the joint; `align` says what would fit. If nothing fits, it is another version |
| one part has another shape, is missing, or does not exist in reality | `align` names it, draws `work/align_parts.png` and stops. Something small, or something that was plainly taken off for filming, you take out of `parts`, and say so. Otherwise show the user the picture and ask: is there a file of the filmed version, or may this part change its shape at the cuts? Only a yes goes into `align.accept` |
| nothing fits, although points, `up` and places are right | No video. Show the user `work/align_in.png`, and ask for the right model or for other footage |

Small differences are normal, because prints shrink and parts have play. `align` lets them pass and stops only if most of the outline of a part is off at
both cuts, or if a part clearly moves differently. Some things it cannot see: what is hidden or very small, what hardly moves around the cuts, and what the model lacks. For that,
compare the columns of `work/align_compare.png` yourself.

## 1. Start a project

```
R2C init VIDEO --parts base.stl crank.stl … -p PROJECT
```

Take a new, empty folder; nothing that is there is overwritten without `--force`. The 3D files are copied into `PROJECT/parts`.
The video stays where it is and is only read. Steps write to `PROJECT/work` (can be deleted at the end), results go to
`PROJECT/out`. `--split` makes one part of every separate solid, for a file that holds the whole assembly. `--up y` if the files
use y as "up".

## 2. Describe the machine

`R2C parts` prints a table and draws the model from eight sides; with `--view 30 20 --names` you see which part is which. Check
the overall size against the real thing: a wrong unit shows up here. Then edit `PROJECT/project.json` (all entries are described
in [references/project-file.md](references/project-file.md)):

- the colour of each part, as it is in the video. Parts that can be seen there are measured later; for hidden ones your value counts,
- the joints, under `axes`. The table suggests lines each part is round about, from its outline and from its largest hole. These
  are hints: an axis has to go through the shaft hole of the part *and* through its bearing in the frame,
- which part moves with which axis. Usually one axis is free, the crank, and the others follow it by `ratio`, `expr` or `curve`.

Test the movement before you go on, with the cover out of the way: `R2C parts --view 30 20 --hide cover --angle crank=0,15,40,90,200`
draws one picture per position. Gears must stay on their centres with the teeth of one in the gaps of the other, and rods must
stay on their pins and in their guides. If a disc covers the pins, look from the other side (`--view 180 0`, and `--hide` what is in the
way there). Everything later builds on this.

## 3. Choose the cuts

`R2C frames --count 24` shows the whole video with time, movement and sharpness; `--start 9 --end 12 --count 30` looks closer.
Set `cut.in` (real → CG) and `cut.out` (CG → real). A good moment: no hand over the machine from half a second before to one
second after it, the whole machine and some table in the picture, steady speed, little blur. The real video between the two is
left out, so keep them one to three seconds apart; cut away long stretches in which nothing happens.

## 4. Match camera and joints

1. `R2C parts --view AZ EL --only base frame` numbers the corners and hole centres of these parts. Choose the view so that it
   looks like the video.
2. `R2C frames --at in` shows the frame that is matched, with rulers. It is the middle of the crossing, half a `fade` after `cut.in`.
   `--box X Y W H` magnifies a piece of it.
3. Write at least six pairs into `align.in.points`, such as `["base#17", 903, 991]`. (A shape without corners has no numbers:
   `parts --view AZ EL --pick X Y …` gives the `[x, y, z]` of any place on it.) Take **fixed** parts only, spread over the
   picture and not all on one plane. A few pixels of error do not matter, because the outlines are fitted afterwards.
4. `R2C align`, then open `work/align_in.png` and `work/align_out.png`.

Good is: green dots along most outlines, and no outline that runs *beside* its real edge over a longer stretch. Look at the
corners of the base, the cover, the hubs and the tip of the crank in full size. `[pass]` alone is not enough, `[warn]` means
that the tool itself has doubts, and single red specks where black meets black are nothing to worry about. The usual cures are
`loose` for parts with play, `exclude` for hands, and `angles` when the crank was found in the wrong place. The second cut needs no
points as long as the camera was not put down in between. All of this is in [references/align.md](references/align.md).

If `align` names a part that does not match, go through the table in step 0. Until that is settled, `preview` and `build` do not
start.

If it does not get there because the footage does not allow it (hands everywhere, everything out of focus), show the user the
picture and suggest another moment or a new take. That is cheaper than polishing.

## 5. Write the story

Fill `cg` in `project.json`. A pattern that works for most machines: hold still for a moment after the change, make the cover
see-through or cut it open, move closer, colour the parts one after the other in the order in which the force passes through
them, show the key number for at least two seconds, move back, close the cover. One idea at a time; 10 to 20 seconds are usually
enough. Recipes: [references/story.md](references/story.md).

```
R2C preview --at 5 7.5 -p PROJECT   # single moments (seconds of the CG part) → work/preview_at.png
R2C preview -p PROJECT              # the whole video in small, a minute or two, without Blender
```

Is the important part visible? If a disc or an arm is in front of it, make that see-through as well (`ghost` with `amount` 0.7-0.8), or look from
another side. Does text cover it? Do parts run into each other? Changes are cheap now and expensive after
rendering. Show the user `work/preview.mp4` before the long render, and say how long the render will take.

## 6. Build

```
R2C build light -p PROJECT     # fits light and colours; compare the real and the CG column in work/light.png
R2C build --draft -p PROJECT   # half size, real materials: out/NAME_draft.mp4
R2C build -p PROJECT           # the real thing: out/NAME.mp4 and out/NAME_small.mp4
```

In `work/light.png` the CG has to be as bright and as white as the real machine, not brighter. The footage is never changed: if the
two differ, something misled the match, and [references/trouble.md](references/trouble.md) says what to do. After the first
pictures the command says how long it will take. If your tools have a time limit, run it in the background, or add
`--minutes 8`: drawing then stops in between, and the same command goes on where it stopped. Pictures that are still right are
never drawn again, so a new label costs only the time to put the video together.

## 7. Check and hand over

`build` ends with checks: length, frame rate, sound, colour and brightness at both cuts, sudden jumps, burnt-out white. They
cannot see everything. Open `out/check.png`:

- **The two rows on top** show the middle of each crossing. "real" and "CG with the photo" must look the same. Thin lines along all edges
  are normal in "difference". Clearly thicker ones along a single part mean that this part is off: back to step 4.
- **The story pictures**: text readable, nothing covered, nothing missing.

Then look at both cuts in the finished video, frame by frame and in full size. At its end `build` prints the two ffmpeg commands that take them out.

Listen to the sound at the cuts, or ask the user to. Then hand over `out/NAME.mp4` (and `NAME_small.mp4` for a phone), say what
you checked, and say openly what is not perfect: also what was let through with `align.accept`. Repairs: [references/trouble.md](references/trouble.md).
