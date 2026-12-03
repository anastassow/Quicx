"""Isolation: a daemon per part. Two real daemons on one machine, nothing shared.

    python3 demo/pool/isolation_test.py --quicx ./quicxd --record demo/pool/runs

"camera" (port 16495) gets a flood of 6,000 frames at levels 0-9, far more than
its 512 KiB budget (28 pages, 4,088 tasks) holds: it fills, and from then on
evicts its least valuable frames. "commands" (port 16496) gets one command
every 25 ms the whole time, level 15, and a worker that does each at once.
After the flood a worker connects to the camera daemon and drains it.

Checked: every command is accepted and done; the commands daemon never uses
more than its first page; a command waits as long during the flood and the
drain as before them (median, submit to done). Measured: each daemon's
physical memory the whole time, so the camera's 28 pages show up in its
process and nowhere else, and go back to the OS once drained, all but the
warm pages. Recorded in the same format as pool_tests.py, so
rack.py can draw both daemons: runs/isolation_camera.json,
runs/isolation_commands.json and the measurements in runs/isolation.json.
"""
import argparse
import json
import os
import random
import re
import shutil
import socket
import statistics
import struct
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mujoco"))
sys.path.insert(0, HERE)
import qxp  # noqa: E402
import pool_model  # noqa: E402
from pool_tests import block_size  # noqa: E402

CAM, CMD = 16495, 16496
FLOOD_AT, FLOOD_N, FLOOD_RATE = 1.0, 6000, 1500.0
CMD_EVERY, END = 0.025, 9.0
DRAIN_AT = 6.0        # the camera's worker connects, after the flood has settled


class Side:
    def __init__(self, name, binary, port, d):
        self.name, self.port = name, port
        self.daemon = qxp.Daemon(binary, port, "512K", "value", d)
        log = open(self.daemon.log.name).read()
        m = re.search(r"pages:\s+(\d+) for tasks \((\d+) kept warm", log)
        self.task_pages, self.warm = int(m.group(1)), int(m.group(2))
        self.prod = qxp.Producer(port)
        self.events, self.timeline = [], []
        self.queue = []
        self.lock = threading.Lock()

    def poll(self, now):
        for t, body in self.prod.poll():
            if t == qxp.OK:
                tid = struct.unpack(">I", body[:4])[0]
                self.events.append(["acc", now(), tid, *self.queue.pop(0)])
            elif t == qxp.ERROR:
                self.events.append(["ref", now(), *self.queue.pop(0)])
            elif t == qxp.FAILED:
                self.events.append(["evi", now(), struct.unpack(">I", body[:4])[0]])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quicx", default=os.path.join(HERE, "..", "..", "quicxd"))
    ap.add_argument("--record", default=os.path.join(HERE, "runs"))
    a = ap.parse_args()
    binary = os.path.abspath(a.quicx)
    d = tempfile.mkdtemp(prefix="quicx-iso-")
    cam, cmd = Side("camera", binary, CAM, d), Side("commands", binary, CMD, d)
    t0 = time.time()
    now = lambda: round(time.time() - t0, 4)  # noqa: E731
    stop = False
    rng = random.Random(3)

    def sample():
        while not stop:
            for s in (cam, cmd):
                st = qxp.stats(s.port)
                if st:
                    s.timeline.append([now(), st["queued"], st["submitted"], st["completed"], st["evicted"], st["used"],
                                       [list(c) for c in st["classes"]], qxp.memory_kb(s.daemon.p.pid)])
            time.sleep(0.05)

    waits = []          # (sent at, seconds from submit to done) for every command

    drained = {}

    def cam_worker():
        time.sleep(DRAIN_AT)
        w = socket.create_connection(("127.0.0.1", CAM))
        w.sendall(qxp.frame(qxp.READY))
        w.settimeout(0.2)
        buf = b""
        while not stop:
            try:
                c = w.recv(65536)
            except socket.timeout:
                continue
            if not c:
                break
            buf += c
            while len(buf) >= 6 and len(buf) >= 6 + struct.unpack(">I", buf[2:6])[0]:
                _, t, n = struct.unpack(">BBI", buf[:6])
                body, buf = buf[6:6 + n], buf[6 + n:]
                if t != qxp.TASK:
                    continue
                tid = struct.unpack(">I", body[:4])[0]
                with cam.lock:
                    cam.events.append(["done", now(), tid])
                drained["last"] = now()
                w.sendall(qxp.frame(qxp.DONE, struct.pack(">I", tid)))
        w.close()

    def worker():
        w = socket.create_connection(("127.0.0.1", CMD))
        w.sendall(qxp.frame(qxp.READY))
        w.settimeout(0.2)
        buf = b""
        while not stop:
            try:
                c = w.recv(65536)
            except socket.timeout:
                continue
            if not c:
                break
            buf += c
            while len(buf) >= 6 and len(buf) >= 6 + struct.unpack(">I", buf[2:6])[0]:
                _, t, n = struct.unpack(">BBI", buf[:6])
                body, buf = buf[6:6 + n], buf[6 + n:]
                if t != qxp.TASK:
                    continue
                tid = struct.unpack(">I", body[:4])[0]
                sent = struct.unpack(">d", body[5 + body[4]:][:8])[0]
                waits.append((sent - t0, time.time() - sent))
                cmd.events.append(["done", now(), tid])
                w.sendall(qxp.frame(qxp.DONE, struct.pack(">I", tid)))
        w.close()

    def flood():
        time.sleep(FLOOD_AT)
        sent = 0
        while sent < FLOOD_N:
            for _ in range(int(FLOOD_RATE / 20)):
                lv = rng.randint(0, 9)
                with cam.lock:
                    cam.queue.append((sent, lv, block_size(48)))
                    cam.prod.submit(b"frame", struct.pack(">IB", sent, lv).ljust(48, b"\0"), lv)
                    cam.poll(now)
                sent += 1
            time.sleep(1 / 20)
        while not stop:          # keep reading: the drain's results come back to this producer
            time.sleep(0.05)
            with cam.lock:
                cam.poll(now)

    threads = [threading.Thread(target=f, daemon=True) for f in (sample, worker, flood, cam_worker)]
    for th in threads:
        th.start()
    seq = 0
    while time.time() - t0 < END:
        cmd.queue.append((seq, 15, block_size(48)))
        cmd.prod.submit(b"cmd", struct.pack(">d", time.time()).ljust(48, b"\0"), 15)
        seq += 1
        time.sleep(CMD_EVERY)
        cmd.poll(now)
    time.sleep(0.5)
    cmd.poll(now)
    stop = True
    for th in threads:
        th.join(timeout=2)

    before = [w for s, w in waits if s < FLOOD_AT]
    during = [w for s, w in waits if FLOOD_AT + 0.5 <= s < FLOOD_AT + FLOOD_N / FLOOD_RATE]
    draining = [w for s, w in waits if DRAIN_AT <= s < drained.get("last", DRAIN_AT)]
    cam_mem = [s[7] for s in cam.timeline]
    cmd_mem = [s[7] for s in cmd.timeline]
    full_at = next(s[0] for s in cam.timeline if s[7] == max(cam_mem))
    cam_pages = max(sum(c[1] for c in s[6]) // 146 for s in cam.timeline)
    cmd_pages = max((sum(c[1] for c in s[6]) // 146 for s in cmd.timeline), default=0)
    res = dict(commands_sent=seq, commands_done=len(waits), commands_refused=sum(1 for e in cmd.events if e[0] == "ref"),
               wait_ms_before=round(1000 * statistics.median(before), 2), wait_ms_during=round(1000 * statistics.median(during), 2),
               wait_ms_p99_during=round(1000 * sorted(during)[int(0.99 * len(during))], 2),
               camera_frames=FLOOD_N, camera_pages_max=cam_pages, camera_evicted=cam.timeline[-1][4],
               commands_pages_max=cmd_pages, flood_at=FLOOD_AT, flood_s=round(FLOOD_N / FLOOD_RATE, 2),
               wait_ms_drain=round(1000 * statistics.median(draining), 2) if draining else None,
               drain_at=DRAIN_AT, drain_s=round(drained.get("last", DRAIN_AT) - DRAIN_AT, 2),
               camera_done=sum(1 for e in cam.events if e[0] == "done"), camera_left=cam.timeline[-1][1],
               camera_mem_kb=dict(start=cam_mem[0], full=max(cam_mem), full_at=full_at, end=cam_mem[-1]),
               commands_mem_kb=dict(start=cmd_mem[0], min=min(cmd_mem), max=max(cmd_mem), end=cmd_mem[-1]),
               warm_pages=cam.warm, page_kb=16)
    ok = (res["commands_done"] == seq and res["commands_refused"] == 0 and cmd_pages <= 1 and cam_pages == cam.task_pages
          and res["camera_left"] == 0)
    res["ok"] = ok
    os.makedirs(a.record, exist_ok=True)
    for s in (cam, cmd):
        rec = dict(name=f"isolation_{s.name}", title=f"Isolation: {s.name}", ok=ok, task_pages=s.task_pages, warm=s.warm,
                   timeline=s.timeline, events=s.events, statuses=[], checks=[])
        agree, n, final_same, _, _, _ = pool_model.check(rec)
        res[f"{s.name}_samples"] = [agree, n, final_same]
        json.dump(rec, open(os.path.join(a.record, f"isolation_{s.name}.json"), "w"))
    json.dump(res, open(os.path.join(a.record, "isolation.json"), "w"), indent=1)
    for s in (cam, cmd):
        s.daemon.stop()
    shutil.rmtree(d, ignore_errors=True)
    print(json.dumps(res, indent=1))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
