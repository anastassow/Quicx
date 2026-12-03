"""Tests of the Quicx memory pool, run against the real daemon and checked
through its stats command (the CLI socket `quicx status` reads).

    python3 demo/pool/pool_tests.py --quicx ./quicxd
    python3 demo/pool/pool_tests.py --quicx ./quicxd --record demo/pool/runs   # also keep what each test did

Each test starts its own daemon on a 512 KiB pool (28 pages of 16 KiB for
tasks), drives it over QXP at a steady pace, reads the stats 20 times a second,
and checks exact numbers: blocks and pages per size, tasks accepted, refused and
evicted, the order tasks reach a worker, and the process's memory. With
--record it writes one JSON per test (the stats over time, the events, the
`quicx status` output at its key moments, the checks) and the runner's own
output as a terminal recording, for pool_film.py and the video.

The stats report, per block size, how many blocks the pool holds and how many
are in use; pages per size follow (16 KiB / block size blocks a page). Which
block sits in which page is not reported.
"""
import argparse
import collections
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mujoco"))
import qxp  # noqa: E402

PAGE = 16384
HEADER = 64                    # each task's record in the pool, before its payload
PORT = 16495
POOL = "512K"


def block_size(payload):
    """the block a task of this payload takes: record + payload, rounded up to 16 B"""
    return -(-(HEADER + payload) // 16) * 16


def per_page(bs):
    return PAGE // bs


# ---------------------------------------------------------------- recording
class Cast:
    """the runner's own output, line by line, with the time each appeared"""

    def __init__(self):
        self.t0 = time.time()
        self.lines = []

    def print(self, text=""):
        print(text, flush=True)
        self.lines.append([round(time.time() - self.t0, 3), text])


class Pool:
    """one daemon, a producer, a worker when needed, and a stats sampler"""

    def __init__(self, binary, admission, extra=""):
        self.dir = tempfile.mkdtemp(prefix="quicx-pooltest-")
        self.binary = binary
        self.daemon = qxp.Daemon(binary, PORT, POOL, admission, self.dir, extra)
        self.prod = qxp.Producer(PORT)
        self.t0 = time.time()
        self.timeline, self.events, self.statuses = [], [], []
        self.ok_ids, self.err, self.failed_ids = [], 0, []
        self.pending = 0
        self.queue = collections.deque()      # submits waiting for their OK/ERROR: (seq, level, block)
        self._stop = False
        log = open(self.daemon.log.name).read()
        m = re.search(r"pages:\s+(\d+) for tasks \((\d+) kept warm, (\d+) reserved\)", log)
        self.task_pages, self.warm, self.reserved = (int(x) for x in m.groups())
        self.sampler = threading.Thread(target=self._sample, daemon=True)
        self.sampler.start()

    def now(self):
        return round(time.time() - self.t0, 3)

    def _sample(self):
        while not self._stop:
            st = qxp.stats(PORT)
            if st:
                self.timeline.append([self.now(), st["queued"], st["submitted"], st["completed"], st["evicted"],
                                      st["used"], [list(c) for c in st["classes"]], qxp.memory_kb(self.daemon.p.pid)])
            time.sleep(0.05)

    def stats(self):
        return qxp.stats(PORT)

    def status(self, label):
        """the real `quicx status` output, kept for the video"""
        out = subprocess.run([self.binary, "status", "--port", str(PORT)], capture_output=True, text=True).stdout
        self.statuses.append([self.now(), label, out])
        return out

    def event(self, kind, *args):
        """acc id seq level block | ref seq level block | evi id | done id"""
        self.events.append([kind, self.now(), *args])

    def poll(self):
        for t, body in self.prod.poll():
            if t == qxp.OK:
                tid = struct.unpack(">I", body[:4])[0]
                self.ok_ids.append(tid)
                self.pending -= 1
                self.event("acc", tid, *self.queue.popleft())
            elif t == qxp.ERROR:
                self.err += 1
                self.pending -= 1
                self.event("ref", *self.queue.popleft())
            elif t == qxp.FAILED:
                tid = struct.unpack(">I", body[:4])[0]
                self.failed_ids.append(tid)
                self.event("evi", tid)

    def submit(self, n, payload=48, level=None, rate=700.0, tag=b"t", start_seq=0):
        """n tasks at `rate` a second; each payload starts with its sequence number and level"""
        body_len = max(payload, 8)
        batch = max(1, int(rate / 20))
        sent = 0
        while sent < n:
            k = min(batch, n - sent)
            for j in range(k):
                seq = start_seq + sent + j
                lv = level(seq) if callable(level) else level
                data = struct.pack(">IB", seq, 255 if lv is None else lv).ljust(body_len, b"\0")
                self.prod.submit(tag, data, lv)
                self.pending += 1
                self.queue.append((seq, 255 if lv is None else lv, block_size(body_len)))
            sent += k
            time.sleep(k / rate)
            self.poll()
        self.settle()

    def settle(self, timeout=5.0):
        end = time.time() + timeout
        while self.pending > 0 and time.time() < end:
            time.sleep(0.01)
            self.poll()
        time.sleep(0.15)
        self.poll()

    def work(self, n, rate=600.0):
        """one worker takes n tasks, at most `rate` a second; returns (seq, level) in the order received"""
        s = socket.create_connection(("127.0.0.1", PORT))
        s.sendall(qxp.frame(qxp.READY))
        got, buf = [], b""
        s.settimeout(3.0)
        try:
            while len(got) < n:
                while len(buf) < 6 or len(buf) < 6 + struct.unpack(">I", buf[2:6])[0]:
                    c = s.recv(65536)
                    if not c:
                        return got
                    buf += c
                _, t, ln = struct.unpack(">BBI", buf[:6])
                body, buf = buf[6:6 + ln], buf[6 + ln:]
                if t != qxp.TASK:
                    continue
                tid = struct.unpack(">I", body[:4])[0]
                payload = body[5 + body[4]:]
                seq, lv = struct.unpack(">IB", payload[:5])
                got.append((seq, lv))
                self.event("done", tid)
                s.sendall(qxp.frame(qxp.DONE, struct.pack(">I", tid)))
                time.sleep(1.0 / rate)
        except socket.timeout:
            pass
        finally:
            s.close()
        self.poll()
        return got

    def classes(self):
        st = self.stats()
        return {bs: (tot, al) for bs, tot, al in st["classes"]}

    def pages_by_size(self):
        return {bs: tot // per_page(bs) for bs, (tot, _) in self.classes().items()}

    def close(self):
        self._stop = True
        self.sampler.join(timeout=1)
        try:
            self.prod.s.close()
        except OSError:
            pass
        self.daemon.stop()
        shutil.rmtree(self.dir, ignore_errors=True)


# ---------------------------------------------------------------- the tests
class Check:
    def __init__(self):
        self.items = []

    def eq(self, what, expected, actual, shown=None):
        self.items.append([what, str(expected), shown or str(actual), expected == actual])

    def true(self, what, cond, shown):
        self.items.append([what, "yes", str(shown), bool(cond)])

    @property
    def ok(self):
        return all(i[3] for i in self.items)


def t_size_classes(b, c):
    """three payload sizes go to three block sizes, each in its own pages"""
    p = Pool(b, "refuse")
    try:
        for payload, n in ((48, 300), (400, 70), (900, 32)):
            p.submit(n, payload=payload, level=5, rate=300)
        p.status("three sizes, each in its own pages")
        cl = p.classes()
        for payload, n in ((48, 300), (400, 70), (900, 32)):
            bs = block_size(payload)
            pages = math.ceil(n / per_page(bs))
            c.eq(f"{payload} B tasks use {bs} B blocks, {per_page(bs)} a page", (pages * per_page(bs), n), cl.get(bs))
        return p
    except Exception:
        p.close()
        raise


def t_capacity(b, c):
    """the pool takes exactly as many tasks as its pages hold, then refuses"""
    p = Pool(b, "refuse")
    try:
        cap = p.task_pages * per_page(112)
        p.submit(cap + 200, payload=48, level=5, rate=900)
        p.status("full: every page holds 146 tasks")
        st = p.stats()
        c.eq("tasks accepted", cap, len(p.ok_ids))
        c.eq("tasks refused when full", 200, p.err)
        c.eq("pages in use", p.task_pages, p.pages_by_size().get(112))
        c.eq("tasks evicted", 0, st["evicted"])
        return p
    except Exception:
        p.close()
        raise


def t_value_eviction(b, c):
    """full of level-2 tasks: 300 level-9 tasks evict the 300 oldest level-2 ones"""
    p = Pool(b, "value")
    try:
        cap = p.task_pages * per_page(112)
        p.submit(cap, payload=48, level=2, rate=900)
        first = list(p.ok_ids[:300])
        p.status("full of level-2 tasks")
        p.submit(300, payload=48, level=9, rate=200, start_seq=cap)
        p.status("300 level-9 tasks in, 300 level-2 tasks evicted")
        st = p.stats()
        c.eq("level-9 tasks accepted", 300, len(p.ok_ids) - cap)
        c.eq("tasks evicted (stats)", 300, st["evicted"])
        c.eq("the evicted are the 300 oldest", sorted(first), sorted(p.failed_ids),
             f"ids {min(p.failed_ids)}-{max(p.failed_ids)}, the first 300 accepted" if p.failed_ids else "none")
        c.eq("tasks waiting", cap, st["queued"])
        return p
    except Exception:
        p.close()
        raise


def t_never_up(b, c):
    """full of level-9 tasks: a level-3 task cannot evict any of them"""
    p = Pool(b, "value")
    try:
        cap = p.task_pages * per_page(112)
        p.submit(cap, payload=48, level=9, rate=900)
        p.submit(100, payload=48, level=3, rate=200, start_seq=cap)
        p.status("level-3 tasks refused: nothing waiting is worth less")
        c.eq("level-3 tasks refused", 100, p.err)
        c.eq("tasks evicted", 0, p.stats()["evicted"])
        return p
    except Exception:
        p.close()
        raise


def t_must_fit(b, c):
    """full of small tasks: a big task evicts nothing, since no single small block frees room for it"""
    p = Pool(b, "value")
    try:
        cap = p.task_pages * per_page(112)
        p.submit(cap, payload=48, level=2, rate=900)
        p.submit(20, payload=900, level=12, rate=40, start_seq=cap)
        p.status("big tasks refused: no freed block would hold them")
        c.eq("976 B tasks refused", 20, p.err)
        c.eq("tasks evicted", 0, p.stats()["evicted"])
        c.eq("small tasks still waiting", cap, p.stats()["queued"])
        return p
    except Exception:
        p.close()
        raise


def t_pages_move(b, c):
    """pages freed by small tasks are taken by big ones"""
    p = Pool(b, "refuse")
    try:
        cap = p.task_pages * per_page(112)
        p.submit(cap, payload=48, level=5, rate=900)
        p.status("every page holds 112 B blocks")
        p.work(cap, rate=1500)
        time.sleep(0.4)
        p.status("drained: the pages are free again")
        free_small = p.pages_by_size().get(112, 0)
        p.submit(300, payload=900, level=5, rate=150, start_seq=cap)
        p.status("the same pages now hold 976 B blocks")
        pages = p.pages_by_size()
        c.eq("pages of 112 B blocks after the drain", 0, free_small)
        c.eq("pages of 976 B blocks after 300 big tasks", math.ceil(300 / per_page(976)), pages.get(976))
        return p
    except Exception:
        p.close()
        raise


def t_order(b, c):
    """a worker gets the highest level first, the oldest first within a level"""
    p = Pool(b, "value")
    try:
        levels = [3, 9, 1, 15, 9, 3, 12, 1, 15, 6, 9, 3] * 10

        p.submit(len(levels), payload=48, level=lambda i: levels[i], rate=200)
        p.status("120 tasks at six levels, waiting")
        got = p.work(len(levels), rate=60)
        expected = sorted(((s, lv) for s, lv in enumerate(levels)), key=lambda x: (-x[1], x[0]))
        right = sum(a[0] == b[0] for a, b in zip(expected, got))
        c.eq("order received", [x[0] for x in expected], [x[0] for x in got],
             f"{right} of {len(levels)} in the expected place, levels {' '.join(str(lv) for _, lv in got[::20])} ...")
        p.order = got
        return p
    except Exception:
        p.close()
        raise


def t_memory_back(b, c):
    """a burst takes pages; once drained, their memory goes back to the OS, all but the warm reserve"""
    p = Pool(b, "refuse")
    try:
        time.sleep(0.5)
        idle = qxp.memory_kb(p.daemon.p.pid)
        cap = p.task_pages * per_page(112)
        p.submit(cap, payload=48, level=5, rate=1200)
        peak = qxp.memory_kb(p.daemon.p.pid)
        p.status("the burst: every page in use")
        p.work(cap, rate=2500)
        time.sleep(1.0)
        after = qxp.memory_kb(p.daemon.p.pid)
        p.status("drained: the pages are handed back")
        p.memory = dict(idle_kb=idle, peak_kb=peak, after_kb=after)
        c.true(f"memory rose with the burst ({idle} KB -> {peak} KB)", peak - idle > p.task_pages * 16 * 0.6, f"+{peak - idle} KB")
        c.true(f"and went back ({after} KB after), all but the {p.warm} warm pages",
               after - idle <= (p.warm + 4) * 16, f"+{after - idle} KB")
        c.eq("pages in use after the drain", 0, p.pages_by_size().get(112, 0))
        return p
    except Exception:
        p.close()
        raise


TESTS = [
    ("size_classes", "Each size gets its own pages", t_size_classes),
    ("capacity", "Exactly as many tasks as the pages hold", t_capacity),
    ("value_eviction", "Full: the least valuable task makes room", t_value_eviction),
    ("never_up", "Never evicts a more valuable task", t_never_up),
    ("must_fit", "Evicts only when the freed block fits", t_must_fit),
    ("pages_move", "Free pages move between sizes", t_pages_move),
    ("order", "Highest level first, oldest first", t_order),
    ("memory_back", "Memory goes back to the OS", t_memory_back),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quicx", default=os.path.join(HERE, "..", "..", "quicxd"))
    ap.add_argument("--record", help="folder for one JSON per test and the terminal recording")
    ap.add_argument("--only", help="comma-separated test names")
    args = ap.parse_args()
    binary = os.path.abspath(args.quicx)
    if qxp.port_open(PORT):
        sys.exit(f"port {PORT} is in use")
    if args.record:
        os.makedirs(args.record, exist_ok=True)
    cast = Cast()
    version = subprocess.run([binary, "version"], capture_output=True, text=True).stdout.strip()
    cast.print(f"$ python3 demo/pool/pool_tests.py --quicx {args.quicx}")
    cast.print(f"{version} · pool {POOL[:-1]} KiB · tasks in pages of 16 KiB · stats read over the CLI socket")
    cast.print()
    passed = 0
    t_all = time.time()
    only = set(args.only.split(",")) if args.only else None
    for name, title, fn in TESTS:
        if only and name not in only:
            continue
        c = Check()
        t0 = time.time()
        p = None
        err = None
        try:
            p = fn(binary, c)
        except Exception as e:      # a failed test is reported, not fatal to the run
            err = repr(e)
        dt = time.time() - t0
        ok = err is None and c.ok
        passed += ok
        cast.print(f"  {title:<46s} {'ok' if ok else 'FAILED':>6s}   {dt:5.1f} s")
        for what, exp, act, good in c.items:
            cast.print(f"      {'·' if good else 'x'} {what}: {act}" + ("" if good else f"  (expected {exp})"))
        if err:
            cast.print(f"      x {err}")
        if p is not None:
            if args.record:
                rec = dict(name=name, title=title, doc=fn.__doc__, ok=ok, seconds=round(dt, 2), pool=POOL,
                           task_pages=p.task_pages, warm=p.warm, admission=p.daemon.conf and open(p.daemon.conf).read(),
                           timeline=p.timeline, events=p.events, statuses=p.statuses, checks=c.items,
                           memory=getattr(p, "memory", None), order=getattr(p, "order", None))
                with open(os.path.join(args.record, f"{name}.json"), "w") as f:
                    json.dump(rec, f)
            p.close()
    n = sum(1 for t in TESTS if not only or t[0] in only)
    cast.print()
    cast.print(f"{passed} of {n} passed in {time.time() - t_all:.1f} s")
    if args.record:
        with open(os.path.join(args.record, "terminal.json"), "w") as f:
            json.dump(cast.lines, f)
    sys.exit(0 if passed == n else 1)


if __name__ == "__main__":
    main()
