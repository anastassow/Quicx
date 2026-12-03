# The Quicx memory pool, tested

Eight tests of the pool (`src/alloc/apool.c`) against the real daemon, a MuJoCo machine that replays each test page by page, and a film of both.

| file | what it does |
|---|---|
| `pool_tests.py` | the tests. Each starts `quicxd` on a 512 KiB pool (28 task pages of 16 KiB), drives it over QXP and checks exact numbers through the stats the CLI reads (`quicx status`). `--record runs` keeps every allocation, refusal, eviction and free, the stats 20 times a second, and the real `quicx status` output at key moments |
| `isolation_test.py` | two real daemons, nothing shared: the camera one is flooded with 6,000 frames while a command goes to the other every 25 ms, then a worker drains the camera one. All 315 commands done; median wait 0.18 ms before the flood and 0.13 ms during it (p99 0.26 ms); the camera daemon fills its 28 pages (+448 KB), evicts 1,466 frames, and gives 24 pages back within 0.1 s of the drain (1,104 KB, 4 warm pages kept); the commands daemon stays at 1,056 KB throughout |
| `pool_model.py` | apool's page logic in Python (the same lists in the same order as `apool.c`). `check()` proves the replay against the daemon: every stats sample must be a state the model passes through, in order |
| `rack.py` | the MuJoCo machine: a plate with 28 wells, a tray per page on an actuated slide joint, a cell per block slot; evicted and refused tasks are rigid bodies thrown into bins; the order test fills a worker's board. Writes `footage/<test>.mp4` (60 fps) and `footage/<test>.json` (the stats per frame and where each part is on screen) |
| `film/` | the HyperFrames project that cuts it all together (`index.html`, `compositions/`, `SPEC.md`, `REVIEW.md`) |

```bash
python3 demo/pool/pool_tests.py --quicx ./quicxd --record demo/pool/runs   # 8 of 8 passed in 52.4 s
python3 demo/pool/isolation_test.py --quicx ./quicxd                      # two daemons: commands and memory unaffected by the camera's flood
python3 demo/pool/pool_model.py demo/pool/runs/*.json                     # every stats sample of every run matches
python3 demo/pool/rack.py demo/pool/runs/*.json                           # the footage (MuJoCo, ~15 s a test)
cd demo/pool/film && python3 build_data.py && python3 sound.py            # the film's data and sound
npx hyperframes render                                                    # the film (HyperFrames)
# then the sound is mastered to -15 LUFS with ffmpeg loudnorm (two passes), the picture copied: film/renders/*-master.mp4
```

## The tests

| test | what it checks | result |
|---|---|---|
| Each size gets its own pages | 48, 400 and 900 B payloads get 112, 464 and 976 B blocks, 146, 35 and 16 to a page, each size in pages of its own | 3 + 2 + 2 pages |
| Exactly as many tasks as the pages hold | 28 pages x 146 = 4,088 tasks accepted, the next 200 refused | 4,088 / 200 |
| Full: the least valuable task makes room | full of level-2 tasks, 300 level-9 tasks evict exactly the 300 oldest | ids 1-300 |
| Never evicts a more valuable task | full of level-9 tasks, 100 level-3 tasks are refused | 0 evicted |
| Evicts only when the freed block fits | full of 112 B blocks, 20 tasks of 976 B are refused, nothing is evicted | 0 evicted |
| Free pages move between sizes | drained, the 28 pages are free; 300 big tasks take 19 of them as 976 B pages | 28 -> 0, 0 -> 19 |
| Highest level first, oldest first | 120 tasks at six levels reach a worker in exactly that order | 120 of 120 |
| Memory goes back to the OS | a burst adds 448 KB (28 x 16 KiB); after the drain, all but the 4 warm pages go back | 1,024 -> 1,472 -> 1,104 KB |

## Is the rack telling the truth?

The stats report blocks and pages per size, not which block is in which page. `pool_model.py` follows `apool.c` exactly (cold pages in address order, a size's list head first, a freed block reused first, empty pages to the head of the warm list, the coldest purged past `warm`). Replaying each test's events through it, all 912 stats samples of the 8 tests are states the model passes through, in order, and every test ends in exactly the state the daemon reports. So every block on screen is in the page and slot apool gave it.

What the rack shows that the stats do not report: which pages are warm (backed) and which were purged. These come from the same model; the memory curve of test 8 (+448 KB, then down to +80 KB) agrees with it.
