# Quicx live demo: three machines in MuJoCo, Quicx against RabbitMQ

Each machine makes frames faster than its model can analyse them, so its queue fills and something has to be thrown away. Every frame goes to **Quicx** and to **RabbitMQ** at the same time, with the same value level and the same 146-frame limit. One worker per queue runs the same detector on the rendered pixels. Only the queue differs:

| | setting | when the limit is reached |
|---|---|---|
| **Quicx** | `admission = value`, 80 KB | evicts the least valuable waiting frame, only when the allocator proves the freed block holds the new one |
| **RabbitMQ** | classic queue, `x-max-priority 15`, `x-max-length 146`, `x-overflow drop-head` (its default) | drops the message at the head. In a priority queue that is the *highest*-priority message waiting ([RabbitMQ docs](https://www.rabbitmq.com/docs/priority)) |

Dropped messages are dead-lettered to a second queue, so the demo counts exactly what each queue lost. Each act also runs against RabbitMQ's `reject-publish` and against Quicx itself with `admission = refuse`.

| act | machine | what it shows |
|---|---|---|
| 1 `run_demo.py` | a field rover | **learned value**: no one labels a frame; the producer learns which camera sees disease. A STOP at level 15 goes through a full queue. |
| 2 `line.py` | an inspection line with two Franka Emika Panda arms | **consequences**: a cheap check ranks frames; the model must decide before the part reaches the arm. Counted in corroded parts shipped. |
| 3 `drone.py` | a Skydio X2 surveying a solar farm | **a consumer that comes and goes**: past the radio's range nothing is analysed, and the queue on the drone must hold what matters. |
| 4 `burst_demo.py` | 200,000 tasks at once | **memory**: taken for a burst inside a budget, and given back. |

The robots are MuJoCo Menagerie's models (in `menagerie/`, Apache-2.0, unchanged). Every act is drawn in the Quicx brand (quicx.dev's colours and type) at 1920 x 1080 and scaled to any screen. All results below are single 120 s runs on an Apple M4 Pro (macOS 26.5, RabbitMQ 4.4.1), recorded with `run_all.py`; expect a few points of spread between runs.

## Act 1: field rover

![Act 1 after two minutes](screenshots/act1-rover.jpg)

A rover drives a field. Its two side cameras take 30 frames a second; the plant model gets through 8. **The 3D view** shows each camera's footprint, coloured by the level the learner gives its frames right now, and a pin over every sick plant: orange when Quicx found it, red when the rover passed it and Quicx never did. Over it: the camera feeds with the detector's pixels marked, and a log of what is happening in plain words.

**One card per queue**: the field from above with what this queue's worker found; **what the queue holds right now**, one square per waiting frame coloured by its level, and below it the last frames it lost (Quicx loses dark frames, drop-head bright ones); four numbers; where every frame went; live counters (Quicx's come from its CLI socket, exactly what `quicx status` prints). **Four charts**: memory, sick frames analysed, the learned value against the truth, time to find each patch.

**Learned value.** The producer learns from the scores the worker returns: the share of sick frames per camera lately, plus one probe frame per camera every 0.5 s. **L** turns it off (every frame level 8). **S** sends a level-15 STOP to both queues; **S** again sends GO.

<!-- results:rover -->
| | sick frames analysed | sick, within 1 s | patches found | median time to find | memory |
|---|---|---|---|---|---|
| Quicx, `admission = value` | 56.8% | 17.4% | 13/13 | 0.70 s | 1.0 MB |
| RabbitMQ, drop-head | 15.9% | 6.1% | 9/13 | 4.38 s | 121 MB |
| Quicx, `admission = value` | 56.2% | 18.3% | 13/13 | 0.68 s | 1.0 MB |
| RabbitMQ, reject-publish | 36.9% | 22.3% | 12/13 | 0.92 s | 119 MB |
| Quicx, `admission = value` | 57.4% | 17.6% | 13/13 | 0.65 s | 1.0 MB |
| Quicx, `admission = refuse` | 39.5% | 25.9% | 13/13 | 0.97 s | 1.0 MB |

STOP and GO in the recorded run: STOP sent; Quicx STOP delivered 29 ms; GO sent; Quicx GO delivered 109 ms; RabbitMQ GO delivered 111 ms
<!-- /results -->

Against the queues that refuse when full, Quicx analyses about 1.5 times as many sick frames, but they see more sick frames within 1 s of the camera: a queue that keeps the valuable frames also keeps them waiting longer.

## Act 2: inspection line

![Act 2 after two minutes](screenshots/act2-line.jpg)

Two identical conveyor lines carry the same parts. Some parts are corroded (on the top or on one side); some carry a harmless brown label. At the inspection station three cameras (top, near side, far side) take 30 frames a second each: 90 frames a second into a model that analyses 8. A **cheap check** at the cameras scores each frame by its warm marks, corrosion and labels alike, and that score is the frame's level. The **model** behind each queue tells corrosion from a label. Each line's Panda pushes into the reject bin the parts its own queue's model found corroded, if the verdict came in before the part reached it; everything else goes into the shipping crate.

The card's line widget shows every part between the camera and the crate; the charts show corroded parts shipped over time and the time from the camera to each verdict, against the time a part takes to reach the arm.

<!-- results:line -->
| | corroded parts shipped | rejected | frames showing corrosion analysed | camera to verdict, median | memory |
|---|---|---|---|---|---|
| Quicx, `admission = value` | 0 of 15 | 15 | 100.0% | 0.22 s | 1.0 MB |
| RabbitMQ, drop-head | 14 of 15 | 0 | 0.0% | – | 120 MB |
| Quicx, `admission = value` | 0 of 15 | 15 | 100.0% | 0.19 s | 1.0 MB |
| RabbitMQ, reject-publish | 6 of 15 | 9 | 18.6% | 0.30 s | 121 MB |
| Quicx, `admission = value` | 0 of 15 | 15 | 100.0% | 0.24 s | 1.0 MB |
| Quicx, `admission = refuse` | 7 of 15 | 8 | 18.6% | 0.28 s | 1.0 MB |
<!-- /results -->

Drop-head throws away the frames the cheap check ranked high the moment they arrive: under 90 frames a second the queue is always full, and the newest high-level frame is always the head. `reject-publish` and `refuse` keep what arrives while there is room, whatever its level, so they find some corroded parts; Quicx found them all in every run.

## Act 3: solar farm survey

![Act 3 after two minutes](screenshots/act3-drone.jpg)

A Skydio X2 flies a survey over six panel rows. Its thermal camera points straight down (a gimbal) at 30 frames a second. Both queues are on the drone; the model runs on the ground station and takes work over the radio, 8 frames a second. A cheap check on the drone scores each frame by its hottest reading. Over the far rows the drone is out of the radio's range (the ring on the ground): the ground station can take nothing, and each queue holds what it holds until the link is back.

The thermal frame is made from MuJoCo's segmentation render: every pixel knows which geom it shows, every geom has a temperature (panels warm, a few cells hot, inverters warm but not defects), plus sensor noise. The chart *hot frames held on the drone* shows the point of the act: during each outage Quicx's queue fills with hot frames; drop-head's holds almost none.

<!-- results:drone -->
| | hotspots found | seen beyond radio range, found | frames with a hotspot analysed | median time to find | memory |
|---|---|---|---|---|---|
| Quicx, `admission = value` | 11/11 | 3/3 | 99.7% | 1.92 s | 1.0 MB |
| RabbitMQ, drop-head | 7/11 | 0/3 | 17.9% | 0.26 s | 120 MB |
| Quicx, `admission = value` | 11/11 | 3/3 | 93.9% | 1.88 s | 1.0 MB |
| RabbitMQ, reject-publish | 7/11 | 0/3 | 24.9% | 0.33 s | 121 MB |
| Quicx, `admission = value` | 11/11 | 3/3 | 88.2% | 1.82 s | 1.0 MB |
| Quicx, `admission = refuse` | 7/11 | 0/3 | 22.9% | 0.27 s | 1.0 MB |
<!-- /results -->

## Act 4: memory under a burst

![Act 4 in the middle of a burst](screenshots/act4-burst.jpg)

Quicx gets a generous budget (64 MB, `warm_pages = 64`), and RabbitMQ a plain queue with no limit. Press **B**: both get the same burst of tasks; once both bursts are in, the same number of workers drains each queue. The chart shows each whole process's memory, plus a dashed line for the memory Quicx's tasks hold (from `quicx status`) and the 64 MB budget. The Quicx card shows the budget page by page: every 16 KiB page that holds tasks is orange, and goes dark when it empties and is given back.

<!-- results:burst -->
200,000 tasks, 4 workers each, physical footprint:

| | idle | peak | 5 s after the queue is empty |
|---|---|---|---|
| Quicx | 1.1 MB | 22.6 MB | 2.2 MB |
| RabbitMQ 4.4.1 | 120 MB | 268 MB | 222 MB |
<!-- /results -->

Quicx gives its empty pages back as soon as they empty (`madvise`). With the default `warm_pages` (1/8 of the budget) it keeps 8 MB of a 64 MB budget backed for the next burst; the demo sets 64 pages (1 MB) to show the return clearly. The send rates on screen are through Python clients (pika is slow), so they are not a broker benchmark.

## Run

Needs quicx 2.1.0 or later (for `admission`), Python 3.10+ and a local RabbitMQ.

```sh
brew install rabbitmq && brew services start rabbitmq   # or: docker run -d -p 5672:5672 rabbitmq:4
make                                                    # in the repository root: builds ./quicxd
python3 -m venv .venv && source .venv/bin/activate
pip install -r demo/mujoco/requirements.txt
python3 demo/mujoco/run_demo.py --quicx ./quicxd        # act 1
python3 demo/mujoco/line.py --quicx ./quicxd            # act 2
python3 demo/mujoco/drone.py --quicx ./quicxd           # act 3
python3 demo/mujoco/burst_demo.py --quicx ./quicxd      # act 4, press B
python3 demo/mujoco/run_all.py --quicx ./quicxd         # all four, one after another
```

Every act takes `--overflow reject-publish`, `--against refuse` (Quicx with `admission = refuse`; needs no RabbitMQ), `--fullscreen`, `--seconds N`, `--script "47:s,54:s"` (timed key presses) and `--screenshot end.png`. Keys: **space** pause, **F** full screen, **Q** quit (and **S**, **L**, **R** in act 1). Each act uses port 16481 (16482 with `--against refuse`), the RabbitMQ queues `quicx-demo` and `quicx-demo-dropped`, and a temporary folder for the frames, and removes all of them on exit.

Memory is each whole process, as the OS reports it: the physical footprint on macOS (what Activity Monitor shows), RSS on Linux. On macOS RSS keeps counting pages a process has already handed back with `MADV_FREE_REUSABLE`, so it would hide Quicx giving memory back.

### Recording and the video

```sh
python3 demo/mujoco/run_all.py --quicx ./quicxd --record demo/mujoco/runs --compare
python3 demo/mujoco/results.py demo/mujoco/runs --readme    # the tables above, from those runs
```

`--record DIR` (on any act) writes `dashboard.mp4` (the window, in real time), `states.npz` (the MuJoCo state 30 times a second) and `summary.json` (every number on the screen). `film.py DIR --shot close|wide` replays a run's state through cinematic cameras at 1920 x 1080 with shadows: the film is the run, not a re-enactment. Recording keeps the Mac awake (`caffeinate`) while it runs. The video in `../video` is cut from these files; see its README.

## What is real and what is modelled

**Real:** the quicx daemon and RabbitMQ, every SUBMIT and publish, OK, ERROR, TASK, DONE and FAILED over TCP, eviction, the memory budget, the counters read over the CLI socket; the robot models (Menagerie's Panda and X2), MuJoCo's physics (the arms' joints and servos, the pushes and falls, the drone's four rotor thrusts); the rendered frames and the detectors, which threshold their pixels.

**Modelled:** the model's run time (each analysis padded to 125 ms, like a small CNN on an edge device); the rover's motion (it follows its path kinematically); the belt drive (a part on a belt is carried at belt speed); the thermal camera (temperatures per geom from the segmentation render, plus noise); the radio (in range of the mast or not); and DONE carrying no score, so the worker hands its score back to the producer through a local queue. Each task carries a fixed 48-byte record (frame id, camera, kind, submit time); the frame itself is a file the worker reads, written whole before it is submitted and deleted once neither queue can hand it out.

The arm pushes with its closed gripper; its joint targets come from damped least-squares inverse kinematics on a site between the fingertips. The X2's controller turns the path into a thrust and an attitude, and the attitude into four motor thrusts through the X2's own rotor positions and yaw coefficients.

## Files

- `run_demo.py`, `scene.py`: act 1, the rover and its field
- `line.py`, `line_scene.py`: act 2, the lines, parts, cameras, the Panda's inverse kinematics and push
- `drone.py`, `drone_scene.py`: act 3, the farm, the X2's flight controller, the thermal camera, the radio
- `burst_demo.py`: act 4
- `stage.py`: what the acts share: both queues and their workers, every frame's fate, the cards, the queue grid, the log, the memory chart, the main loop and recording
- `theme.py`: the Quicx brand (quicx.dev's colours, type voices and drawing helpers)
- `worker.py`: one worker for either queue, with the three detectors
- `brokers.py`, `qxp.py`: Quicx and RabbitMQ behind one interface; the QXP client, `quicx status`, process memory
- `run_all.py`, `film.py`, `results.py`: record every act, film a run, print the tables
- `xray.py`: MuJoCo's own views of the machines (contact forces, rotor thrust, the thermal pipeline, joints); `MUJOCO.md` explains how each simulation is built
- `menagerie/`: the Franka Emika Panda and Skydio X2 models from MuJoCo Menagerie, with their licences
- `fonts/`, `assets/`: static instances of Archivo and JetBrains Mono (SIL OFL), the logo, the panel texture
- `screenshots/`: the last frame of each recorded act, and act 4 mid-burst
