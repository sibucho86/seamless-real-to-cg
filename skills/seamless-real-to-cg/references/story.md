# Explaining with CG

The viewer has just seen the real machine. In the CG they can see one thing they could not see before. Decide first what that one thing is, in
one sentence ("the cam pushes the teeth out on two sides, so the ring moves on by two teeth per turn"). Everything in `cg` serves that sentence.

Contents: [a pattern](#a-pattern-that-works) · [which effect](#which-effect-for-what) · [camera](#camera) · [speed](#speed-and-length) ·
[text](#text) · [sound](#sound) · [examples](#examples)

## A pattern that works

For a CG part of about 15 seconds (`fade` 0.5, `settle` 0.8):

| CG seconds | what |
|---|---|
| 0 - 1.3 | the crossing. Nothing else happens: no text, no camera move. This is the moment people talk about |
| 1.3 - 2 | hold. The viewer notices that it is CG now |
| 2 - 4.5 | the cover turns see-through or is cut open, and the camera comes closer |
| 4.5 - 10 | follow the force: the input part coloured and named, then the next one, then the output. 1.5-2 s each, one at a time |
| 8 - 12 | the key number or sentence as a caption; at least 2 s, 3 s if it is long |
| 12 - 13.5 | colours off, cover back, camera back to where the real one is |
| 13.5 - 15 | settle and crossing back |

Do not cut off the calm second at the end. The way back needs it as much as the way in.

## Which effect for what

- **`ghost`** (see-through): for covers and housings in front of the mechanism. `amount` 0.9 leaves a hint of the shape. A disc or an arm that
  moves in front of what matters can be see-through, too; 0.7-0.8 keeps its movement readable. Several ghosts behind each other get muddy;
  hide the ones that are not needed.
- **`cut`**: when the inside is solid, or when it matters how things touch each other. Only closed solids get a filled cut face. Cut the housing
  and leave shafts and gears whole; that is how technical drawings do it, and it reads best.
- **`hide`**: small parts that only disturb (screws, clips).
- **`move`**: pull parts apart along the line they are assembled on. Short distances are enough.
- **`tint`**: one strong colour at a time for "look here". If two things have to be told apart, take orange and blue, not red and green.

Parts have to be whole and in their place again before the photo comes back (`seconds - fade - settle`). `preview` prints a note if not.

## Camera

`orbit` and `lift` are degrees from the real view, so 0 is always what the real camera sees. Positive `orbit` goes round the machine to the right,
positive `lift` goes up. Moves of 20-40° already show depth; with more than 90° the viewer loses the connection to the real picture. `look` at the
part that is being explained, `zoom` 1.3-2. Let a move last 1.5 s or more, and do not move while there is text to read.

A key does not inherit from the key before: what it leaves out is as in the real view. To stay close while you explain, write the same key twice,
with the time of arrival and the time of departure.

To look along a shaft, find the direction first: `parts --view AZ EL` until it looks like the video, then until it looks along the shaft. The
differences are `orbit` and `lift`. `work/preview.png` shows when the camera goes below the table or through a part.

## Speed and length

The CG goes on with the speed of the real crank and must arrive at the real angle again. Usually the tool changes the speed by a few per cent for
that and says so. If a note says that it has to move much faster or slower than planned, take one of the lengths it suggests for `cg.seconds`.
If it says by how much the speeds have to add up (something pushed by hand, a rack, a stop that cannot be one), change the table in `cg.speed`.

Real hands often turn too fast to see what happens. Slow down for the explanation:
`"speed": {"crank": [[0, 400], [3, 120], [11, 120], [14, 400]]}` (CG seconds, degrees per second). The first and the last value should be near the
real speed, which `align` and `preview` print.

The CG in the middle has no motion blur. Parts that turn by more than about half a tooth per frame seem to stand still or to run backwards there;
that is one more reason to slow down.

## Text

- Few words: "12 teeth", "3 turns in, 1 turn out". The viewer should look at the machine.
- Labels point at a part and go along with it. Put them next to the machine, not over it, and check in the preview that no line crosses another label.
- Numbers must be right: count the teeth in the model, take the ratio from `axes`.
- Write in the language of the viewers. If the preview shows boxes instead of letters, set `text.font` to a font that has them.
- Use general names rather than brand names for mechanisms.
- `"no_text_version": true` gives a second file without text, for someone who wants to add their own.

## Sound

By default the two seconds of real sound before the cut go on quietly under the CG, so that the sound has no cut, either. If someone speaks there,
or something clicks, choose two quiet seconds with `"loop": [from, to]` (footage seconds). For music, put a file into `audio.file`; only use music
the user has the rights for. Listen to both cuts: the checks measure the length of the sound, not whether a word is cut in half.

## Examples

Gear box behind a cover: see the project that `r2c.py demo` writes.

Cross-section of a pump, housing cut open, piston and valve coloured:

```json
"cg": {"seconds": 15, "effects": [
  {"do": "cut", "part": ["housing", "lid"], "at": [0, 12, 0], "dir": "-y", "from": 2, "to": 12},
  {"do": "tint", "part": "piston", "color": "#ff8a00", "from": 4, "to": 7},
  {"do": "tint", "part": "valve", "color": "#2f9bff", "from": 7, "to": 10}
]}
```

Exploded view of a hub:

```json
"cg": {"seconds": 14, "effects": [
  {"do": "move", "part": "cap",     "by": [40, 0, 0], "from": 2.0, "to": 11, "ease": 1.2},
  {"do": "move", "part": "bearing", "by": [20, 0, 0], "from": 2.4, "to": 11, "ease": 1.2}
]}
```
