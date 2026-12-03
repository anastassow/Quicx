# REVIEW: The Quicx memory pool, tested (2:00)

## Version 2 (2:47)

- Removed the refusal scene and the refused bin and counter from the capacity test (refusing is not the point to make); the runner's own output in the recap still lists all 8 tests, as it ran.
- Added a chapter after "8 of 8 passed": the MuJoCo rover's whole run at 10x with its finds counted live (13 of 13 against 9), the factory line and the drone (0 against 14 rusty parts shipped; 3 against 0 hot panels found out of range), isolation (a new real test: two daemons, the camera one flooded, commands still wait 0.1 ms), a core per daemon (1.92x, from the README: the request said 1.94, the README says 1.92) and what an RTOS gives a queue, each claim pointing to the test in the film that showed it, with the README's caveat (no hard deadlines).

## Creative calls

- Built storyline A, "The rack" (`STORYLINES.md`): the pool as a MuJoCo machine, toured test by test, with the real runner output and `quicx status` as the second world. Not built: B (one terminal take) and C (eight racks at once).
- The rack is exact, not illustrative: `pool_model.py` replays apool's page rules from each test's events and matches 912 of 912 stats samples. The film says so in its own beat (proof, 99 s).
- Slow motion is simulated, not stretched: the explanation shot runs the physics at 0.42 speed and draws 60 fps; other shots play 60 fps footage at 0.45-0.64x.
- Labels are pinned to the parts they name: rack.py exports each part's screen position per frame, and the labels follow the camera.
- Copy follows the runner's own words ("level", not "value"); every number on screen is read from `assets/data.js` (runs + footage).
- Sound: the 120 BPM bed of the earlier Quicx films (code, no samples), ducked under 18 effects from the HyperFrames bundled set (Pixabay licence). No HeyGen catalog music: that needs a sign-in.

## Measured

- `hyperframes check`: passes, no errors.
- Seam gate (motion-doctrine): 12 of 12 seams pass (direction, speed match, one side visible per frame, the Z sign), stamped from `ledger.json`.
- Two review passes on the beat, seam and phone sheets; fixed: empty pin boxes showing before their words, a pin covering another, "KiB" uppercased, the proof number running into its grid, an empty first frame in the result, captions over bright cells in the split screen, chart labels colliding.
- The sound was measured, not heard: the render came out at -21.2 LUFS; `renders/quicx-memory-pool-tested-master.mp4` is that render with its audio mastered by ffmpeg loudnorm (two-pass) to -15.0 LUFS, peak -1.2 dBFS; the picture is copied untouched. The loudest moment is the impact on "8 of 8 passed" (109.6 s).

## Warnings kept on purpose

- `line_unread` on the result scene's lines: the whole run's output scrolls past in 1.5 s as a recap; the lines were each shown, readable, in their own test scene, and the final line holds 5 s.
- `line_unread` on the order test's check line (3.7 s against a 4.0 s floor): the board above it says the same thing in pictures.

## Weakest shot

The memory scene: the rack is at 60% to make room for the chart, so the four warm trays are small. With more time: a second camera close on the front row for the last 3 s.
