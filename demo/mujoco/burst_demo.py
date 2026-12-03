"""Act 2: memory that grows for a burst and goes back after it.

Quicx gets a generous budget (64 MB): it may use up to that, and gives the
pages of empty memory back to the OS once the burst is drained (purge, madvise).
RabbitMQ gets an ordinary queue with no limit. Press B: both get the same burst
of tasks at the same time, the same number of workers drain both, and the chart
shows each whole process's memory (RSS) as the OS reports it.

    python3 burst_demo.py --quicx ./quicxd
    python3 burst_demo.py --quicx ./quicxd --burst 500000 --workers 8
"""
import argparse
import multiprocessing as mp
import os
import shutil
import socket
import struct
import sys
import threading
import time
import warnings
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import stage as rd   # find_quicx, clock, Recorder
import theme as T

PORT = 16491
POOL = "64M"
WARM = 64                # empty pages kept backed after a burst: 1 MB (default: 1/8 of the budget, 8 MB)
QUEUE = "quicx-burst"
W, H = 1920, 1080
WINDOW = 90.0            # seconds of history on the charts


# ---------------------------------------------------------------- workers (no model, as fast as they go)
def quicx_worker(port):
    import qxp
    s = socket.create_connection(("127.0.0.1", port))
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.sendall(qxp.frame(qxp.READY))
    buf = b""
    try:
        while True:
            c = s.recv(1 << 16)
            if not c:
                return
            buf += c
            out = b""
            while len(buf) >= 6:
                n = struct.unpack(">I", buf[2:6])[0]
                if len(buf) < 6 + n:
                    break
                if buf[1] == qxp.TASK:
                    out += qxp.frame(qxp.DONE, buf[6:10])
                buf = buf[6 + n:]
            if out:
                s.sendall(out)
    except OSError:
        pass


def rabbit_worker(url):
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    import pika
    p = pika.URLParameters(url)
    p.heartbeat = 0
    try:
        ch = pika.BlockingConnection(p).channel()
        ch.basic_qos(prefetch_count=200)
        ch.basic_consume(QUEUE, lambda ch, m, pr, b: ch.basic_ack(m.delivery_tag))
        ch.start_consuming()
    except Exception:
        pass


# ---------------------------------------------------------------- bursts (each in its own thread)
class Burst:
    def __init__(self, name):
        self.name = name
        self.running = False
        self.sent = 0
        self.rate = 0.0
        self.took = None

    def start(self, n, fn):
        if self.running:
            return
        self.running, self.sent, self.took = True, 0, None
        threading.Thread(target=self._run, args=(n, fn), daemon=True).start()

    def _run(self, n, fn):
        t0 = time.time()
        fn(n, self)
        self.took = time.time() - t0
        self.rate = n / self.took
        self.running = False


def quicx_burst(port):
    import qxp
    rec = qxp.record(0, 0, 0, 3, 0.0)
    msg = qxp.frame(qxp.SUBMIT_VALUED, bytes([5, 5]) + b"burst" + rec)

    def run(n, b):
        s = socket.create_connection(("127.0.0.1", port))
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        done = threading.Event()

        def reader():
            # counts the n OKs, then keeps reading the DONEs: a producer that
            # stops reading would make quicx wait on its full socket
            got, buf = 0, b""
            while True:
                try:
                    c = s.recv(1 << 20)
                except OSError:
                    break
                if not c:
                    break
                if got >= n:
                    continue
                buf += c
                while len(buf) >= 6:
                    k = struct.unpack(">I", buf[2:6])[0]
                    if len(buf) < 6 + k:
                        break
                    buf = buf[6 + k:]
                    got += 1
                if got >= n:
                    done.set()
            done.set()

        threading.Thread(target=reader, daemon=True).start()
        for i in range(0, n, 1000):
            k = min(1000, n - i)
            s.sendall(msg * k)
            b.sent = i + k
        done.wait()
        # stays open: quicx sends this producer a DONE for every task, and a
        # quicx before the SIGPIPE fix dies writing to a closed socket
        b.sock = s
    return run


def rabbit_burst(url):
    def run(n, b):
        warnings.filterwarnings("ignore", category=DeprecationWarning)
        import pika
        import qxp
        p = pika.URLParameters(url)
        p.heartbeat = 0
        conn = pika.BlockingConnection(p)
        ch = conn.channel()
        rec = qxp.record(0, 0, 0, 3, 0.0)
        props = pika.BasicProperties(priority=5, delivery_mode=1)
        for i in range(n):
            ch.basic_publish("", QUEUE, rec, props)
            if i % 1000 == 999:
                b.sent = i + 1
        ch.queue_declare(QUEUE, durable=True, passive=True)   # waits until every publish is in
        b.sent = n
        conn.close()
    return run


# ---------------------------------------------------------------- the app
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quicx")
    ap.add_argument("--rabbit-url", default="amqp://guest:guest@localhost:5672/%2F")
    ap.add_argument("--burst", type=int, default=200_000)
    ap.add_argument("--workers", type=int, default=4, help="workers per broker")
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--seconds", type=float, default=0)
    ap.add_argument("--script", default="", help='e.g. "5:b"')
    ap.add_argument("--screenshot")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--record", help="folder: write the dashboard video and the samples here")
    args = ap.parse_args()
    if args.headless:
        os.environ["SDL_VIDEODRIVER"] = "dummy"
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    import pika
    import pygame
    import brokers
    import qxp

    pygame.display.init()
    pygame.font.init()
    pygame.display.set_caption("Quicx: memory under a burst")
    pool_bytes = int(POOL[:-1]) << 20
    budget_pages = pool_bytes // 16384
    if args.fullscreen:
        window = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
    else:
        dw, dh = pygame.display.get_desktop_sizes()[0]
        k = min(1.0, (dw - 40) / W, (dh - 120) / H)
        window = pygame.display.set_mode((int(W * k), int(H * k)), pygame.RESIZABLE)
    screen = pygame.Surface((W, H))

    logdir = qxp.frames_dir()
    daemon = qxp.Daemon(rd.find_quicx(args.quicx), PORT, POOL, "value", logdir, f"warm_pages = {WARM}\n")
    p = pika.URLParameters(args.rabbit_url)
    p.heartbeat = 0
    try:
        conn = pika.BlockingConnection(p)
    except Exception:
        daemon.stop()
        sys.exit("cannot reach RabbitMQ: brew services start rabbitmq")
    version = conn._impl.server_properties.get("version", b"?")
    version = version.decode() if isinstance(version, bytes) else version
    ch = conn.channel()
    ch.queue_delete(QUEUE)
    ch.queue_declare(QUEUE, durable=True)
    rpid = brokers.RabbitBroker._broker_pid()

    # workers start once both bursts are in, so both brokers hold every task at
    # the peak (otherwise the faster publisher just builds a longer queue)
    ctx = mp.get_context("spawn")
    procs = []

    def start_workers():
        for _ in range(args.workers):
            procs.append(ctx.Process(target=quicx_worker, args=(PORT,), daemon=True))
            procs.append(ctx.Process(target=rabbit_worker, args=(args.rabbit_url,), daemon=True))
        for w in procs:
            w.start()

    def stop_workers():
        for w in procs:
            w.terminate()
        procs.clear()

    sides = [
        dict(name="Quicx", rule=f"pool_size = {POOL}  ·  purge on  ·  warm_pages = {WARM}",
             sub="Takes 16 KiB pages for the burst, up to its budget, and gives every empty page "
                 "back to the OS once it is drained.",
             col=T.ORANGE, burst=Burst("quicx"), fn=quicx_burst(PORT), pid=daemon.p.pid),
        dict(name=f"RabbitMQ {version}", rule="classic queue  ·  no length limit",
             sub="Holds the burst in the Erlang VM, whose memory stays high after the queue is empty.",
             col=T.OTHER, burst=Burst("rabbit"), fn=rabbit_burst(args.rabbit_url), pid=rpid),
    ]
    for s in sides:
        s.update(hist=deque(), queued=0, idle=None, peak=0.0, after=None, rss=0.0, drained_at=None, started=None,
                 drain_from=None, samples=[])
    rec = rd.Recorder(args.record) if args.record else None
    qstat = {}                    # the last `quicx status`: used bytes, pages per size class

    th = T.Theme(pygame)
    charts = [T.Chart(th, (24, 80, 1136, 620), "Memory of the whole process, as the OS reports it",
                      f"{qxp.MEMORY_MEASURE}, last 90 s", every=0.2),
              T.Chart(th, (24, 716, 1136, 340), "Tasks waiting", "last 90 s", every=0.2)]
    t0 = time.time()
    last = 0.0
    script = sorted((float(t), k.strip()) for t, k in (x.split(":") for x in args.script.split(",") if x))

    phase = ["idle"]          # idle -> sending -> draining -> idle

    def fire():
        if phase[0] != "idle":
            return
        phase[0] = "sending"
        for s in sides:
            s["peak"] = s["rss"]
            s["after"] = None
            s["drained_at"] = None
            s["started"] = time.time()
            s["burst"].start(args.burst, s["fn"])

    try:
        running = True
        while running:
            now = time.time()
            evs = pygame.event.get()
            while script and script[0][0] <= now - t0:
                evs.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.key.key_code(script.pop(0)[1])))
            for e in evs:
                if e.type == pygame.QUIT:
                    running = False
                elif e.type == pygame.KEYDOWN:
                    if e.key in (pygame.K_q, pygame.K_ESCAPE):
                        running = False
                    elif e.key == pygame.K_b:
                        fire()
                    elif e.key == pygame.K_f:
                        if window.get_flags() & pygame.FULLSCREEN:
                            window = pygame.display.set_mode((int(W * 0.8), int(H * 0.8)), pygame.RESIZABLE)
                        else:
                            window = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)

            if phase[0] == "sending" and not any(s["burst"].running for s in sides):
                phase[0] = "draining"
                for s in sides:
                    s["drain_from"] = now
                start_workers()
            if phase[0] == "draining" and all(s["drained_at"] for s in sides):
                stop_workers()
                phase[0] = "idle"

            if now - last > 0.2:
                last = now
                st = qxp.stats(PORT)
                sides[0]["queued"] = st["queued"] if st else sides[0]["queued"]
                if st:
                    qstat = st
                try:
                    sides[1]["queued"] = ch.queue_declare(QUEUE, durable=True, passive=True).method.message_count
                except Exception:
                    pass
                for s in sides:
                    s["rss"] = brokers.mem_kb(s["pid"]) / 1024
                    if s["idle"] is None and now - t0 > 1.5:
                        s["idle"] = s["rss"]
                    s["peak"] = max(s["peak"], s["rss"])
                    used = qstat.get("used", 0) / (1 << 20) if s is sides[0] else None
                    s["hist"].append((now - t0, s["rss"], s["queued"], used))
                    s["samples"].append((round(now - t0, 2), round(s["rss"], 2), s["queued"],
                                         None if used is None else round(used, 3)))
                    while s["hist"] and now - t0 - s["hist"][0][0] > WINDOW:
                        s["hist"].popleft()
                    if phase[0] == "draining" and s["queued"] == 0 and s["drained_at"] is None:
                        s["drained_at"] = now
                    if s["drained_at"] and now - s["drained_at"] > 5 and s["after"] is None:
                        s["after"] = s["rss"]

            # ---------------------------------------------------- draw
            pg = pygame
            screen.fill(T.BG)
            lr = th.logo_at(screen, (24, 18), 40)
            x = lr.right + 18
            pg.draw.line(screen, T.LINE_STRONG, (x, 22), (x, 58))
            x += 18
            th.pill(screen, "act 2", (x, 22))
            th.display(screen, f"Memory under a burst  ·  Quicx against RabbitMQ {version}", "d28", T.TEXT,
                       (x + 62, 16))
            th.text(screen, f"Both get the same {args.burst:,} tasks at once; then {args.workers} workers drain each. "
                            f"Memory is each whole process, as the OS reports it ({qxp.MEMORY_MEASURE}).",
                    "b14", T.MUTED, (x, 48))
            th.text(screen, rd.clock(now - t0), "mm22", T.TEXT, (W - 24, 14), "topright")
            th.caps(screen, {"idle": "press B", "sending": "sending the burst",
                             "draining": "workers draining"}[phase[0]], T.MUTED, (W - 104, 22), "topright")
            th.caps(screen, "B burst   F full screen   Q quit", T.DIM, (W - 24, 52), "topright", font="l11")

            tnow = now - t0
            # memory chart
            cht = charts[0]
            surf = cht.begin(now)
            if surf is not None:
                top = max(50.0, max((s["peak"] for s in sides), default=50) * 1.15, pool_bytes / (1 << 20) * 1.1)
                step = 50 if top > 200 else 25 if top > 80 else 10
                v = 0
                while v <= top:
                    cht.hline(surf, v / top, f"{v} MB")
                    v += step
                # Quicx's budget: it never takes more for tasks
                yb = cht.Y(pool_bytes / (1 << 20) / top)
                for xx in range(0, surf.get_width(), 16 * cht.SS):
                    pg.draw.line(surf, T.ORANGE_DEEP, (xx, yb), (xx + 8 * cht.SS, yb), cht.SS)
                cht.label(f"Quicx budget {POOL[:-1]} MB: never more for tasks", "l12", T.ORANGE_BRIGHT,
                         (12 * cht.SS, yb - 4 * cht.SS), "bottomleft")
                for s in sides:
                    pts = [(cht.X(1 - (tnow - t) / WINDOW), cht.Y(min(r, top) / top)) for t, r, _, _ in s["hist"]]
                    pts = [q for q in pts if q[0] >= 0]
                    cht.line(surf, pts, s["col"], 3)
                    if pts:
                        cht.label(f"{s['name'].split()[0]} {s['rss']:.1f} MB", "mm13", s["col"],
                                 (pts[-1][0] - 12, pts[-1][1] - 8))
                # what the tasks themselves hold, from quicx status
                pts = [(cht.X(1 - (tnow - t) / WINDOW), cht.Y(min(u, top) / top))
                       for t, _, _, u in sides[0]["hist"] if u is not None]
                pts = [q for q in pts if q[0] >= 0]
                for k in range(0, len(pts) - 1, 2):
                    pg.draw.line(surf, T.ORANGE_BRIGHT, pts[k], pts[k + 1], 2 * cht.SS)
                if pts:
                    cht.label(f"tasks in Quicx (quicx status) {qstat.get('used', 0) / (1 << 20):.1f} MB", "m12",
                             T.ORANGE_BRIGHT, (pts[-1][0] - 12, pts[-1][1] + 22 * cht.SS))
                cht.end(surf)

            # tasks waiting
            cht = charts[1]
            surf = cht.begin(now)
            if surf is not None:
                qtop = max(1000, args.burst)
                for v in (0, qtop // 2, qtop):
                    cht.hline(surf, v / qtop, f"{v // 1000}k")
                for s in sides:
                    pts = [(cht.X(1 - (tnow - t) / WINDOW), cht.Y(min(q, qtop) / qtop)) for t, _, q, _ in s["hist"]]
                    cht.line(surf, [q for q in pts if q[0] >= 0], s["col"], 3)
                cht.end(surf)
            for c in charts:
                c.draw(screen)

            # one card per queue
            for i, s in enumerate(sides):
                r = pg.Rect(1176, 80 + i * 496, 720, 480)
                th.panel(screen, r)
                pg.draw.rect(screen, s["col"], (r.x, r.y, 3, r.h))
                x0, y0 = r.x + 22, r.y
                pg.draw.rect(screen, s["col"], (x0, y0 + 24, 12, 12), border_radius=2)
                th.display(screen, s["name"], "d34", T.TEXT, (x0 + 22, y0 + 12))
                th.text(screen, s["rule"], "m12", s["col"] if i == 0 else T.BODY, (x0, y0 + 54))
                th.text(screen, s["sub"], "b13", T.MUTED, (x0, y0 + 73))
                rows = [("idle", s["idle"]), ("peak in the burst", s["peak"] if s["started"] else None),
                        ("5 s after it is empty", s["after"])]
                for k, (lab, val) in enumerate(rows):
                    cx = x0 + k * 228
                    th.caps(screen, lab, T.MUTED, (cx, y0 + 104), font="l11")
                    th.text(screen, "–" if val is None else f"{val:.1f} MB", "d44",
                            s["col"] if i == 0 else T.TEXT, (cx, y0 + 117))
                if s["after"] is not None and s["peak"] > s["idle"] + 1:
                    back = (s["peak"] - s["after"]) / (s["peak"] - s["idle"]) * 100
                    th.text(screen, f"{max(0.0, back):.0f}% of the burst's memory given back 5 s after the queue "
                                    "emptied", "b14", T.BODY, (x0, y0 + 168))
                b = s["burst"]
                th.caps(screen, "tasks waiting", T.MUTED, (x0, y0 + 196), font="l11")
                th.text(screen, f"{s['queued']:,}", "d34", T.TEXT, (x0, y0 + 209))
                if b.running:
                    msg = f"sending {b.sent:,} / {args.burst:,}"
                elif b.took:
                    msg = f"{args.burst:,} sent in {b.took:.1f} s ({b.rate:,.0f}/s through a Python client)"
                else:
                    msg = "press B to send the burst"
                th.text(screen, msg, "m12", T.BODY, (x0 + 200, y0 + 210))
                if s["drained_at"] and s.get("drain_from"):
                    th.text(screen, f"{args.workers} workers drained it in {s['drained_at'] - s['drain_from']:.1f} s",
                            "m12", T.BODY, (x0 + 200, y0 + 230))
                elif phase[0] == "sending" and not b.running:
                    th.text(screen, "waiting for the other queue's burst, then the workers start", "m12", T.DIM,
                            (x0 + 200, y0 + 230))

                gy = y0 + 266
                pg.draw.line(screen, T.LINE, (x0, gy - 12), (r.right - 22, gy - 12))
                if i == 0:
                    # the budget, page by page, from quicx status
                    cl = qstat.get("classes") or []
                    held = sum(-(-tot // max(1, 16384 // bs)) for bs, tot, _ in cl)
                    live = sum(al for _, _, al in cl)
                    th.caps(screen, "the budget, page by page", T.MUTED, (x0, gy), font="l11")
                    th.text(screen, f"{held:,} of {budget_pages:,} pages hold {live:,} tasks, "
                                    f"{qstat.get('used', 0) / (1 << 20):.1f} MB  (quicx status)", "m12", T.BODY,
                            (x0 + 196, gy - 1))
                    cols, cell = 128, 4
                    for k in range(budget_pages):
                        cx = x0 + (k % cols) * (cell + 1)
                        cy = gy + 22 + (k // cols) * (cell + 1)
                        pg.draw.rect(screen, T.ORANGE if k < held else T.BG3, (cx, cy, cell, cell))
                    th.wrap(screen, "One square per 16 KiB page of the budget. Orange pages hold tasks; a page that "
                                    "empties goes back to the OS.", "b13", T.MUTED,
                            (x0, gy + 22 + (budget_pages // cols) * (cell + 1) + 8), 676)
                else:
                    th.caps(screen, "no budget", T.MUTED, (x0, gy), font="l11")
                    th.wrap(screen, "RabbitMQ has no fixed memory for a queue. It grows with the burst, up to the "
                                    "broker's memory high watermark, a share of the whole machine's RAM, and then "
                                    "it blocks every publisher.", "b14", T.BODY, (x0, gy + 22), 676)

            if rec:
                n = rec.due(now)
                if n:
                    rec.frame(pygame, screen, n)
            th.fit(window, screen, W, H)
            pygame.display.flip()
            pygame.time.Clock().tick(30)
            if args.seconds and now - t0 > args.seconds:
                running = False
        if args.screenshot:
            pygame.image.save(screen, args.screenshot)
        for s in sides:
            print(f"{s['name']:16s} idle {s['idle']}  peak {s['peak']:.1f}  after {s['after']}  "
                  f"send {s['burst'].took}  drain {None if not s['drained_at'] else round(s['drained_at'] - s['drain_from'], 1)}")
        if rec:
            import platform
            rec.close(dict(act="burst", burst=args.burst, workers=args.workers, pool=POOL, warm_pages=WARM,
                           memory=qxp.MEMORY_MEASURE, machine=platform.platform(), sides=[
                               dict(name=s["name"], idle=s["idle"], peak=round(s["peak"], 2), after=s["after"],
                                    send_s=s["burst"].took,
                                    drain_s=None if not s["drained_at"] else round(s["drained_at"] - s["drain_from"], 2),
                                    drained_at=None if not s["drained_at"] else round(s["drained_at"] - t0, 2),
                                    samples=s["samples"]) for s in sides]))
    finally:
        stop_workers()
        daemon.stop()
        try:
            ch.queue_delete(QUEUE)
            conn.close()
        except Exception:
            pass
        shutil.rmtree(logdir, ignore_errors=True)
        pygame.quit()


if __name__ == "__main__":
    main()
