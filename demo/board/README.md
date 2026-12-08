# Quicx on a board

A rover drives between six rows of plants and looks for the sick ones. `rover.c` is the program that would run on the rover's Linux board: C, threads, and two Quicx daemons it talks to through [libquicx](../../src/client/quicx_client.h). MuJoCo stands in for the hardware: the physics, the two driven wheels, and two side cameras that are ray-cast with `mj_multiRay`, so no GPU is needed.

```
camera Quicx   320 KiB   2 cameras, 60 frames/s       ->  2 detectors, 40 frames/s between them
control Quicx  256 KiB   planner, 50 drive commands/s ->  motors
                         a weak radio: telemetry frames that arrive a byte every 40 ms
```

The cameras make more frames than the detectors can analyse (50 ms each, a stand-in for a neural network), so the camera Quicx's budget fills. The camera driver gives each frame a level from a cheap look at every 12th pixel: 12 if it sees orange spots, 8 if it sees plants, 3 if it sees only soil. The detectors read the orange pixels back into the field and name the plant. The drive commands go through their own daemon at level 15, so frames can never take their memory. At 12 s detector 1 dies holding a frame and comes back a second later. The motor driver stops the wheels if no command has come for 250 ms, as a real one would.

## Run it

```sh
make                                  # builds ./rover and ../../quicxd; MuJoCo from the repository's .venv
./rover --out runs/value              # about 71 s in real time; prints and writes the results
../../.venv/bin/python render.py runs/value     # runs/value/rover.mp4, replayed from the run's files
```

`./rover --admission refuse` keeps the budget but refuses new frames instead of evicting; `--quicx PATH` runs another daemon build; `--camera-pool`, `--seconds` and `--ports` are in `./rover --help`. A run writes `scene.xml` (the field it generated), `trajectory.csv` (the rover's pose every 20 ms), `stats.csv` (both daemons every 100 ms, read with `quicx_get_stats`), the two configs and logs, and `summary.json`.

`MUJOCO_DIR=/path make` uses another MuJoCo install that has `include/` and the library side by side. Tried on macOS (Apple M4 Pro); the Makefile also looks for `libmujoco.so`, but the demo has not been run on Linux yet.

## Results

From the `summary.json` of each run in `runs/`, same field (21 sick plants of 126), same machine:

| | value | refuse | 2.1.0 daemon, value |
|---|---|---|---|
| route driven | all 35.0 m in 70.6 s | all 35.0 m in 70.7 s | 10.1 m in 120 s, stopped by the time limit |
| sick plants found | 21 of 21 | 21 of 21 | 7 of 21 |
| frames showing a sick plant: analysed | 694 of 696 (2 refused) | 506 of 698 (192 refused) | 2,109 of 2,340 |
| soil-only frames (level 3): evicted | 599 of 1,067 | none, 407 refused | 251 of 601 |
| frame held by the crashed detector | given to detector 0 | given to detector 0 | lost |
| drive commands: delay p50 / p99 / max | 0.12 / 0.24 / 5.39 ms | 0.12 / 0.23 / 1.11 ms | 0.07 / 0.24 / 2,767 ms |
| motor watchdog stops | 0 | 0 | 42 |
| peak memory, camera / control Quicx | 256 / 16 KiB | 256 / 16 KiB | 256 / 16 KiB |

With `value`, when the budget was full, a frame of soil made room for a frame of a sick plant: all 529 frames the camera rated 12 reached a detector. The 2 refused frames did show a spot, but the cheap check missed it and rated them 8. With `refuse`, a quarter of the frames that showed a sick plant (192 of 698) were turned away because the budget was full of earlier ones. Each sick plant shows up in many frames, so both runs still found all 21; on a faster rover or a sparser camera the lost frames would be lost plants. In both runs the drive commands' slowest delay was a few milliseconds while the camera's daemon sat at its limit and the radio trickled in, and the frame that the crashed detector held went to the other one.

The last column is the daemon from before this change (2.1.0). It read a frame piece by piece and waited up to 1 s for each missing piece, inside its one event loop. A 65-byte radio frame takes 2.6 s to arrive, and for those 2.6 s no other client of the control daemon was served: the slowest drive command took 2.77 s, the motor driver stopped the wheels 42 times, and in 120 s the rover covered 10.1 m of the 35 m route. It found 7 sick plants because it only got through the first row. The crashed detector's frame was lost, since 2.1.0 freed a task when it sent it. The memory numbers are the same in all three runs: the budget is the same.

The 272 KiB on the video is the camera daemon's task pool: what is left of its 320 KiB after the control pool for connections and workers.

## Files

- `rover.c`: the whole program: the field, the threads (physics, cameras, detectors, planner, motors, radio, stats), starting and stopping the daemons, the summary
- `render.py`: the video, replayed from `trajectory.csv`, `stats.csv` and `summary.json`; uses the theme and fonts of `../mujoco`
- `Makefile`: finds MuJoCo, builds `rover` with `libquicx`
- `runs/`: the three runs above (videos and logs are not committed)
