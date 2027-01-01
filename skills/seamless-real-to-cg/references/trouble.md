# When something looks wrong

Look at the picture first, then find the row. Causes are listed in the order in which they usually occur.

Contents: [at the cuts](#at-the-cuts) · [light and colour](#light-and-colour) · [in the CG part](#in-the-cg-part) · [sound and file](#sound-and-file) ·
[errors](#errors-and-stops)

## At the cuts

| what you see | cause | cure |
|---|---|---|
| double edges on one part during the crossing | the part sits differently in reality | `loose` for this part (align.md) |
| double edges everywhere | the camera is not exact | look at `work/align_in.png`; better points |
| double edges only on the turning parts | crank angle, or blur: the real one is smeared, the CG is sharp | `align.in.angles`; `look.shutter` (0.3 is normal for phones in daylight, 0.5 in dim light) |
| a jump in speed when the CG starts | the real crank changes its speed there | cut at a moment of even speed; the first value of `cg.speed` near the real speed |
| a part changes its shape, appears or vanishes | the model is not exactly what was filmed | models.md, "The model is not what was filmed" |
| a hand or cable fades away | it is at the cut | another moment. If that is impossible: `exclude`, and accept it |
| a ghost of a moving part on the base or the table | the part covered that place in every frame, so there is no real picture of it | another moment, or a shorter `settle` |
| the table ends, or its pattern smears far outside | the CG camera looks at places the real camera never saw | start the camera move after `fade + settle` |
| the picture breathes or trembles | the real camera shakes, and following it failed for a few frames | "lowest agreement" in the output of `align`; a calmer moment |

## Light and colour

The real video is never changed. The CG is matched to it: first the lamps, from the shadows; then the colour of every part that can be seen at the cuts is
*measured* in the picture. `color` in project.json is where that starts, so changing it hardly changes a visible part. It does count for
parts that are hidden at the cuts. To judge, compare "real" with "CG without the photo" in `work/light.png`.

| what you see | cause | cure |
|---|---|---|
| a hidden part has an odd colour | nothing in the picture to measure | correct its `color`; take it from a photo of the open machine |
| a visible part has the wrong colour | its outline is not where the part is, so something else was measured | back to `align`. If a hand, a label or a lamp covers most of it: `exclude` |
| all CG parts too bright or too dark | a window, lamp or reflection in the picture misleads the match | `exclude` it, then `build light` |
| white parts are plain white, without shape | the real video is burnt out there, and the CG follows it | normal to a degree. If it hurts, take a moment with less light, or `tint` the part with a light grey while it is explained |
| the shadow is on the wrong side | there are too few flat faces to see where the light comes from | more of the table in the picture, or `"light": "studio"` (a neutral soft light that is not matched) |
| the table has the wrong colour | a pattern, a cloth or a tray: one colour stands for all of it | `table_color`, `backdrop_color` |
| CG looks cleaner than the footage | dust, layer lines and scratches are not in the model | leave it. After the crossing nobody compares |
| an HDR phone video (iPhone, Pixel) looks pale or burnt out in another program | that program does not convert HDR | nothing: the tool converts it to normal video (SDR, BT.709). Compare with its own `frames` picture |

A colour difference above 5 in the output of `build light` is no error by itself. A patterned table, layer lines or gloss give 6 to 10 although the picture looks
right. Look at it.

## In the CG part

| what you see | cause | cure |
|---|---|---|
| dark spots or flicker where two parts touch | two faces lie exactly on top of each other | make one part 0.05 mm smaller or longer in the model |
| a part flickers between inside and outside | its surface is turned inside out, or open | repair the mesh, or export it again; `parts` marks parts that are not closed |
| the cut face is empty | the part is not a closed solid | the same |
| parts run through each other | ratio, sign or phase of a joint | `parts --view AZ EL --hide … --angle crank=0,15,40`; `offset` for the phase |
| fast gears seem to stand still or to run backwards | they move by about one tooth per frame | slow down with `cg.speed` |
| grain in dark glossy places | too few samples | `"samples": 256` |
| thin stripes crawl along fine threads or teeth | details smaller than a pixel | closer camera, or hide the part |
| text is hard to read | it lies on the machine, or is too small for phones | `offset`, `text.size` 1.3 |

## Sound and file

| what you see | cause | cure |
|---|---|---|
| an echo, or a word that repeats under the CG | speech in the looped seconds | `audio.loop` with quiet seconds, or `"cg": "none"` |
| the file does not play on an old phone or TV | too large for it | give `NAME_small.mp4` |
| the file is too large to send | | `NAME_small.mp4`, or `"crf": 20` |

## Errors and stops

Each error says what to do in the line `NEXT:`. Some more hints:

- **Blender stops without a picture**: the message shows its last lines; the whole log is in `work/cg/*.log` (`work/cg_draft/*.log` for a draft,
  `work/light/*.log` while fitting the light). "Out of memory": close other programs, `"size": 0.5`, or `--device cpu`.
- **"The 3D model does not match what was filmed"**: `align` has named a part, and nobody has settled it yet. See align.md, "A part does not match".
- **Exit code 3**, "pictures are left": no error, the time was up. Run the same command again.
- **The computer went to sleep, or the program was closed**: run the same command again. Finished pictures are kept.
- **Nothing changes after editing project.json**: the story only needs `build`; parts, joints and cuts need `align` again, and the tool says so.
- **It was finished, and now everything is drawn again**: shapes, light, camera or colours changed. That is intended; a picture is kept only when nothing
  in it changed.
- **`check.png` or `report.json` does not fit the video**: a draft and the final video write to the same files. The last `build` counts.
