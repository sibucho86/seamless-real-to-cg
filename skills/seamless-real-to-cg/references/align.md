# Matching the camera and the joints

Read this when `align` warns or fails, or when an outline in `work/align_in.png` or `work/align_out.png` does not sit on its real edge.

Contents: [what happens](#what-happens) · [good points](#good-points) · [reading the picture](#reading-the-picture) ·
[the crank angle](#the-crank-angle-is-wrong) · [parts with play](#parts-with-play) ·
[hands and cables](#hands-cables-and-things-that-are-not-in-the-model) · [the lens](#the-lens-cannot-be-told) ·
[the second cut](#the-second-cut) · [following fails](#following-the-camera-fails) · [a part does not match](#a-part-does-not-match)

## What happens

1. Your points give a first camera.
2. The outlines of the fixed parts are drawn and pulled onto the edges in the picture. The camera gets exact. An outline can also catch on a
   wrong edge that runs beside the right one. So the tool starts from several cameras that fit your points, and keeps the one whose outline
   agrees best with the picture.
3. Every free axis is tried all the way round, and the angle with the best outline wins.
4. Everything is fitted together once more, including loose parts.
5. The camera is followed to the second cut, where the same is done.
6. Around both cuts every single frame is followed, because hands shake and the machine turns. At the end both cuts together decide in
   which turn a fast shaft is.
7. Every part is looked at by itself: does it lie on the picture, and do driven parts move as their joints say?

So the points only have to be good enough for a start: off by 5 pixels is fine, by 20 it gets uncertain. If the result is wrong, the cause is
nearly always one of these: a swapped or misplaced point, a wrong joint, or a model that is not what was filmed (another version of a part, a
part that is missing).

`align in` does only the first cut, which is quicker while you are still looking for good points. Run `align` without a word at the end:
`preview` and `build` need both cuts and the tracks.

## Good points

- **Fixed parts only.** Anything on an axis moves between the model and the picture.
- **Six to ten, far apart**: at the near and the far end of the machine, high and low. Points that all lie on one flat face (the base plate)
  leave the tilt uncertain.
- **Corners and hole centres.** `parts --view AZ EL --only base frame` numbers them: a cross for a corner (also the middle of a rounded one), a
  ring for the centre of a circle. The name in the colour of the number is at the top left of the picture; every part starts at 0. A
  hole centre can be found well by eye, even when its edge is blurred.
- **Round and free shapes without corners** (a bottle, a figure, a scan): `parts --view AZ EL --pick` draws rulers on the picture of the model.
  Look for places that you can also find in the real frame, such as the tip of a nose, the end of a seam, or the point where two parts meet, and
  read off their pixels. `--pick X Y X Y …` then prints the `[x, y, z]` of each of them for `in.points`.
- **Name the same spot.** The usual mistake is the corner on the other side of a symmetrical part. Turn the model with `--view` until it looks
  like the real frame, then start from something that is not symmetrical: a hinge, a lettering, the side of the crank.
- **Read positions in a magnified piece**: `frames --at in --box X Y W H` has rulers with the same pixel numbers as the whole picture. Use
  `--at in` and `--at out` rather than a time: these are exactly the frames that are matched (the middle of each crossing).

The line `points: 0:3px  1:41px …` shows how far off each point is, counted from 0 in the order of your list. One large value is a wrong
point. Large values everywhere mean that several are swapped, or that the parts are not in their assembled position.

## Reading the picture

Every dot is a place on the computed outline. Green: a real edge is right there. Yellow: about 2 pixels away. Red: further. Grey: not used,
because there is no contrast, or something is in front.

| what you see | what it means |
|---|---|
| mostly green, red specks in dark areas | good |
| all dots shifted the same way, or the whole outline a little too big | the camera got stuck: better points, above all far apart |
| fixed parts green, moving parts red | the crank angle, or a joint (`ratio`, its sign, `at`) |
| one part red along its whole outline | the part has play (`loose`), or the model differs from the real part |
| red only where a hand or its shadow is | `exclude` |
| dots where the real machine has nothing | the real machine lacks this part: remove it from `parts` if it is small or was taken off for filming, otherwise ask the user |

| the tool says | what it found | what you do |
|---|---|---|
| `[pass]` | at least 65 % of the outline lies on a real edge, and the middle error is at most 2 pixels at 1920 wide (1 pixel at 960 and below) | look at both pictures all the same |
| `[warn]` | less than that, or less than half of the outline of one part, or the camera ended up far from your points, or with an unusual lens | look closely: this can be right (dark parts on a dark table), or caught on wrong edges |
| `[fail]` | the outline does not fit | the note below the line says what to look at first |
| `part by part: cover 24 %, …` | the same share for each part, the worst first. 60 % and more is normal in real footage | below 50 %: [a part does not match](#a-part-does-not-match) |

The share of the outline on real edges tells more than the error in pixels. A right camera gives 65 to 85 %. A wrong one, which has caught on
neighbouring edges, often has a small error too, but seldom more than 60 %.

Look at both pictures in full size, at the four corners of the base, the rim of the cover, the hubs and the tip of the crank. An outline that
runs beside its edge on one side all along is what the viewer sees as a double edge.

"the outline ended up N px away from your points" means that the points and the picture contradict each other. Either the points sit on
another corner than you wrote down, or the outline has caught on wrong edges. Open the picture and see which of the two it is.

## The crank angle is wrong

The tool prints the best angle, its score and the next best. Scores close together mean that the picture looks nearly the same at both.

- A crank seen from the side looks alike at +x and -x. Look at the picture: is the handle on the near or on the far side? Write
  `"in": {"angles": {"crank": 210}}`; the search then stays within 25° of that.
- **Which turn?** When an output turns slowly (1/8, say), the crank angle alone does not fix the machine: at 30° and at 390° the output stands
  differently. Both cuts together usually decide it. If not, the tool says so and writes `work/align_in_turns.png` and
  `work/align_out_turns.png` with one tile per turn (up to 12). Compare the slow part with the real picture: a mark, a spoke, a claw. Write
  the angle from the tile that fits into `align.in.angles` and `align.out.angles`, and run `align` again.
- Never right, at any angle? Then the joint is wrong. Draw the model with `parts --view AZ EL --angle crank=0,90,180` and compare it with real frames.

## Parts with play

Real parts are not where the drawing says: a bearing cap is tilted by a degree, a stand sits half a millimetre to the side. In the picture
that is easily 5 to 10 pixels. Give those parts `"loose": true`. The tool then finds a small turn and shift for each of them, uses it at the
cuts, and lets the part slide into its ideal position while the CG explains.

- Parts that shift as one body get the same name: `"loose": "stand"` for the stand, its screws and its cap.
- Leave the largest fixed part without `loose`. It is the reference for the camera.
- Results of about 1-3° or 1 % of the size are normal play. Much more means that something else is wrong, and the part was bent to fit.
- If a part is still off although it is loose, compare its shape with the real one.

## Hands, cables and things that are not in the model

Write a polygon around it into `align.exclude`, with `from` and `to` if it is only there for a moment. Be generous and include the shadow.
Everything inside is ignored when matching, when following, and when the picture is laid on the CG. Better still, cut where the hand is not in
the picture: a hand that is there at the cut fades away in the crossing, and that looks odd.

## The lens cannot be told

"this view cannot tell the focal length well": from far away or straight from the front, a longer lens from farther off gives the same
picture. The cut still works, because it is the same picture. But when the CG camera moves, the perspective is a little wrong. If you know the
phone or the camera, write the value into `align.focal_35mm` (in video mode, stabilisation crops the picture, so it is 10-20 % above the value
for photos). If you do not know it, leave it and keep `orbit` below about 30°.

## The second cut

It normally needs no points. If the camera was put down or moved far between the cuts, `align` says that it could not be followed. Then give
`align.out.points` six pairs as well (`frames --at out`). Keeping `cut.in` and `cut.out` close together avoids this.

## Following the camera fails

"There is too little to hold on to": the fixed parts and the table have too little texture, or most of it is excluded. Choose a moment with more
of the base and the table in the picture, or make the excluded area smaller.

"camera: lowest agreement" is normally 85-100 %. Below about 60 % something else moves through the picture, a shadow passes, or the focus is
hunting. Move the cut by half a second.

"crank is not sure in … frames": a hand in front of it, or strong blur. The same cure.

## A part does not match

Open `work/align_parts.png`. It shows the part in the real picture, its outline from the model on top, and the model from the same side.

| the tool says | what you do |
|---|---|
| "… does not match the picture …; it would be 82 % with a turn of 2.9 deg …" | it sits a little beside its place: `"loose": true`, and `align` again |
| "… and a little play does not explain it" | its place, its joint, or its shape is not the real one: [models.md](models.md#the-model-is-not-what-was-filmed) |
| "… had to be turned by … That is more than play" | the part was bent to fit. Its place or its joint is wrong, or it is another version |
| "… moves differently than in the footage …: a `ratio` of about -0.33 would fit" | count the teeth again, and check the sign. Take the exact fraction (`"-12/36"`), not the measured number |
| "… stands elsewhere than its joint says: 20.0 deg further …" | `offset`, or the `place` of the part |

If a part is off at only one of the two cuts, `align` goes on: blur, a shadow or a hand can be the reason. Look at it all the same. Only for a wrong movement one cut
is enough to stop, because that is measured over many pictures.

If you have to ask the user, say what is different and by how much. The size of the part in the model is known, so its length in `work/align_parts.png` gives the
scale for the real one next to it.
