<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.png">
    <img src="docs/assets/banner-light.png" alt="Quicx, a task queue with a hard memory limit" width="100%">
  </picture>
</p>

Quicx is a task queue for devices and servers with little memory. Producers send it tasks over TCP, workers take them one at a time, and the producer hears back when a task is done. It is given one memory budget when it starts and never goes past it. When the budget is full, it keeps the most valuable work: a new task can push out a waiting task of lower value, but only when Quicx's own allocator proves that the freed memory will hold the new task. As far as I could find, no other task queue does this.

Because every task takes a known amount of memory, the capacity of a budget can be worked out before the device leaves the desk. Each daemon is a single thread with nothing shared, so one daemon per core gives isolation and adds throughput: two daemons on two cores did 1.92 times the work of one. The whole program is 36 KB on a Raspberry Pi, with no dependencies.

Website: [quicx.dev](https://quicx.dev). Documentation: [quicx.dev/docs](https://quicx.dev/docs). Every number on this page comes from a script in this repository; [`docs/README.md`](docs/README.md) lists which one.

## Contents

- [What it gives you](#what-it-gives-you)
- [Install and run](#install-and-run)
- [When the budget is full: keep the most valuable work](#when-the-budget-is-full-keep-the-most-valuable-work)
- [Robots in MuJoCo: Quicx against RabbitMQ](#robots-in-mujoco-quicx-against-rabbitmq)
- [Plan capacity before you deploy](#plan-capacity-before-you-deploy)
- [Isolation: a daemon per part, a core per daemon](#isolation-a-daemon-per-part-a-core-per-daemon)
- [RTOS-style guarantees on a normal OS](#rtos-style-guarantees-on-a-normal-os)
- [How a task moves through the daemon](#how-a-task-moves-through-the-daemon)
- [The allocator](#the-allocator)
- [Measured](#measured)
- [Research: learning what a task is worth](#research-learning-what-a-task-is-worth)
- [Using it from code](#using-it-from-code)
- [Configuration](#configuration)
- [When not to use Quicx](#when-not-to-use-quicx)
- [Building and tests](#building-and-tests)
- [Repository layout](#repository-layout)

## What it gives you

| | Measured |
|---|---|
| The most valuable work survives overload | 100 % of valuable tasks done under overload, against 31.6 % for a queue that refuses new tasks; a valuable task waits 4.1 ms instead of 3.5 s |
| It finds what matters on a robot | three robots in MuJoCo, the same frames to Quicx and RabbitMQ: 13 of 13 sick plant patches found (RabbitMQ 9), 0 of 15 rusty parts shipped (RabbitMQ 14), all 3 hot panels seen out of radio range found (RabbitMQ 0) |
| Memory is a hard limit | the queue never takes more than its budget; a full queue answers `ERROR 0x01` and keeps running |
| Memory goes back when the work is done | a page holds memory only while it holds tasks: after a burst of 200,000 tasks Quicx was at 2.2 MB the moment its queue was empty; RabbitMQ was at 243 MB and took 30 s more to get to 130 MB |
| Capacity is known in advance | the formula below gave exactly the measured count in every test (46,593 tasks of 100 B in 8 MiB) |
| The pages do what the design says | 8 tests on the real daemon check its pages through `quicx status`, and all 912 stats samples match a replay of apool's page lists |
| Two daemons on two cores do 1.92 times the work of one | 35,000 tasks/s against 18,200 for one daemon, each daemon pinned to its own core (Intel i3-2100, Linux) |
| Each part of a device gets its own resources | a daemon per part, each with its own memory budget, core and port: while the camera's daemon was flooded and full, commands to the daemon next to it took 0.13 ms (median), no longer than before, and its memory did not move; filling one of ten daemons left the other nine untouched |
| Bigger tasks when needed | `make MAX_PAYLOAD=8192` builds a daemon for 8 KiB tasks; 1,002 tasks of 8,000 B fit in 8 MiB, exactly what the formula gives |
| Small and fast | 36 KB on Linux arm64 (a Raspberry Pi), no dependencies; 81,900 tasks/s and a 49 µs median on an Apple M4 Pro |

## Install and run

```sh
curl -fsSL https://quicx.dev/install.sh | sh
```

The script downloads the `quicx` binary for your OS and CPU from [Quicx-Releases](https://github.com/Quicx-Engine/Quicx-Releases) and puts it in `/usr/local/bin`. Each version there has a `SHA256SUMS` file to check a download against. To build from source, see [building and tests](#building-and-tests).

```sh
quicx start                        # port 16381, 8 MiB
quicx start --config quicx.conf    # with a config file
quicx status                       # what the daemon is doing right now
quicx stop
```

The command line is the whole interface for running Quicx: `quicx start`, `stop`, `status` and `version`, each with `--port` so several daemons on one machine are told apart, and `--config` for a settings file. `quicx status` reads the live counters over a unix socket. With 1,200 tasks of 100 B and 300 of 900 B waiting and no worker connected:

```

  quicx v2.1.0  ·  pid 88813  ·  up 0h 0m 01s

  tasks     submitted       1,500
            completed           0   ░░░░░░░░░░░░░░░░░░░░     0.0%
            failed              0                            0.0%
            evicted             0                            0.0%   for more valuable tasks
            in flight       1,500   = 1500 queued + 0 running
            queued          1,500

  workers   busy                0   ░░░░░░░░░░░░░░░░░░░░     0.0%
            idle                0
            total               0   · 0 registered since start

  memory    32 / 508 pages          █░░░░░░░░░░░░░░░░░░░     6.3%
            pool 7.95 MiB, 16 KiB pages · 2 sizes in use

           176B    1,200 /   1,209  ███████████████████░    99.3%    13 pages
           976B      300 /     304  ███████████████████░    98.7%    19 pages
```

## When the budget is full: keep the most valuable work

A queue that is out of memory has to drop something. Most queues refuse the newest task (Redis with `maxmemory`, RabbitMQ with `reject-publish`), and streaming tools drop the oldest (GStreamer's leaky queue, NATS with `discard old`). Neither looks at what the work is worth.

In Quicx a producer can give each task a value level from 0 to 15 with `MSG_SUBMIT_VALUED`. Higher levels are dispatched first. When the budget is full and a task arrives, Quicx looks for a waiting task of a lower level, the oldest of the lowest level first, evicts it, and tells its producer with `MSG_FAILED` and the reason `evicted`. Level 15 is never evicted, so a stop command cannot bounce off a queue full of camera frames. Plain `MSG_SUBMIT` tasks get level 8, so a queue whose clients send no values simply refuses new tasks when full.

What a general-purpose allocator cannot tell a queue is whether freeing a particular task will make room for the new one: the memory may come free in a page the new task cannot use, and the evicted task would be lost for nothing. apool knows. `apool_free_makes_room` allows an eviction only when the victim's block is the same size as the new one, or when it is the last live block of its page and the reserve lets the new size take that page. A task is never thrown away without making room. `test_admission` checks these rules (26 checks).

Measured on the real daemon: a 256 KiB budget (1,752 tasks), one worker at 2 ms per task, median of 3 runs. Steady: 2,000 tasks a second for 15 s, one in ten valuable, chosen at random. Burst: valuable tasks at 1,000 a second for 3 s, then ordinary ones at 2,000 a second for 9 s. All four rules ran on the same daemon (`admission = refuse | oldest | value`), so only the rule differs.

| When the budget is full | steady: valuable tasks done | steady: wait of a valuable task | steady: tasks evicted | burst: valuable tasks done |
|---|---:|---:|---:|---:|
| refuse the new task, no values | 31.6 % | 3,506 ms | 0 | 100 % |
| order by value, refuse the new task | 31.2 % | 4.1 ms | 0 | 100 % |
| evict the oldest | 100 % | 4.1 ms | 20,749 | 64.6 % |
| **Quicx: evict by value, only with proven room** | **100 %** | **4.1 ms** | **2,056** | **100 %** |

Ordering by value alone shortens the wait but cannot save valuable tasks that arrive while the budget is full. Evicting the oldest saves them in the steady run but evicts ten times as much work, and in the burst the flood of ordinary tasks pushes out 1,062 valuable ones. Only evicting by value keeps every valuable task in both runs. Every rule completes the same number of tasks (about 9,250 and 7,750), so the choice costs no throughput. [Script](docs/report/scripts/admission/bench_admission.py), [raw results](docs/report/results/admission).

### What else does this

I checked the queues and brokers that are used most and the systems in the literature that drop data under overload. Each has some of the parts; none has all four.

| | task queue with workers | exact memory limit | keeps the valuable work when full | evicts only with proven room |
|---|:---:|:---:|:---:|:---:|
| Redis, with Celery or BullMQ | yes | partly ¹ | no | no |
| RabbitMQ | yes | partly ² | no | no |
| NATS JetStream | yes | partly ³ | no | no |
| beanstalkd | yes | no | no | no |
| Mosquitto (MQTT) | no | yes | no | no |
| Eclipse iceoryx | no | yes | no | no |
| GStreamer `queue` | no | partly ³ | no | no |
| network switches with push-out [[14]](#ref-14) | no | yes | yes | not needed ⁴ |
| Aurora load shedding [[12]](#ref-12) | no | no | yes | no |
| **Quicx** | **yes** | **yes** | **yes** | **yes** |

1. `maxmemory` counts Redis's data, not the process: set to 56 MiB, Redis peaked at 63.7 MiB in a 64 MB container.
2. RabbitMQ blocks publishers when the whole process passes a share of RAM; `x-max-length-bytes` counts message bodies only.
3. The limit counts message bytes, not the memory they take.
4. Cells have one size, so pushing one out always frees exactly enough.

Keeping the more important data is an old idea: switches push lower-priority cells out of a full buffer, Aurora sheds the least useful tuples, and web caches evict by value per byte (GreedyDual-Size [[13]](#ref-13)). There, every item has one size or only bytes are counted, so freeing always makes room. In a queue of tasks of different sizes it does not, and Quicx asks its allocator before it evicts.

## Robots in MuJoCo: Quicx against RabbitMQ

<img src="docs/assets/mujoco-robots.jpg" alt="The three simulated machines: a field rover among plants, a Franka Emika Panda arm over a conveyor belt, and a Skydio X2 drone over rows of solar panels" width="100%">

The benchmark above counts tasks. To see what keeping the valuable work means for a machine, I built three in MuJoCo, a physics simulator. Each has cameras that make frames faster than its model can check them:

- A field rover looks for sick plants. Two cameras take 30 frames a second and the model checks 8. Nobody labels a frame: the producer learns from the worker's scores which camera sees disease and sets the levels from that.
- On an inspection line, two Franka Emika Panda arms push rusty parts into a reject bin. Three cameras send 90 frames a second into a model that checks 8. A cheap check at the cameras sets each frame's level, and a part the model has not judged by the time it reaches the arm goes into the shipping crate.
- A Skydio X2 drone looks for hot solar panels. The model runs on the ground and takes work over the radio, so beyond the radio's range every frame has to wait on the drone.

Every frame goes to Quicx and to RabbitMQ 4.4.1 at the same time, with the same level and the same limit of 146 frames, and one worker per queue runs the same detector on the rendered pixels. Only the queue differs. RabbitMQ ran as a priority queue with its default overflow, `drop-head`, and again with `reject-publish`; Quicx also ran with `admission = refuse`. Each pair ran once for 120 s on an Apple M4 Pro:

| | Quicx, `admission = value` | RabbitMQ, drop-head | RabbitMQ, reject-publish | Quicx, `admission = refuse` |
|---|---:|---:|---:|---:|
| rover: sick plant patches found | **13 of 13** | 9 of 13 | 12 of 13 | 13 of 13 |
| rover: median time to find one | **0.65-0.70 s** | 4.38 s | 0.92 s | 0.97 s |
| line: rusty parts shipped | **0 of 15** | 14 of 15 | 6 of 15 | 7 of 15 |
| drone: hot panels found | **11 of 11** | 7 of 11 | 7 of 11 | 7 of 11 |
| drone: found, of those seen beyond radio range | **3 of 3** | 0 of 3 | 0 of 3 | 0 of 3 |
| memory of the whole process | 1.0 MB | 120-121 MB | 119-121 MB | 1.0 MB |

Quicx with `admission = value` ran three times on each machine, once next to each of the other queues, and found everything every time; its column gives the range of the three runs. RabbitMQ's default is the worst case here: in a priority queue the head is the most valuable message waiting ([RabbitMQ docs](https://www.rabbitmq.com/docs/priority)), so drop-head throws away exactly the frames that matter. `reject-publish` and `refuse` keep whatever arrives while there is room, whatever it is worth. Only evicting by value found every patch, every rusty part and every hot panel.

It has a price, and the runs show it: the frames Quicx keeps wait longer. On the rover, the queues that refuse when full got more sick frames checked within a second of the camera (22-26 % against 17-18 %), and on the drone the other queues found their 7 hot panels sooner (median 0.26-0.33 s against 1.8-1.9 s). Where only fresh data matters, `admission = oldest` makes Quicx a leaky queue instead: the oldest waiting task makes room, still only with proven room, and level 15 is never dropped.

The queues are real, and so is every message between them and their clients over TCP, every eviction and every counter. So are the robots (MuJoCo Menagerie's Panda and X2), their physics, and the frames, which MuJoCo renders and the detectors check pixel by pixel. Modelled: the model's run time (125 ms a frame, like a small network on an edge device), the rover's driving, the belt, the thermal camera (a temperature per object plus noise) and the radio (in range or not). [How to run them](demo/mujoco/README.md), [raw results](demo/mujoco/runs).

### Memory: held while tasks wait, given back when they are done

The idea is to size a budget to the work you expect, with the [capacity formula](#plan-capacity-before-you-deploy), so that in normal running nothing is refused. Quicx does not hold that budget in memory. It maps the address space once, and a page takes physical memory only while it holds tasks. When a page empties, it joins the warm pages, which stay backed for the next burst (`warm_pages`, an eighth of the pages by default); beyond those, an empty page goes back to the OS at once (`madvise`). So a generous budget costs only what is in use. If the estimate was short and the budget fills, the value levels settle it: the least valuable waiting work makes room, and the memory stays where it is.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/memory-dark.png">
  <img src="docs/assets/memory-light.png" alt="Two charts of memory over time. A burst of 200,000 tasks: Quicx rises to 22.6 MB and falls page by page as its queue drains, to 2.2 MB the moment it is empty; RabbitMQ peaks at 268 MB and takes about 30 seconds to come down to 130 MB. Two daemons of 512 KiB: the camera daemon grows by 448 KB as its 28 pages fill, stays flat while it evicts 1,466 frames, and gives 24 pages back within 0.1 s of being drained, keeping 4 warm pages; the commands daemon stays at 1,056 KB." width="100%">
</picture>

- On the robots the budget was too small on purpose: 80 KB, 146 frames, the same limit RabbitMQ had. The rover's Quicx was full most of the run. It accepted 1,937 frames, evicted 888 of them for more valuable ones and refused 1,452 that no less valuable waiting frame could make room for, and its whole process stayed at 1.0 MB. RabbitMQ's process used 120 MB for the same 146 frames.
- A burst of 200,000 tasks, into a 64 MB budget with 64 warm pages (1 MB) and into RabbitMQ with no limit, drained by 4 workers each. Quicx's process went from 1.1 MB to 22.6 MB, fell page by page as the queue drained, and was at 2.2 MB the moment it was empty: its idle footprint and the warm pages. RabbitMQ went from 120 MB to 268 MB, was at 243 MB when its queue was empty, 222 MB 5 s later, and came down to 130 MB over the next 30 s.
- Two daemons of 512 KiB on one machine, from the [isolation test](#isolation-a-daemon-per-part-a-core-per-daemon). The camera's daemon started at 1,024 KB and grew by one 16 KiB page at a time as its pages filled, 448 KB for all 28. Full, it evicted 1,466 frames and grew no more. When a worker drained it, 24 of the 28 pages went back to the OS within 0.1 s, and it settled at 1,104 KB with its 4 warm pages. The commands' daemon next to it stayed at 1,056 KB from start to end: one daemon's flood takes nothing from another.

The same run in MuJoCo. The rack ([`demo/pool/rack.py`](demo/pool/rack.py)) replays the run's own events through apool's page rules, so each tray shows what its page's memory is doing: raised while it holds tasks, low while it is empty and kept warm, sunk once its memory is back with the OS.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/rack-memory-dark.png">
  <img src="docs/assets/rack-memory-light.png" alt="The two daemons drawn in MuJoCo at three moments. Before the flood, the camera daemon has all 28 pages with the OS, 1,024 KB. Full, all 28 trays are raised and filled, evicted frames fly into a bin, 1,472 KB. Drained, 4 trays sit low as warm pages and 24 are sunk back to the OS, 1,104 KB. The commands daemon has one warm page and 1,056 KB at every moment." width="100%">
</picture>

## Plan capacity before you deploy

A task is a 64-byte record plus its payload, rounded up to 16 bytes. A 16 KiB page holds as many blocks as fit whole. Three pages hold connections and workers, and 1/64 of the task pages are kept for a size that has none yet:

```
block      = ceil((64 + payload) / 16) * 16
per page   = floor(16384 / block)
task pages = pool / 16 KiB - 3 - (one page of records per 512)
tasks      = (task pages - task pages / 64) * per page
```

| pool_size | payload | calculated | measured |
|---|---|---:|---:|
| 8 MiB | 100 B | 46,593 | 46,593 |
| 8 MiB | 40 B | 73,146 | 73,146 |
| 256 KiB | 48 B | 1,752 | 1,752 |

An example: a camera makes 30 frames a second and the model analyses 10, so 20 more frames wait every second. Each task carries the frame's number and path (48 bytes), a 112-byte block. With `pool_size = 208K` Quicx holds exactly 1,314 waiting frames in 208 KB of queue memory. The queue is full after about 65 seconds; from then on more valuable frames displace less valuable ones, and the device keeps running.

## Isolation: a daemon per part, a core per daemon

Running several daemons gives two things. Each part of a device gets its own resources, a memory budget, a core and a port, so one part cannot take what another needs. And the work grows with the cores: **two daemons on two cores did 1.92 times the work of one**.

A budget is a wall: whatever happens to the flow of tasks, the queue cannot take memory the model or the OS needs. Several daemons turn that into isolation between the parts of a device. Give the camera, the motor commands and the telemetry a daemon each, with its own budget: a flood of frames fills the camera's budget and nothing else, and a stop command never waits behind frames. Each daemon is a separate process with its own port, budget, CLI socket and pid file. Daemons share nothing, so they never wait for each other, and work can be spread across several the way a load balancer spreads requests.

```sh
quicx start --port 16401 --config camera.conf
quicx start --port 16402 --config commands.conf
quicx status --port 16401
quicx stop --port 16402
```

On Linux, pin each daemon to its own core with `taskset -c N`. On an Intel i3-2100 (two cores), with every producer and worker held on the other two hardware threads in both runs, median of 3:

| daemons, each pinned to its own core | per daemon | total | CPU per daemon |
|---:|---:|---:|---:|
| 1 | 18,200 tasks/s | 18,200 tasks/s | 97 % |
| 2 | 17,500 tasks/s | 35,000 tasks/s | 96-97 % |

Two daemons do 1.92 times the work of one. The core has to be theirs: with nothing pinned and the test's clients on the same cores, the second daemon adds 29 %. On an Apple M4 Pro, where the test's clients run on the same cores, the total stays at the machine's limit but splits evenly: six daemons got 10,000 tasks/s each, within 5 % of one another. With ten daemons of 8 MiB on one machine, filling one to its limit left the other nine accepting tasks as before; an idle daemon takes about 1.4 MiB. [Scripts](docs/report/scripts/several), [Linux results](docs/report/results/several/linux-i3.md), [Mac results](docs/report/results/several/summary.md).

What isolation means for a device, measured with two daemons of 512 KiB on the M4 Pro ([`demo/pool/isolation_test.py`](demo/pool/isolation_test.py)). The camera's daemon gets 6,000 frames at 1,500 a second, far more than its 4,088 places, with no worker until the flood is over: it fills its 28 pages and evicts 1,466 of its least valuable frames, and then a worker drains it. The commands' daemon gets a level-15 command every 25 ms the whole time and has a worker that does each at once. All 315 commands were done and none was refused, and a command took no longer from submit to done during the flood than before it: 0.13 ms median during the flood, 0.18 ms before it (0.26 ms at the 99th percentile during the flood). The commands' daemon used the same memory from start to end, 1,056 KB, while the camera's daemon grew by 448 KB and gave 384 KB back ([the chart above](#memory-held-while-tasks-wait-given-back-when-they-are-done)).

The default port keeps `/tmp/quicx.sock` and `/tmp/quicx.pid`; any other port uses `/tmp/quicx-<port>.sock` and `/tmp/quicx-<port>.pid`.

## RTOS-style guarantees on a normal OS

On microcontrollers, a real-time OS such as FreeRTOS or Zephyr gives a task queue memory fixed in advance and priorities. The cameras and models of a robot usually run on Linux, where a plain queue grows until memory runs out. Quicx brings those two properties to Linux: queue memory known before the device starts, and critical work that goes first and is never refused. It also goes one step further than an RTOS queue, which makes the sender wait or returns an error when full, whatever the message: Quicx evicts less valuable work instead. It does not give hard deadlines; for motor control, keep the RTOS.

## How a task moves through the daemon

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/report/figures/quicx-architecture-dark.png">
  <img src="docs/report/figures/quicx-architecture-light.png" alt="Quicx component diagram: producers and workers talk to quicxd over TCP; inside, an event loop and the protocol feed the server, daemon, queue and dispatcher; every task lives in one block of the task pool from SUBMIT until it is sent as TASK." width="100%">
</picture>

The orange path in the diagram, in order:

1. A producer sends SUBMIT (or SUBMIT_VALUED with a level) with a task type and up to 1,024 bytes of payload.
2. The server reads a frame as far as it has arrived and never waits for the rest: each connection remembers how far its frame has got, and the loop goes on with the other clients until more bytes come. So a slow or broken link never holds up anyone else. As soon as a task's level and type are in, the server takes one block from the task pool (a 64-byte record with room for the payload behind it) and reads the payload straight into it. If there is no room, admission tries to evict a lower-level task with proven room; if it can't, the producer gets `ERROR 0x01`, the rest of that payload is dropped as it arrives, and the connection keeps working.
3. The daemon appends the task to the queue of its level and replies OK with the task's id.
4. As soon as a worker has sent READY, the dispatcher takes the oldest task of the highest level.
5. The task goes to that worker as TASK.
6. The worker holds the task until it answers DONE or FAILED for that task's id; the daemon passes the answer on to the producer and only then frees the block. If the worker disconnects first, the task goes back to the front of its level and runs on the next worker, so delivery is at-least-once. A task that has lost four workers is given up, and its producer gets `FAILED` with the reason `worker lost`.

Connections and workers live in a separate control pool of 3 pages. A queue full of tasks can't touch that memory, so a worker can always connect and start draining it.

The daemon is about 3,400 lines of C in `src/` (2,313 without blank lines and comments), one folder per part, with every header next to its `.c` file:

- `src/net/`: `event_loop.c` waits on every socket with kqueue or epoll, in one thread; `server.c` accepts connections, checks frames and allocates each task's block
- `src/qxp/`: `protocol.c` reads and writes QXP frames
- `src/core/`: `daemon.c` handles each message (queue a task, register a worker, forward a result); `queue.c`, `dispatcher.c` and `workers.c` hold the queue (one FIFO per level), hand tasks to idle workers and track who is idle or busy; `admission.c` decides which waiting task, if any, makes room when the budget is full; `quicx.c` ties the pools, queue and workers together; `stats.c` keeps the counters
- `src/alloc/`: `apool.c` is the allocator
- `src/config/`: `config.c` and `pool_config.c` read `quicx.conf`
- `src/cli/`: `cli.c` is the command line, including `quicx status`

## The allocator

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/report/figures/apool-architecture-dark.png">
  <img src="docs/report/figures/apool-architecture-light.png" alt="apool v2: one mapping of 16 KiB pages and 32 B page records; size classes own lists of pages; freed blocks inside a page form an encoded free list; empty pages stay warm, then give their memory back." width="100%">
</picture>

apool maps the whole budget once: 508 pages of 16 KiB, followed by a 32-byte record for each page. A page in use holds blocks of one size, out of 68 sizes from 16 to 1,088 bytes. Blocks have no header. The allocator finds a block's page by dividing its offset by 16 KiB, and the page's record says the rest: which size it serves, how many blocks are live, where its free list starts. Freed blocks are chained through their own first bytes, so allocating and freeing take the same time however full the pool is. When the last block on a page is freed, the page goes back to a shared list, and whichever size needs a page next takes it. That is also what lets the allocator prove that an eviction makes room.

Each technique comes from an earlier allocator. I put every one behind its own switch so its effect could be measured separately, and kept the ones that helped:

| Technique | Taken from | Effect | Cost |
|---|---|---|---|
| Pages change size class | slab allocator [[1]](#ref-1), mimalloc [[3]](#ref-3), memcached [[8]](#ref-8) | 46,593 tasks of 100 B fit in 8 MiB | none measured |
| Reserve | Linux zone watermarks [[6]](#ref-6), memcached [[8]](#ref-8) | after a flood of one size, a new size still gets a page (16 tasks of 900 B instead of 0) | 1.4 % less capacity at 100 B |
| Hardening | mimalloc's secure mode [[3]](#ref-3) | a double free or an overwritten free-list link is detected | 1 ns per task on the M4 Pro, 13 ns on the i3 |
| Purge with a warm list | jemalloc [[4]](#ref-4), mimalloc [[3]](#ref-3), `madvise` [[9]](#ref-9), [[10]](#ref-10) | 1,104 KB held after a drain instead of 8,096 KB | 102 ns per block instead of 8.7 when the whole pool fills and empties again and again |
| One block per task | new in Quicx | about 10 ns less per task on the M4 Pro, 48 ns on the i3 | none |
| Control pool | reserved pools in Linux (`mempool`) [[7]](#ref-7) | workers can register even when the task pool is full | 3 pages of the budget |

Two more were tried and aren't used. Taking blocks from the fullest page first (Hoard [[2]](#ref-2)) made no difference for queue traffic and cost about 5 ns per task. Giving long-lived blocks pages of their own (LLAMA [[5]](#ref-5)) only helps if the caller says which tasks will live long, and the daemon doesn't do that yet. The 16 KiB page size was measured too: 4 KiB pages made each operation slower (22.2 against 14.9 ns per task), and 64 KiB pages held fewer tasks in a mixed queue (23,680 against 29,952).

### The pages at work

<img src="docs/assets/rack-capacity.jpg" alt="The MuJoCo rack: 28 trays full of 112-byte blocks, 4,088 tasks accepted, next to the real quicx status output" width="100%">

Eight tests in [`demo/pool/pool_tests.py`](demo/pool/pool_tests.py) drive the real daemon on a 512 KiB budget: 32 pages of 16 KiB, of which 28 hold tasks (3 are the control pool and 1 holds the page records). They check exact numbers in the stats that `quicx status` reads. All 8 pass:

| Test | What it checks | Result |
|---|---|---|
| Each size gets its own pages | 48, 400 and 900 B payloads get 112, 464 and 976 B blocks, 146, 35 and 16 to a page, each size in pages of its own | 3 + 2 + 2 pages |
| Exactly as many tasks as the pages hold | 28 pages × 146 = 4,088 tasks accepted, the next 200 refused | 4,088 accepted, 200 refused |
| Full: the least valuable task makes room | full of level-2 tasks, 300 level-9 tasks evict exactly the 300 oldest | ids 1-300 evicted |
| Never evicts a more valuable task | full of level-9 tasks, 100 level-3 tasks are refused | 0 evicted |
| Evicts only when the freed block fits | full of 112 B blocks, 20 tasks of 976 B are refused and nothing is evicted | 0 evicted |
| Free pages move between sizes | drained, the 28 pages are free; 300 big tasks take 19 of them as 976 B pages | 112 B pages 28 → 0, 976 B pages 0 → 19 |
| Highest level first, oldest first | 120 tasks at six levels reach a worker in exactly that order | 120 of 120 |
| Memory goes back to the OS | a burst adds 448 KB (28 × 16 KiB); after the drain, all but the 4 warm pages go back | 1,024 → 1,472 → 1,104 KB |

The stats count blocks and pages per size, not which block is in which page. [`demo/pool/pool_model.py`](demo/pool/pool_model.py) follows the lists of `apool.c` in the same order: a size fills the page at the head of its list; a new page is the most recently emptied warm page, or else the next cold one in address order; inside a page the most recently freed block goes out first; a page whose last block is freed goes to the head of the warm list, and past the warm limit the coldest gives its memory back. Replayed through it, each of the 912 stats samples of the eight tests is a state the model passes through, in order, and every test ends in exactly the state the daemon reports. The MuJoCo rack in the pictures here ([`demo/pool/rack.py`](demo/pool/rack.py)) is drawn from that replay, so every task in them sits in the page and slot apool gave it.

## Measured

Default settings, `-O2`, on an Apple M4 Pro (macOS 26.5, Apple clang 17) and an Intel Core i3-2100 from 2011 with 2 cores and 4 threads (Ubuntu 24.04, gcc 13.3). The clients are written in C and run on the same machine, over loopback TCP. Median of 5 runs:

| | M4 Pro | i3-2100 |
|---|---:|---:|
| throughput (tasks/s) | 81,900 | 19,000 |
| latency p50 | 49 µs | 123 µs |
| latency p90 | 64 µs | 157 µs |
| latency p99 | 98 µs | 198 µs |
| latency p99.9 | 143 µs | 208 µs |

Throughput is a closed loop: 8 workers and 2 producers, each producer with 4 connections and 32 tasks in flight per connection, 10 seconds, no errors. Latency is from submit until the task is done, in an open loop at a fixed rate (40,000 tasks/s on the Mac, 9,000 on the i3), counted from the moment each task was due to be sent, so a stall shows up.

Tasks that fit in the default 8 MiB, the same on both machines:

| Payload | Tasks |
|---|---:|
| 40 B | 73,146 |
| 100 B | 46,593 |
| nginx log lines (188 B on average) | 30,947 |
| 300 B | 22,044 |
| 900 B | 8,016 |

Physical memory of the whole process during one burst, in KB, median of 3 (macOS `phys_footprint`, Linux RSS):

| | M4 Pro | i3-2100 |
|---|---:|---:|
| just started | 1,056 | 1,796 |
| queue full | 9,088 | 9,816 |
| after the queue drains | 2,080 | 2,736 |

In a 64 MB Docker container flooded with 40,000 tasks a second, Quicx with its default 8 MiB answered `ERROR 0x01` once full and never went past 11.7 MiB; Redis with its defaults has no limit and was killed by the kernel at 14.7 s with its whole queue. With the same limit Redis holds more tasks (a 100-byte item costs it about 103 bytes, a Quicx task 176), but its limit counts data only and the process went past it ([details](docs/report/scripts/redis/README.md)).

Tests: 155 unit checks (`test_apool` 50, `test_config` 45, `test_wire` 34, `test_admission` 26), 42 end-to-end checks against the running daemon and 26 checks of the C client, on macOS arm64 and Linux x86-64 and aarch64. Real runs found bugs the unit tests did not, and all are fixed: a frame split across two TCP reads closed the connection (now covered by `test_wire`); a queue filled with 16-byte tasks before any worker connected left no memory for workers to register (covered by the end-to-end checks); two daemons on one machine shared one CLI socket. Reading the code found a fourth: results for a producer that had disconnected could reach the next connection that reused its descriptor. Probing the protocol found three more, now covered by the end-to-end checks: a client sending one frame a byte at a time held up every other client (7.74 s for a HEARTBEAT), a worker that died mid-task lost its task without its producer ever hearing, and READY sent twice left a worker behind that took the next task to a closed socket.

## Research: learning what a task is worth

The next improvement of eviction is machine learning: Quicx learning what a task is worth instead of being told. In many systems the value of a task is known only after the work is done: the model found something on the frame, one customer's jobs produce useful results more often than another's, a check failed. Workers know it then. If a worker returns a score with DONE, the daemon can learn which tasks are worth keeping and give learned levels to tasks sent without one. The eviction rule stays the same and still never evicts without proven room. I am writing research papers on value-aware eviction with proven room and on learning task value in queues in general, not only for cameras.

[`docs/research/learned-value`](docs/research/learned-value) simulates the admission rule with ten ways of learning a level from worker scores (running means, recent means, exploration, Thompson sampling, logistic regression, reinforcement learning of the level) on four workloads, five seeds each:

| Workload | no values | best learned | knows the result in advance |
|---|---:|---:|---:|
| a robot with two cameras; disease comes in patches | 27.7 % | 66.7 % (logistic regression with probes) | 99.9 % |
| the same, the field changes halfway | 27.3 % | 67.2 % (logistic regression with probes) | 99.6 % |
| one server, ten customers whose tasks are useful at different rates | 36.4 % | 73.4 % (mean per customer) | 100 % |
| nothing predicts value | 27.7 % | about the same, 27-28 % | 100 % |

(Share of the valuable tasks that got done under overload.) Learning helps where value has a visible cause: who sent the task, its type, a streak of results. It needs exploration: learning without it did worse than not learning, because a sender that looks worthless gets evicted and never sends back a result that would correct the estimate. Learning the value and leaving the order to the rule beat reinforcement learning of the level itself (51.6 % on the robot). The best strategy keeps a few numbers per sender and does a few multiplications per task. The plan is `admission = learned` in the daemon, with a one-byte score in DONE, measured on the real daemon the way value-aware admission was.

## Using it from code

### From C: libquicx

`src/client/quicx_client.h` and `quicx_client.c` are the C client: two files, POSIX sockets only, no `malloc` (the `quicx_client` struct is yours, on the stack or in a static), so it builds the same for a small Linux board as for a server. `make libquicx` builds `build/libquicx.a`, or copy the two files into your project.

```c
#include "client/quicx_client.h"

/* producer */
quicx_client c;
quicx_connect(&c, "127.0.0.1", QUICX_DEFAULT_PORT);
uint32_t id;
int rc = quicx_submit(&c, 12, "frame", data, len, &id);   /* level 0-15 */
if (rc == QUICX_ERR_FULL) { /* the budget is full and nothing less valuable could go */ }
quicx_result r;
while (quicx_next_result(&c, &r, 0) == QUICX_OK)          /* 0: don't wait */
    printf("task %u %s %s\n", r.task_id, r.done ? "DONE" : "FAILED", r.reason);

/* worker, on its own connection */
quicx_client w;
quicx_connect(&w, "127.0.0.1", QUICX_DEFAULT_PORT);
quicx_task t;
while (quicx_next_task(&w, &t, -1) == QUICX_OK) {          /* -1: wait for ever */
    /* t.type, t.payload, t.payload_len */
    quicx_done(&w, t.id);                                    /* or quicx_failed(&w, t.id, "why") */
}
```

Every call returns `QUICX_OK` or a negative code (`QUICX_ERR_FULL`, `QUICX_ERR_TIMEOUT`, `QUICX_ERR_IO` ...; `quicx_strerror` names them). A timeout leaves the connection usable, and a frame cut by one is finished by the next call. `quicx_ping` and `quicx_get_stats` check on the daemon. `examples/c/` has a producer and a worker (`make examples`), `tests/client/test_client.c` has 26 checks against a real daemon (`make client-check`), and `demo/board/` is a whole robot program built on it.

### From Java

With the Java client, `dev.quicx:quicx-client` ([source](https://github.com/Quicx-Engine/Quicx-Java), Maven Central):

```java
// producer
try (QuicxClient client = new QuicxClient("localhost", 16381)) {
    int taskId = client.submit("send_email", "{\"to\":\"user@example.com\"}");
    client.submit("frame", "/cam/0/000124.jpg", 12);          // a value level, client and quicxd 2.1.0
    client.submit("stop", "", QuicxClient.CRITICAL_LEVEL);    // never evicted
}

// worker
new QuicxWorker("localhost", 16381)
    .handle("send_email", payload -> { /* do the work */ })
    .start();
```

`TaskResult.isEvicted()` tells a producer its task was evicted for a more valuable one. From other languages, speak QXP directly. Each QXP message is a 6-byte header (version 1, type, body length as a big-endian u32) and a body; a payload is at most 1,024 bytes unless the daemon was built with a larger `MAX_PAYLOAD`. A valued task from Python:

```python
import socket, struct

def frame(msg_type, body):
    return struct.pack(">BBI", 1, msg_type, len(body)) + body

s = socket.create_connection(("localhost", 16381))
f = s.makefile("rb")
kind, payload, level = b"frame", b"/cam/0/000123.jpg", 12
s.sendall(frame(0x0D, bytes([level, len(kind)]) + kind + payload))   # SUBMIT_VALUED
version, msg_type, length = struct.unpack(">BBI", f.read(6))
body = f.read(length)
if msg_type == 0x02:
    print("accepted, task", struct.unpack(">I", body[:4])[0])          # OK
```

| Message | Sent by | |
|---|---|---|
| `SUBMIT` 0x01 | producer | a new task: type length, type, payload |
| `SUBMIT_VALUED` 0x0D | producer | the same with a level byte first (0-15) |
| `OK` 0x02 | daemon | accepted, with the task id |
| `ERROR` 0x03 | daemon | refused: 0x01 queue full, 0x02 invalid message, 0x03 payload too big, 0x04 unknown type, 0x05 wrong version |
| `READY` 0x04 | worker | ready for a task |
| `TASK` 0x07 | daemon | a task for that worker |
| `DONE` 0x05, `FAILED` 0x06 | worker, daemon | the result, forwarded to the producer; only for the task the worker holds. FAILED `evicted` when admission made room, `worker lost` after four workers disconnected holding the task |
| `HEARTBEAT` 0x09, `PONG` 0x0A | client, daemon | keep-alive |
| `STATS` 0x0B, 0x0C | CLI, client | statistics, over the CLI's unix socket or TCP |

The layout of every body is in the [QXP documentation](https://quicx.dev/docs/binary-protocol).

## Configuration

Every key is optional. This is the default configuration, and it is what [`quicx.conf`](quicx.conf) contains:

```ini
[server]
port = 16381

[memory]
pool_size = 8M          # the whole budget (K, M or G)

[allocator]
admission     = value   # when full: refuse, oldest or value
reserve       = on      # keep the last free pages for sizes that have none
hardening     = on      # encoded free lists, double frees caught
purge         = on      # give the memory of empty pages back after a burst
fullest_first = off     # no gain on queue traffic
warm_pages    = auto    # empty pages kept before purging (1/8 of the pages)
reserve_pages = auto    # pages held back by the reserve (1/64 of the pages)
```

A misspelled key or a value that can't be used stops Quicx before it starts, with the file and line, for example `quicx.conf:14: purge must be on or off, not 'sometimes'`. `--port` on the command line overrides the file.

<a id="what-quicx-does-not-do"></a>
## When not to use Quicx

Quicx is made for one machine that is short of memory and whose tasks are not all worth the same. Some jobs are outside that by design, and for those another tool fits better:

- Several machines must share one queue. A daemon is one process on one machine, with no cluster, replication or failover; spreading work across daemons is up to the producers.
- Many consumers need the same message, or you need to read it again later. Each task goes to one worker, once. For fan-out use publish/subscribe (MQTT, NATS); for a log you can replay, Kafka or NATS JetStream.
- The work has a deadline in time, such as a motor control loop. Quicx decides what runs first and what is kept, but promises no time. Keep the RTOS for that.
- The data is large. A task carries at most 1,024 bytes and a bigger one is refused with `ERROR 0x03` (up to 16,320 with `make MAX_PAYLOAD=N`, a multiple of 16). Send a path or an id and keep the data elsewhere.
- There is no operating system. On a microcontroller, the RTOS's own queue is the one to use.
- The queue never fills and every task is worth the same. Then eviction never runs and what Quicx adds is the hard memory limit; if you don't need that, the queue you already run will do.

One daemon uses one core, also by design; for more, run one daemon per core.

### Not there yet: I am working on these

These keep Quicx from some jobs today. Each can be added without giving up the memory budget, and I am working on them:

- Keeping the queue over a restart. Nothing is persisted, so a restart or a crashed daemon empties the queue. The change: an optional journal on disk that the daemon replays when it starts, for the queues that need it.
- Retries and delayed tasks. A task whose worker disconnects is given again, but one a worker answers FAILED is not. The change: a task that FAILED goes back into the queue a set number of times, and a task can carry the time it should run.
- Access control. The daemon listens on every interface with no authentication and no encryption. The change: a `bind` setting, so it can listen on the machine only, and a shared key that a client sends when it connects. Until then, keep the port on the machine or on a private network behind a firewall.
- Windows. Quicx builds for Linux and macOS: it waits on sockets with epoll or kqueue and maps its budget with `mmap`. A Windows build needs the same from Windows (I/O completion ports and `VirtualAlloc`).
- Values for tasks sent without one. They all get level 8 today. The change: `admission = learned`, where the daemon learns a level from the workers' results ([research](#research-learning-what-a-task-is-worth)).

Until the journal is in, use a broker that writes to disk for work that must survive a restart, such as a payment, an order or an email that has to go out: RabbitMQ with durable queues, Redis Streams or beanstalkd.

## Building and tests

A C17 compiler and `make` are enough.

```sh
make            # the daemon and the unit tests
make test       # test_apool (50 checks), test_config (45), test_wire (34), test_admission (26)
make e2e        # 42 end-to-end checks against ./quicxd, needs python3
make client-check  # libquicx, the C client: 26 checks against ./quicxd
make examples   # the C producer and worker in examples/c
make bench      # bench_apool and bench_purge
make check-big  # a daemon for 8 KiB payloads, checked against the capacity formula
```

## Repository layout

```
src/                         the daemon, one folder per part; each header next to its .c
  main.c, platform.h           entry point (quicx start | stop | status | version), OS differences
  net/                         event loop (kqueue/epoll) and the server: sockets, frames, task blocks
  qxp/                         QXP, the wire protocol
  core/                        message handling, queue, dispatcher, workers, admission, stats
  alloc/                       apool, the allocator that keeps the memory budget
  config/                      quicx.conf parser and the allocator settings
  cli/                         the command line
  client/                      libquicx, the C client (not part of the daemon)
examples/c/                  a producer and a worker in C (make examples)
tests/client/                libquicx's checks against a running daemon (make client-check)
tests/unit/                  C unit tests (make test)
tests/e2e/                   end-to-end checks against a running daemon (make e2e, make check-big);
                             qwire.py is the Python QXP client they use
bench/                       allocator benchmarks (make bench)
bench/pmad/                  the allocator of 1.x, the baseline bench_apool compares against
build/                       test and benchmark binaries (make output, not committed)
docs/README.md               where every number comes from
docs/report/                 the technical report: LaTeX, scripts, raw results, diagrams
docs/report/scripts/         benchmarks: bench (C load generator), admission, several, redis
docs/report/results/         raw output of every run
docs/research/learned-value/ simulation of learned task values
docs/assets/                 images used in this README
demo/mujoco/                 three robots in MuJoCo, Quicx against RabbitMQ, and a burst of 200,000 tasks
demo/pool/                   the pool tests, the isolation test and the MuJoCo rack that draws them
demo/board/                  a rover's software in C on libquicx, with MuJoCo as its hardware
releases/vX.Y.Z/             make release output (not committed); published to Quicx-Engine/Quicx-Releases with SHA256SUMS
quicx.conf                   every setting, with its default value
CHANGELOG.md                 what changed between releases
```

## References

1. <a id="ref-1"></a>Jeff Bonwick. "The Slab Allocator: An Object-Caching Kernel Memory Allocator." USENIX Summer 1994 Technical Conference, Boston. [usenix.org](https://www.usenix.org/legacy/publications/library/proceedings/bos94/bonwick.html). Used for: pages that hold blocks of one size.
2. <a id="ref-2"></a>Emery D. Berger, Kathryn S. McKinley, Robert D. Blumofe and Paul R. Wilson. "Hoard: A Scalable Memory Allocator for Multithreaded Applications." ASPLOS-IX, 2000, pp. 117–128. [doi:10.1145/378993.379232](https://doi.org/10.1145/378993.379232). Tried: fullest page first.
3. <a id="ref-3"></a>Daan Leijen, Benjamin Zorn and Leonardo de Moura. "Mimalloc: Free List Sharding in Action." APLAS 2019, LNCS 11893, Springer. [doi:10.1007/978-3-030-34175-6_13](https://doi.org/10.1007/978-3-030-34175-6_13). Used for: a free list per page, encoded links, returning memory.
4. <a id="ref-4"></a>Jason Evans. "A Scalable Concurrent malloc(3) Implementation for FreeBSD." BSDCan 2006. [PDF](https://people.freebsd.org/~jasone/jemalloc/bsdcan2006/jemalloc.pdf). Used for: purging unused pages.
5. <a id="ref-5"></a>Martin Maas, David G. Andersen, Michael Isard, Mohammad Mahdi Javanmard, Kathryn S. McKinley and Colin Raffel. "Learning-based Memory Allocation for C++ Server Workloads." ASPLOS 2020, pp. 541–556. [doi:10.1145/3373376.3378525](https://doi.org/10.1145/3373376.3378525). Tried: pages by lifetime.
6. <a id="ref-6"></a>Mel Gorman. *Understanding the Linux Virtual Memory Manager.* Prentice Hall, 2004, chapter 2. Used for: keeping the last free pages in reserve.
7. <a id="ref-7"></a>Jonathan Corbet, Alessandro Rubini and Greg Kroah-Hartman. *Linux Device Drivers*, 3rd edition. O'Reilly, 2005, chapter 8. Used for: a memory pool set aside so work can continue.
8. <a id="ref-8"></a>memcached. "Release Notes for v1.4.11" (slab_reassign and slab_automove), 2012. [github.com/memcached](https://github.com/memcached/memcached/wiki/ReleaseNotes1411). Used for: moving pages between size classes.
9. <a id="ref-9"></a>Linux man-pages. madvise(2). [man7.org](https://man7.org/linux/man-pages/man2/madvise.2.html). `MADV_DONTNEED`.
10. <a id="ref-10"></a>Apple. XNU source, `bsd/sys/mman.h`. [github.com/apple-oss-distributions](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/mman.h). `MADV_FREE_REUSABLE`.
11. <a id="ref-11"></a>Simon Brown. The C4 model, notation and diagram review checklist. [c4model.com](https://c4model.com/diagrams/checklist). The rules the diagrams follow.
12. <a id="ref-12"></a>Nesime Tatbul, Uğur Çetintemel, Stan Zdonik, Mitch Cherniack and Michael Stonebraker. "Load Shedding in a Data Stream Manager." VLDB 2003. Prior art: dropping the least useful data under overload.
13. <a id="ref-13"></a>Pei Cao and Sandy Irani. "Cost-Aware WWW Proxy Caching Algorithms." USENIX Symposium on Internet Technologies and Systems, 1997. Prior art: GreedyDual-Size, eviction by value per byte.
14. <a id="ref-14"></a>US patent 5,721,833, "Push-out of low priority signals from switch buffers." Prior art: lower-priority cells pushed out of a full switch buffer.

## Licence

MIT, see [LICENSE](LICENSE). The diagrams use icons from [Lucide](https://lucide.dev) (ISC) and the fonts Archivo and JetBrains Mono (SIL Open Font License).
