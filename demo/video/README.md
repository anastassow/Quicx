# Quicx in the field: the videos

Made with [Remotion](https://www.remotion.dev) from the demos' own runs in `../mujoco`:

| composition | | |
|---|---|---|
| `QuicxInTheField` | 1:44 | the three machines and the memory test in plain words, live counters, the result in short |
| `QuicxIn30Seconds` | 0:30 | the teaser: the problem, the rule, three results, the logo |
| `InsideMuJoCo` | 1:12 | what MuJoCo computes: the robots, contacts, rotor thrust, the thermal pipeline, replay |
| `FullRover`, `FullLine`, `FullDrone`, `FullBurst` | 2:00 each | one machine's whole run: the film, the dashboard of the same seconds, live counters |

How they are made:

- **footage**: each act's dashboard, screen-recorded during its run, and a film pass of the same run (`film.py` replays the run's MuJoCo state through cinematic cameras);
- **numbers**: every number on screen is read from the runs' `summary.json` files by `prepare.py` into `src/data/runs.json`. None is typed by hand;
- **reactive**: counters on the footage tick on the frame their event happened in the run; result digits roll to their measured value; a wave of queue cells covers each scene change;
- **music**: `music.py` synthesises it with numpy (kick, claps, hats, bass, electric piano, plucked arpeggio, sidechain ducking), 120 BPM, so every cut lands on a beat; it steps back under every event sound;
- **sound**: `score.py` synthesises every sound (no samples, no licences) and puts it on an event: a chime when Quicx's model finds something or its arm rejects a part, a thud when RabbitMQ's line ships a corroded part, a swell when the drone's radio drops, ticks as frames arrive and are thrown away (Quicx on the left, RabbitMQ on the right), a quiet chord underneath;
- **design**: the Quicx brand (quicx.dev's colours and Archivo / JetBrains Mono, from `../mujoco/fonts`), one easing (exponential ease-out), no voice, no generated imagery.

## Make it

```sh
cd demo/mujoco
python3 run_all.py --quicx ../../quicxd --record runs --compare   # about 35 minutes: records and films every act
cd ../video
npm install
python3 ../mujoco/xray.py ../mujoco/runs/mujoco   # MuJoCo's own views
../../.venv/bin/python prepare.py      # numbers, clips and event timelines from ../mujoco/runs
../../.venv/bin/python score.py        # the sound, from the same events
npx remotion studio                    # preview
npx remotion render QuicxInTheField out/quicx-in-the-field-v2.mp4
npx remotion render InsideMuJoCo out/inside-mujoco.mp4
npx remotion render FullLine out/full-line.mp4 --public-dir=public-full/line    # each full run has its own media folder
```

## What is where

| | |
|---|---|
| `src/Video.tsx` | the cut: scenes and their lengths |
| `src/scenes/Rules.tsx` | the two admission rules on the same arrivals (the mechanism, no measured numbers) |
| `src/scenes/Machines.tsx` | rover, inspection line, solar farm: film, dashboard, result |
| `src/scenes/Outro.tsx` | memory under a burst (drawn from the burst run's samples), the close |
| `src/parts/` | type voices, motion, the result bars, the rules' logic |
| `prepare.py` | reads `../mujoco/runs`, writes `src/data/runs.json`, `public/clips/`, links `public/mujoco/` and `public-full/<act>/` |
| `score.py` | the sound, from the same events and `src/data/timeline.json` (`--full`, `--mujoco`: only those) |
| `music.py` | the music: instruments, arrangement, sidechain |
| `src/parts/finish.tsx` | grain, vignette and a slow ambient light on every frame |
| `src/scenes/Summary.tsx`, `src/scenes/Teaser.tsx` | the result in short; the 30-second teaser |
| `src/data/timeline.json` | every scene's length, shared by the video and `score.py` |
| `src/parts/reactive.tsx` | live counters, rolling digits, the queue-cell wipe, the push-in |
| `src/scenes/Inside.tsx`, `src/scenes/FullRun.tsx` | MuJoCo's views; a whole run |

The scene `Rules` plays out `admission = value` (quicx `src/core/admission.c`) and RabbitMQ's `drop-head` on a priority queue on one fixed list of arrivals. It explains the rule; the measured results follow in the machine scenes.

Remotion is free for individuals and companies of up to three people; see its [license](https://www.remotion.dev/docs/license).
