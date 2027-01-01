# Working on this skill

## Tests

Python 3.8 or newer with numpy, scipy and Pillow; the second one also needs ffmpeg and Blender. The first one leaves out the reading of frames if there is no
ffmpeg.

```bash
python tests/small.py                       # formulas, files, messages: 10 seconds
python tests/end_to_end.py NEW_FOLDER       # the practice video from start to finish: about 5 minutes with a graphics card, 10-20 without
python tests/points.py --count 6            # how wrong may the points be that somebody picks? a few minutes
```

GitHub runs the first two on Windows, macOS and Ubuntu (`.github/workflows/test.yml`), with small pictures and without a graphics card. Once more the first
one runs there with the oldest packages that are allowed.

Raise `version` in `.claude-plugin/plugin.json` when the programs change: people who installed the plugin get the change only then.

## Tasks for an agent

`skills/seamless-real-to-cg/evals/` holds five tasks that somebody could give to an agent, each with what a good result looks like. Give the agent that is
tested a copy of the skill **without** the folder `evals`, because the right answers are in there. Then run `place-files.sh` of the task in an empty folder, and
give the text of `prompt.md`.

`evals/video-and-stl-to-finished-clip/score.py PROJECT` compares a finished project with the true camera and the true angles.

## The practice clips

Both were made with Blender, from `tools/make_demo_clip.py` and `tools/pump.py`, so that camera and angles are known exactly. No footage of real people or
places is in this repository, and it should stay that way.

## Two licences

Scripts that import `bpy` run inside Blender and are under the GPL. They live in `skills/seamless-real-to-cg/scripts/blender/` (and
`tools/demo_clip_blender.py`). Everything else is under the MIT licence and must not import them; it starts Blender as a program of its own.
