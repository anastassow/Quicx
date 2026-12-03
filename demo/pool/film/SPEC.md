# SPEC: The Quicx memory pool, tested

GOAL:    the viewer knows Quicx keeps every task in a fixed set of 16 KiB pages, and has seen each rule of that pool hold under test, with the numbers from the daemon itself.
OUTPUT:  HyperFrames, 1920 x 1080, 30 fps, MP4.
TIME:    125.5 s x 30 = 3765 frames. Music 120 BPM: 15 frames a beat; every scene lasts a whole number of beats, so every cut is on a beat.

LOOK:    ground #0a171d (Quicx ink), flat, no texture; text #edf2f5, body #c3ced5, muted #a1b0b9.
         One accent, Quicx orange #ff5700: the tasks in the rack, and one number or word per frame that carries the meaning.
         Display: Archivo condensed 860 (QuicxDisplay), 88-132 px, tracking -1%, uppercase only for chapter titles.
         Reading text: Archivo 400/560, 40-48 px. Labels on footage: Archivo semi-condensed 620, 30 px.
         Numbers and terminal: JetBrains Mono 400/560, tabular figures.
         Medium: a machined plate in MuJoCo (teal anodised steel, specular 0.5, one warm key light from upper left at 0.95, cool rim at 0.16, shadows on, fog from 2.1 m). The terminal is its own world: #061015, mono 30 px, no window chrome.
OBJECTS: the plate (the 512 KiB budget, it never grows); a tray per page on a slide joint (raised: owned by a size; low and lit: free but backed, one of the 4 kept warm; sunk and dark: memory with the OS);
         a cell per block slot (146 at 112 B, 35 at 464 B, 16 at 976 B), brighter for a more valuable task;
         rigid bodies for the tasks that leave without finishing (thrown to the "evicted" bin, dropped in the "refused" bin), and the worker's board for the order test.
         The terminal: the real runner output (runs/terminal.json) and the real `quicx status` captures (runs/<test>.json).
MOTION:  arrival expo.out (0.5-0.7 s); camera and group moves power2.inOut; exits power3.in, 60% of their entrance.
         Titles: per word, blur 6 px -> 0 and opacity 0 -> 1 in 0.13 s, 0.067 s apart; landed titles never move.
         Labels pinned to their part every frame (projected from MuJoCo), with a 1 px leader; they appear when named and stay until the shot ends.
         Counters: tabular, they change exactly when the footage's stats change (they are read from it, frame by frame).
         Seams: cut-the-curve LEFT (12% travel, power4 mirrored, 0.34 s out / 0.42 s in) as the current; Z push into the rack twice (hook -> machine, run -> sizes: deeper into the same thing); one upward seam into the result; inverse zoom into the mark.
SHOTS:
  0.0-7.0    hook: rack mid-burst, hero camera, 0.5x. "512 KiB." "28 pages." "Not a byte more." per word; then "The Quicx memory pool, tested." -> Z push.
  7.0-20.0   machine: wide rack filling at 0.6x; four labels pinned, one every ~3 s (page / owned / one cell = one task / dark = with the OS). -> LEFT.
  20.0-27.5  run: terminal, the real command typed (key ticks), the header line, the first test starting. Title: "8 tests. A real daemon each." -> Z push into the rack.
  27.5-36.0  sizes: back row, 0.5x; labels on pages 0, 3, 5 with block sizes; the runner's lines for the test at the bottom. -> LEFT.
  36.0-46.0  capacity: the last pages fill, 200 refused tasks drop into their bin (counter on the bin); "4,088 = 28 x 146" lands; the real `quicx status` pane. -> LEFT.
  46.0-57.0  evict: full of level-2 tasks (2.5x), then 300 level-9 arrive at 0.5x: dim tasks thrown out, bright ones take their slots. Counter on the bin. -> LEFT.
  57.0-68.0  refuse: split screen, never_up | must_fit at 0.75x, a caption each; both counters read evicted 0. -> LEFT.
  68.0-81.0  reshape: top view; fill 3x, drain 1.25x, reshape 0.8x; pages per size counted live. -> LEFT.
  81.0-90.5  order: 120 tasks, then the worker's board fills in delivery order, bright to dim. -> LEFT.
  90.5-104.5 memory: rack low view beside the real footprint chart, its cursor locked to the footage; 1,024 -> 1,472 -> 1,104 KB. -> LEFT.
  104.5-113.0 proof: "912 / 912" lands; one line on what it means; per-test counts. -> UP.
  113.0-120.0 result: the full runner output, "8 of 8 passed in 52.4 s" (riser + impact). -> inverse zoom.
  120.0-125.5 mark: Quicx logo carried in; "Keeps the valuable work when memory is full"; repo path.
BANNED:  dark void with small things floating (the rack fills >= 60% of the frame); glow, bloom, particles; gradients and glass cards; small monospace caps labels as decoration; corner HUD readouts; three cards in a row; KPI grids;
         everything fading and sliding up; titles that drift after landing; idle wobble; crossfades between worlds; the logo docked in a corner;
         any number not from runs/*.json or footage/*.json; synthesised chimes.
QA:      t=3 (hook title readable over footage), 13 (labels on their trays), 24 (terminal text real and legible at phone width), 33 (three block sizes legible),
         42 (refused count = bin, 4,088 line), 53 (eviction mid-flight), 62 (both halves read), 76 (976 B layout visible), 87 (board order bright -> dim),
         100 (chart cursor = footage), 109 (912 / 912), 117 (8 of 8), 123 (mark held).
