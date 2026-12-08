# Changelog

## 2.2.0 (2026-12-09)

A C client, delivery that survives a worker crash, and a daemon that never waits on one client. Release binaries: 35,184 bytes on Linux arm64 and 37,240 on Linux x86-64 (2.1.0: 36,616 and 37,664), 52,014 and 89,184 on macOS x86-64 and arm64 (2.1.0: 47,559 and 88,816). Each still needs only libc and pthreads.

### New

- libquicx, the C client: `src/client/quicx_client.h` and `quicx_client.c`, about 600 lines, POSIX sockets only and no `malloc` (the caller owns the `quicx_client`, on the stack or in a static), so it builds the same for a small Linux board as for a server. A producer calls `quicx_submit` with a level 0-15 and reads results with `quicx_next_result`; a worker calls `quicx_next_task`, then `quicx_done` or `quicx_failed`. `quicx_ping` and `quicx_get_stats` check on the daemon. Results that arrive while a submit waits for its OK are kept in 32 slots, and a frame cut off by a timeout is finished by the next call. `make libquicx` builds `build/libquicx.a`, `make client-check` runs 26 checks against a real daemon, `make examples` builds the producer and worker in `examples/c/`.
- Delivery is at-least-once. A worker holds its task's block until it answers DONE or FAILED for that id; if it disconnects first, the task goes back to the front of its level for the next worker. After four lost workers the producer gets `FAILED` with the reason `worker lost` instead of waiting for ever. `Worker` is still 32 bytes (the task pointer replaced the producer fd and the idle flag), so the capacity numbers do not change.
- `demo/board/`: a rover's software in C on libquicx, with MuJoCo as the hardware (physics, two driven wheels, two ray-cast cameras) and two daemons: one for camera frames (320 KiB) and one for drive commands (256 KiB). With `admission = value` it crossed the 35 m field in 70.6 s and found all 21 sick plants; one detector crashed holding a frame and the frame went to the other; the slowest drive command took 5.4 ms and the motor watchdog never fired. `demo/mujoco/` and `demo/pool/` hold the MuJoCo robots, the pool tests and the isolation test that the README links to.
- Release builds include `SHA256SUMS`, published with the binaries.

### Fixed

- The daemon never waits on one client. It used to read a frame piece by piece and wait up to 1 s for each missing piece, inside the only event loop: a client that sent a frame slowly held up everyone (measured: 7.74 s for another client's HEARTBEAT). It now reads a frame as far as it has arrived and goes on with the other clients. Each connection keeps its half-read frame in a 96-byte slot of a fixed table, 1,024 slots and 96 KiB outside the memory budget; `Connection` stays 16 bytes, so the same 8 MiB still holds 46,593 tasks of 100 B. The payload is still read straight into the task's block, which is taken as soon as the level and type are in. A frame cut off by a disconnect is dropped with its block. Throughput on the closed-loop benchmark is unchanged: 77.6 to 78.4k tasks/s before and 74.4 to 79.6k after on the Mac, 12.0 to 12.8k before and 12.3 to 12.7k after on the Linux server (an Intel i3-2100).
- Writes no longer wait either: a client that stops reading its replies is disconnected, and the others are not slowed down (worst HEARTBEAT 0.2 ms in the test).
- `READY` twice on one connection is one worker. Before, the second Worker stayed behind when the connection closed and took the next task to a closed socket.
- `DONE` and `FAILED` are accepted only for the task the worker holds; anything else gets `ERROR 0x02` and changes nothing.
- The daemon ignores `SIGPIPE`, so a client that disconnects while the daemon writes to it cannot kill it.

### Changed

- At most `MAX_CONNECTIONS` (1024) connections at once, CLI included; one more is closed as it connects.
- The source tree is organised by part: `src/net`, `src/qxp`, `src/core`, `src/alloc`, `src/config`, `src/cli` and now `src/client`, with every header next to its `.c` file and included by its folder (`#include "alloc/apool.h"`, one `-Isrc`). Unit tests are in `tests/unit`, the end-to-end checks and `qwire.py` in `tests/e2e`, the allocator benchmarks and PMAD in `bench/`. The daemon still builds to `./quicxd`; test and benchmark binaries go to `build/`. `dispacher.c` and `try_dispach` are spelled `dispatcher.c` and `try_dispatch`.
- End-to-end checks: 42, up from 27 (slow sender, half frame then close, many frames in one write, many frames then the producer stops sending, READY twice, worker lost, DONE for another id, a producer that never reads). With the 155 unit checks and the 26 client checks they pass on macOS arm64 and on Linux x86-64 and aarch64.

## 2.1.0 (2026-11-10)

- `make MAX_PAYLOAD=N` builds a daemon for payloads above 1,024 bytes (a multiple of 16, up to 16,320). The page record now keeps the size class in 16 bits, since such a build has more than 255 sizes; `make check-big` checks an 8 KiB build against the capacity formula.
- Value-aware admission: `MSG_SUBMIT_VALUED` (0x0D) carries a level 0-15, the queue keeps one FIFO per level and dispatches the highest first, and `[allocator] admission = refuse | oldest | value` (default `value`) decides what happens when the budget is full. A task is evicted only when `apool_free_makes_room` proves its memory fits the new one; its producer gets `FAILED` with the reason `evicted`. Level 15 is never evicted. `test_admission` adds 26 checks.
- `quicx status` shows evicted tasks; the stats header is 81 bytes.
- A disconnecting producer is forgotten: results for its queued and running tasks are no longer sent to a later connection that reuses the descriptor.
- Each port has its own CLI socket and pid file (`/tmp/quicx-<port>.sock`, `.pid`); `status` and `stop` take `--port`.
- Reads and writes that hit `EAGAIN` on a non-blocking socket now wait with `poll()` (up to 1 s) instead of dropping the connection; found when a frame arrived split across two TCP reads.
- Benchmarks: `docs/report/scripts/admission`, `docs/report/scripts/several` (several daemons, pinned per core), `docs/report/scripts/redis`; research in `docs/research/learned-value`.

## 2.0.0

The allocator that manages the budget is new. Up to 1.0.4 it was PMAD, which divided the memory between block sizes by fixed percentages before any task arrived. apool hands out 16 KiB pages to the sizes that actually show up and takes them back when they empty. Also new: QXP as the protocol's name, a strict config parser (`quicx.conf`, file and line on every error), a control pool for connections and workers, stripped release binaries of 32 to 72 KB, and the Java client 2.0.0 on Maven Central.

### 2.0.0 compared with 1.0.4

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/results-dark.png">
  <img src="docs/assets/results-light.png" alt="v2.0.0 fits 46,593 tasks of 100 B in 8 MiB where v1.0.4 fits 655, and after a burst holds 2,080 KB instead of 9,200 KB on macOS and 2,736 KB instead of 9,928 KB on Linux." width="100%">
</picture>

PMAD, the allocator in 1.0.4, split the budget between block sizes by fixed percentages at startup. Whatever share a size didn't use stayed unused, so the number of tasks that fit depended on how well the traffic matched the split. Both versions were measured with the same scripts on the same two machines.

Tasks that fit in 8 MiB (same on both machines):

| Payload | 1.0.4 | 2.0.0 | |
|---|---:|---:|---:|
| 100 B | 655 | 46,593 | 71× |
| 900 B | 180 | 8,016 | 45× |
| 40 B | 1,310 | 73,146 | 56× |
| 300 B | 262 | 22,044 | 84× |
| nginx log lines | 1,433 | 30,947 | 22× |

Physical memory of the daemon in KB. 1.0.4 wrote a header into every block when it started, so it held the whole pool from the first second:

| | 1.0.4, M4 Pro | 2.0.0, M4 Pro | 1.0.4, i3 | 2.0.0, i3 |
|---|---:|---:|---:|---:|
| just started | 9,200 | 1,056 | 9,928 | 1,796 |
| queue full | 9,200 | 9,088 | 9,928 | 9,816 |
| after the queue drains | 9,200 | 2,080 | 9,928 | 2,736 |

Throughput and latency stayed where they were; the differences are smaller than the spread between runs of the same version:

| | 1.0.4, M4 Pro | 2.0.0, M4 Pro | 1.0.4, i3 | 2.0.0, i3 |
|---|---:|---:|---:|---:|
| throughput (tasks/s) | 82,400 | 81,900 | 19,000 | 19,000 |
| latency p50 | 47 µs | 49 µs | 128 µs | 123 µs |
| latency p99 | 111 µs | 98 µs | 162 µs | 198 µs |

PMAD on its own is still the faster allocator (13.3 ns per task on the M4 Pro, against 14.8 ns for apool). A task's round trip through the daemon takes tens of microseconds, so the difference doesn't show up there.

The end-to-end tests found a bug in 1.0.4. A 16-byte task shares a block size with a connection in PMAD, and a 32-byte task shares one with a worker. If the queue fills up with such tasks before any worker has connected, the next worker can't get memory to register, and the queue stays full until the daemon is restarted. 1.0.4 fails 4 of the 27 end-to-end checks because of this, on both machines. 2.0.0 passes all 27, since connections and workers now have a pool of their own.
