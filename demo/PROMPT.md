# Brief: Quicx in the field, three real machines and one video

This is the prompt the demo and the video are built from. It is written to be
executed as is, by a person or an agent, and to be checked against afterwards.

## The point, in one sentence

When a machine produces work faster than it can process it, something has to be
thrown away. Quicx throws away the least valuable work in about 1 MB of memory.
A general broker throws away whatever its rule says, often the most valuable.
Show that on real machines and measure it.

## What "real" means here (non-negotiable)

- **Real software.** The real `quicxd` daemon and a real RabbitMQ broker. Every
  task goes over TCP. Counters come from `quicx status` and the broker.
- **Real machines.** Robot models from MuJoCo Menagerie, with their own licences
  kept: the Franka Emika Panda arm and the Skydio X2 drone. No home-made stand-ins
  where a manufacturer model exists.
- **Real physics.** MuJoCo steps the arm and the drone. The arm moves through
  joint position servos driven by inverse kinematics. The drone flies on its four
  rotor thrusts under a flight controller. Contacts are real: a rejected part
  leaves the belt because the arm hit it.
- **Real perception.** Every camera frame is rendered and every detector runs on
  pixels. No result is decided from ground truth. Ground truth is only used to
  score the outcome.
- **Modelled, and said so:** the model's run time (padded to a fixed time, like
  a CNN on an edge device), the radio link's range, the belt drive. Nothing else.
- **Every number on screen and in the video comes from a run.** Each run writes
  its numbers to JSON. The video reads that JSON and types no number by hand.

## The machines (one aspect of Quicx each)

1. **Field rover** (exists). Two cameras at 30 frames/s, a crop model at 8/s.
   *Aspect: learned value.* No one labels frames. The producer learns which
   camera is seeing disease, and Quicx keeps those frames. A STOP at level 15
   goes through a full queue.
2. **Inspection line, Franka Emika Panda.** Two identical conveyor lines with
   the same parts, one per queue. A camera over each line makes 30 frames/s. A
   cheap check at the camera scores each frame (dark marks: rust, but also
   harmless brown labels). That score is the frame's level. The model (8/s)
   tells rust from labels. Each line's Panda pushes the defective parts its
   queue's model found into a reject bin, and everything else is shipped.
   *Aspect: consequence and deadline.* A verdict that arrives after the part
   has passed the arm is worthless. The score is defective parts shipped.
3. **Solar farm survey, Skydio X2.** The drone flies a survey pattern over
   panel rows with a downward thermal camera at 30 frames/s. Value is the
   frame's hottest reading. The model runs on the ground station. Past the
   radio's range the link is down: nothing is taken and the onboard queue has
   to hold what matters. *Aspect: a consumer that comes and goes, inside a
   fixed onboard memory.* The score is hotspots found, and how long after the
   link came back.
4. **Burst** (exists). 200,000 tasks at once into a 64 MB budget. *Aspect:
   memory given back.* The score is MB idle, at the peak, and 5 s after.

Every machine compares the same two queues with the same frames, levels and
limit. Only the queue differs: Quicx `admission = value` against RabbitMQ's
default `drop-head`. `reject-publish` and Quicx `refuse` are run too and
reported, including where they do better.

## The dashboards

All acts share one system: `theme.py` (quicx.dev tokens and type voices) and a
shared stage module (cards, the queue grid, the frame-fate rows, live counters,
the log, charts). Layout: the 3D view and charts on the left, one card per queue
on the right, 1920 x 1080, at 30+ fps on an M4 Pro.

The signature visual is **the queue grid**: one square per waiting task,
coloured by its value level, with a row of what was last thrown away. It must
be readable from across a room: Quicx's grid is bright and its losses are dark.
The other queue's grid is the opposite.

## The video

- **Tool:** Remotion (the official skill, installed). It is code-driven: real
  footage, real data, deterministic frames. No generated imagery, no AI voice,
  no stock footage, no music bed.
- **Footage:** (a) each act's dashboard, screen-recorded in real time during
  its run; (b) a film pass of the same run. Each act logs its MuJoCo state at
  30 Hz, and `film.py` replays it through cinematic cameras at 1920 x 1080 with
  shadows. The film is the run, not a re-enactment.
- **Length:** about 2.5 minutes, 1920 x 1080, 30 fps, H.264.
- **Structure:**
  1. Open on the field, then the logo and the claim in the site's own words.
  2. The problem as one diagram: 30 frames/s in, 8/s out, a queue that fills.
  3. The two rules on the queue grid. One frame arrives: Quicx evicts the
     darkest cell, drop-head drops the brightest. This is the one authored
     moment of the video, and every later scene points back to it.
  4. Rover, line and drone: each is film, then dashboard, then its result.
     Numbers count up from the JSON.
  5. Memory: the burst chart, drawn from the burst run's samples.
  6. Close: what it is, where to get it.

## Design rules (no AI slop)

Follow the Quicx brand exactly: ground `#0a171d`, Quicx orange `#ff5700` as the
only accent, `#f26b5b` only for loss, 4 px radius, Archivo (condensed display,
semi-condensed caps label, reading text) and JetBrains Mono for data only.

Refuse these:
- gradient text, glows, neon, glass blur used as decoration, purple
- a kicker or eyebrow label above a heading
- 01 / 02 / 03 section numbers
- grids of same-size cards with an icon, a heading and a line of text
- the hero metric template (big number, small label, three supporting stats)
- emoji or unicode symbols used as icons
- fade-up-from-below on every element, staggered entrances by habit, bounce or
  elastic easing
- copy that sells: "revolutionary", "seamless", "unleash", "blazing", "next-gen"
- any number not read from a run, and any claim stronger than the data

Do these instead:
- one focal thing per frame, decided before it is drawn
- motion that explains state: a cell leaving the grid, a line being drawn, a
  counter reaching its measured value. Exponential ease-out from a visible
  start, 300–800 ms.
- plain sentences in the product's own words. Units on every number. Caveats
  where they belong ("one run each", "on an M4 Pro").
- hard cuts between footage, no wipes or zooms for their own sake
- text sized for video: headlines at least 84 px, supporting text at least 44
  px, 80 px side margins

## Done means

- every act runs from one command, and `run_all.py --record` records all of
  them into `runs/` (dashboard video, state log, summary JSON)
- the README has each act's results table, from those runs
- `video/` renders `out/quicx-in-the-field.mp4` with no error; every number in
  it matches the JSON
- no daemon, broker queue or temporary folder is left behind after a run
- one bounded review pass over stills of every scene, its fixes made, then stop
