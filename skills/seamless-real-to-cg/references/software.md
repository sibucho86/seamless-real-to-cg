# The programs

Read this when `doctor` reports something missing, when there is no Python to run `doctor` with, when a program is found that should not be used, or
when the computer is slow.

Contents: [what and why](#what-and-why) · [installing](#installing) · [not found, or the wrong one](#a-program-is-not-found-or-the-wrong-one-is-used) ·
[versions](#versions) · [graphics card and time](#graphics-card-and-time) · [disk and privacy](#disk-and-privacy)

## What and why

| program | needed | for | licence |
|---|---|---|---|
| Python 3.8 or newer, with numpy, scipy, Pillow | yes | everything except the final CG pictures | PSF, BSD, MIT-CMU |
| ffmpeg and ffprobe, with libx264 | yes | reading the video, writing the mp4 | LGPL/GPL |
| Blender 4.1 or newer | yes, for `build` (not for `align` and `preview`) | the final CG pictures; reading glTF, FBX, .blend | GPL |
| SolidCraft **or** FreeCAD | only for STEP/IGES files, or to draw parts that do not exist as 3D files | converting, drawing | MIT/Apache-2.0, LGPL |

All of them are free. What is there already is used; nothing has to be installed a second time, and existing versions are left alone. A 3D CAD
program is **not** needed when STL, OBJ or 3MF files exist.

## Installing

`doctor` prints only the lines that are needed on this computer. Installing changes someone's computer, so the owner decides: show the commands and
wait for a yes. If Python itself is missing, install it first with the line below; `doctor` runs without the packages.

**Windows** (winget is part of Windows 10/11; open a new terminal afterwards so that the programs are found)

```powershell
winget install -e --id Python.Python.3.13
winget install -e --id Gyan.FFmpeg
winget install -e --id BlenderFoundation.Blender.LTS.4.5
```

If `python` opens the Microsoft Store, that is only a placeholder of Windows and not Python. Use `py -3` after installing.

**macOS** (with [Homebrew](https://brew.sh))

```bash
brew install python ffmpeg
brew install --cask blender
```

If a Mac prints `RuntimeWarning: divide by zero encountered in matmul`, its numpy is too old for the processor (reported for M4 with numpy before 2.3.4:
[28687](https://github.com/numpy/numpy/issues/28687), [29820](https://github.com/numpy/numpy/issues/29820)). Take Python 3.11 or newer and run `python3 -m pip install -U numpy`.

**Ubuntu, Debian**

```bash
sudo apt install python3 python3-venv ffmpeg
sudo snap install blender --classic --channel=4.5lts/stable
```

If Blender stops with "error while loading shared libraries: libXi.so.6" or the like, this is a Linux without a desktop (a server, a container). It lacks a few
libraries then: `sudo apt install libxi6 libxxf86vm1 libxfixes3 libxrender1 libxkbcommon0 libsm6 libgl1 libegl1`. For labels in Japanese, Chinese or Korean it also
needs a font with these letters: `sudo apt install fonts-noto-cjk`.

**Fedora**: the `ffmpeg-free` of the distribution has no H.264 encoder (libx264). Take ffmpeg from [RPM Fusion](https://rpmfusion.org/).

Without a package manager: [python.org](https://www.python.org/downloads/), [ffmpeg.org](https://www.ffmpeg.org/download.html),
[blender.org](https://www.blender.org/download/).

**Python packages**, on every system:

```bash
python -m pip install "numpy>=1.21" "scipy>=1.7" "Pillow>=9.0"
```

Use the Python that runs `r2c.py` (`py -3.13 -m pip …`, `python3 -m pip …`); `doctor` prints the right line. If pip answers "externally-managed-environment" (new Linux, Homebrew), make a separate environment
and use its Python for every command:

```bash
python3 -m venv ~/.venvs/r2c
~/.venvs/r2c/bin/python -m pip install "numpy>=1.21" "scipy>=1.7" "Pillow>=9.0"
~/.venvs/r2c/bin/python scripts/r2c.py doctor
```

**CAD, only if needed.** `doctor` says "ready" without one, because only STEP and IGES files need it.

```powershell
winget install -e --id bherbruck.SolidCraft
```

```bash
brew install --cask tangency-labs/tap/solidcraft
```

Other systems, and FreeCAD: [solidcraft.io/download](https://solidcraft.io/download), [freecad.org](https://www.freecad.org/downloads.php).

## A program is not found, or the wrong one is used

The usual places are searched. For anything else, set a variable to the program (or, for ffmpeg, to its folder):

| variable | example |
|---|---|
| `R2C_BLENDER` | `D:\tools\blender-4.5\blender.exe`, `/opt/blender/blender` |
| `R2C_FFMPEG` | `D:\tools\ffmpeg\bin` |
| `R2C_SOLIDCRAFT` | `…/solidcraft-cli` |
| `R2C_FREECAD` | `…/freecadcmd` |
| `R2C_WORKERS` | number of processes that put the pictures together. Without it, processor and memory decide. `1` if the computer runs out of memory |
| `R2C_LANG` | `en` or `ja` for the text of `doctor` |

With several Blender versions, the one in `R2C_BLENDER` is used, or else the first one found that is new enough. `doctor` prints which one, and lists the
others.

## Versions

The Blender part keeps to what the Python interface of Blender has from 4.1 on, and avoids what was removed in 5.0 (key frames through `Action.fcurves`,
the compositor). The README names the versions it was really run with. If a new version breaks something, install the 4.5 LTS next to it and point
`R2C_BLENDER` there.

Blender, ffmpeg and the CAD programs are started as separate programs. The tool needs no internet connection, no account and no add-ons.

## Graphics card and time

Cycles uses the graphics card by itself: NVIDIA (OptiX, CUDA), AMD (HIP), Intel (oneAPI), Apple (Metal). `--device cpu` forces the processor. That
works everywhere, but takes about ten times longer. `doctor` draws a test picture and estimates the time from it.

For comparison, on an NVIDIA RTX 4070: 1920×1080 with 128 samples and 31 parts, about 3 seconds per picture, so about 16 minutes for 10 seconds of CG at 30 fps.

What saves time, in this order:

1. Decide everything in `preview`. It needs no Blender.
2. `build --draft` before the real thing.
3. `"look": {"size": 0.5}`: about a quarter of the time. The CG gets a little softer than the real video.
4. `"look": {"samples": 64}`: up to half the time.
5. Fewer seconds of CG.

`build --minutes 9` stops drawing in time, and the same command goes on later. Pictures that are finished are kept. The minutes count for the drawing;
fitting the light before it and putting the video together after it take a few minutes more.

## Disk and privacy

The video is unpacked without loss to `work/` (roughly 30-60 MB per second at 1080p), and a CG picture takes about 4 MB. 10 GB free is comfortable. When
everything is done, `work/` can be deleted; project.json and the original files are enough to make it again.

Nothing is uploaded. Position, device and date in the original video are not copied into the result.

The files in `work/` and the output of the commands can contain folder names, and so the name of the user. `doctor` writes `~` instead of the home folder, but
programs in other places are shown as they are. Read through everything before it goes into a public bug report.
