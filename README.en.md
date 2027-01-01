# seamless-real-to-cg

A skill for AI agents (Claude Code, Codex). It turns real footage of a machine into CG at the same camera angle with no visible cut, shows how the
inside works, and comes back to the real footage.

[日本語](README.md)

![From the video to CG, the cover turns see-through, the gears are explained, back to the video](docs/demo.gif)

Made from the practice material that comes with the skill. In this sample the "real" part is a stand-in, too: it was made with Blender for practising.

## What it does

- Takes a video and the 3D model of what is in it (STL, OBJ, 3MF, STEP and others), and works out the camera position, the lens and the angle of the crank.
- Checks, for every part that can be seen well, whether the model has the shape and the movement of the filmed object.
- Matches light direction, colours and brightness, and renders the CG with Blender.
- At the cut, the real picture lies on the CG parts, the table and the background. Only then it gives way to CG materials.
- See-through covers, cross-sections, exploded views, coloured parts, labels, captions, slow motion.
- Follows a hand-held camera. HDR phone video is converted to normal video (SDR).
- Checks length, colours, the length of the sound and the brightness step at both cuts by itself.

It does not generate pictures with AI. It draws exactly the shapes you give it.

## Footage that works well

The more of these are true, the less the cut shows.

- No hand on the machine at the moment of the cut.
- Fixed parts (base, frame) and the table are clearly visible.
- The whole machine is in the picture.
- The 3D model is the same version as the filmed object, with the parts in their assembled position.

Things without a fixed shape (cloth, liquids) and mirror-like surfaces do not work well. Each CG part has one colour; patterns, lettering and transparent
materials are not reproduced.

During the CG part the table and the background are plain. A wall, a cable or things on the table fade away after the change, and come back with the real picture.

## What you need

| | needed | for |
|---|---|---|
| footage of the real thing | yes | the real part of the video; camera, light and movement are worked out from it |
| the 3D model of that thing | yes | the CG draws exactly these shapes: STL, OBJ, 3MF, STEP and others, one file for each part that moves |
| Python 3.8 or newer with numpy, scipy, Pillow | yes | matching, colours, joining |
| ffmpeg | yes | reading and writing video |
| Blender 4.1 or newer | yes | rendering |
| SolidCraft or FreeCAD | only if there are only STEP files, or parts have to be drawn | converting to STL, drawing |

All programs are free. What is already installed is used as it is.

A graphics card (NVIDIA, AMD, Intel, Apple) makes rendering fast: about 16 minutes for 10 seconds of CG at 1920×1080 on an NVIDIA RTX 4070. Without one it
works, too, but takes about ten times as long.

## If the 3D model is missing, or is not what was filmed

Without a 3D model the agent does not start. It asks for the files and says which formats work and how to split them. It does not make up shapes.

If the model differs from the filmed object, it depends on how:

| difference | what happens |
|---|---|
| colours, units, parts not in their place | the agent corrects it and goes on |
| small deviations such as play or shrinkage | tolerated |
| direction of rotation, gear ratio | the value is measured in the footage, the setting is corrected |
| screws or stickers missing in the model | goes on. They vanish when the CG takes over; the agent says so with the preview |
| one part has another shape, or is missing | the agent stops, shows the part in a picture, and asks for the right file, or whether this part may change its shape at the cuts |
| nothing fits | no video; the agent asks for the right model or for other footage |

Parts that are hidden in the footage cannot be checked. If the design changed after filming, say so when you ask for the video.

## Install

**Claude Code**

```
/plugin marketplace add sibucho86/seamless-real-to-cg
/plugin install seamless-real-to-cg@seamless-real-to-cg
```

Or copy the folder `skills/seamless-real-to-cg` of this repository to `~/.claude/skills/`.

**Codex**: copy the folder `skills/seamless-real-to-cg` to `~/.agents/skills/`.

## Use

Say where the video and the 3D model are, and what you want to show:

> Take this video (gearbox.mp4), change to CG at the same angle part-way through, explain how the gears behind the cover slow the motion down, and go back to
> the real video. The STL files are in the folder parts.

The agent starts by looking for missing programs. It shows how to install them and does not install anything by itself. To match the camera, it picks six or
more corners and holes of fixed parts in the picture. Before the long render there is a small preview video to look at.

You can also start without knowing which programs you need:

> I want a video that changes from real footage to CG to explain what happens inside this machine. I only have STEP files. What do I have to install?

**Try it with the practice material.** With the skill installed, just ask:

> Make a video from the practice material of seamless-real-to-cg.

Or with commands, in the folder of this repository:

```bash
python skills/seamless-real-to-cg/scripts/r2c.py doctor
python skills/seamless-real-to-cg/scripts/r2c.py demo -p my-demo
python skills/seamless-real-to-cg/scripts/r2c.py align -p my-demo
python skills/seamless-real-to-cg/scripts/r2c.py preview -p my-demo
python skills/seamless-real-to-cg/scripts/r2c.py build --draft -p my-demo
```

The video is in `my-demo/out/`. For your own videos, see [SKILL.md](skills/seamless-real-to-cg/SKILL.md).

## Tested with

The practice material was run from start to finish with:

| system | Python | Blender | ffmpeg | rendering |
|---|---|---|---|---|
| Windows 11 | 3.8, 3.12, 3.13 | 4.1.1 | 7.1.1 | NVIDIA RTX 4070, and CPU |
| Windows (automatic test) | 3.12 | 5.3.0 | 9.1 | CPU |
| macOS on Apple silicon (automatic test) | 3.13 | 5.3.1 | 9.1 | CPU |
| Ubuntu 24.04 (automatic test) | 3.9 | 4.5.18 LTS | 6.1.1 | CPU |
| Ubuntu 24.04 (automatic test) | 3.13 | 5.3.1 | 6.1.1 | CPU |

The automatic tests run on GitHub after every change to the programs. They make the whole video from the practice material, in a small size.

It was also used on a real HDR phone video, held in the hand (1920×1080, 30 fps), of a 3D printed gear unit with 31 parts, in final quality.

Rendering with a graphics card was only tried with NVIDIA on Windows. Reports about the GPU of a Mac, or about AMD and Intel, are welcome, whether it works or not.

If something does not work, please open an [issue](https://github.com/sibucho86/seamless-real-to-cg/issues) with the output of `doctor` and the error message.
Issues are public: take your name and folder names out of both first.

## Licence

[MIT](LICENSE). The files that run inside Blender (`skills/seamless-real-to-cg/scripts/blender/` and `tools/demo_clip_blender.py`) are
[GPL-3.0-or-later](LICENSES/GPL-3.0-or-later.txt).

Using this tool does not by itself put your video under MIT or GPL. Check the rights to your footage, models, sound and fonts separately.

The practice clip and its shapes were made for this repository.
