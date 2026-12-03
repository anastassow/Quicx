"""What every act shares: the two queues and their workers, the bookkeeping of
where each frame went, the dashboard's cards, log and memory chart, and the
main loop with recording.

An act supplies the machine (a MuJoCo scene and its controller), the frames it
makes, what a result means, and the parts of the dashboard that are its own.

    bench = Bench(args, unit="frame", flag="sick", detector="leaf", model_ms=125)
    fid = bench.submit(meta, level)          # meta: anything with .level and .flag
    bench.poll(now, on_done)                 # on_done(side, fid, meta, score, t_sub, t_done)
"""
import json
import math
import multiprocessing as mp
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import theme as T   # noqa: E402

W, H = 1920, 1080
KEEP_META = 20000        # what the producer remembers about frames it sent, newest first
PORT_VALUE, PORT_REFUSE = 16481, 16482


def clock(seconds):
    return f"{int(seconds // 60):02d}:{int(seconds % 60):02d}"


def find_quicx(arg):
    for c in [arg, shutil.which("quicx"), os.path.join(HERE, "..", "..", "quicxd")]:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return os.path.abspath(c)
    sys.exit("quicx not found: pass --quicx PATH, install it (curl -fsSL https://quicx.dev/install.sh | sh) "
             "or run `make` in the repository root")


def capacity(pool, block=112):
    """tasks that fit, by the formula in the Quicx README (checked against the daemon)"""
    size = int(pool[:-1]) * {"K": 1024, "M": 1 << 20}[pool[-1]]
    pages = size // 16384 - 3
    pages -= -(-pages // 512)            # one page of page records per 512
    return (pages - pages // 64) * (16384 // block)


def common_args(ap, seconds_default=0):
    ap.add_argument("--quicx", help="path to the quicx binary (default: PATH, then ../../quicxd)")
    ap.add_argument("--against", choices=["rabbitmq", "refuse"], default="rabbitmq",
                    help="RabbitMQ, or quicx with admission = refuse (needs nothing else installed)")
    ap.add_argument("--rabbit-url", default="amqp://guest:guest@localhost:5672/%2F")
    ap.add_argument("--overflow", choices=["drop-head", "reject-publish"], default="drop-head",
                    help="RabbitMQ's overflow behaviour (drop-head is its default)")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--render-scale", type=float, default=1.0, help="render the 3D view smaller on slow machines")
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--seconds", type=float, default=seconds_default, help="quit after this long")
    ap.add_argument("--screenshot", help="save the last frame here")
    ap.add_argument("--script", default="", help='timed key presses, e.g. "25:s,40:s"')
    ap.add_argument("--record", help="folder: write the dashboard video, the state log and the numbers here")
    ap.add_argument("--headless", action="store_true", help="no window (tests, recordings)")


# ---------------------------------------------------------------- one queue's side
class Side:
    def __init__(self, key, broker, title, rule, blurb, verb, accent, is_quicx):
        self.key, self.broker = key, broker
        self.title, self.rule, self.blurb, self.verb, self.accent = title, rule, blurb, verb, accent
        self.is_quicx = is_quicx         # its counters come from `quicx status`
        self.accepted = self.taken = 0
        self.analysed = self.analysed_flag = 0
        self.dropped = self.dropped_flag = 0
        self.refused = self.refused_flag = 0
        self.stats = {}
        self.waiting = {}               # frame id -> (level, flag): accepted, not yet taken or lost
        self.taken_ids = {}             # frame id -> time, for a take that beats its OK
        self.recent_lost = deque(maxlen=21)
        self.window = []                # (level, flag, refused) lost since the last log line
        self.stop_note = None           # (text, ok, time)

    @property
    def short(self):
        return "Quicx" if self.key == 0 else self.title.split()[0]

    def lose(self, level, flag, refused):
        self.recent_lost.append((level, flag))
        self.window.append((level, flag, refused))

    @property
    def lost(self):
        return self.dropped + self.refused

    @property
    def lost_flag(self):
        return self.dropped_flag + self.refused_flag


def make_sides(args, pool, capacity_, frames_dir, unit="frame"):
    import brokers
    binary = find_quicx(args.quicx)
    sides = []
    try:
        q = brokers.QuicxBroker(binary, PORT_VALUE, pool, "value", frames_dir)
        sides.append(Side(0, q, "Quicx", f"admission = value  ·  {pool[:-1]} KB budget",
                          f"When full, evicts the least valuable waiting {unit}, and only when "
                          f"the allocator proves its block fits the new one.", "evicted", T.ORANGE, True))
        if args.against == "rabbitmq":
            r = brokers.RabbitBroker(args.rabbit_url, capacity_, args.overflow)
            if args.overflow == "drop-head":
                blurb, verb = ("When full, drops the message at the head, which in a priority queue "
                               "is the most valuable one waiting."), "dropped from the head"
            else:
                blurb, verb = "When full, refuses the new message, whatever its priority.", "refused"
            sides.append(Side(1, r, f"RabbitMQ {r.version}",
                              f"x-max-priority 15  ·  x-max-length {capacity_}  ·  {args.overflow}",
                              blurb, verb, T.OTHER, False))
        else:
            p = brokers.QuicxBroker(binary, PORT_REFUSE, pool, "refuse", frames_dir)
            sides.append(Side(1, p, "Plain queue", f"admission = refuse  ·  {pool[:-1]} KB budget",
                              f"When full, refuses new {unit}s whatever their value, "
                              "like Redis with noeviction.", "refused", T.OTHER, True))
    except Exception:
        for s in sides:
            s.broker.close()
        raise
    return sides


# ---------------------------------------------------------------- the bench
class Bench:
    """Both queues, their workers, and the bookkeeping: every frame's fate, the
    live counters, memory history and the log."""

    def __init__(self, args, pool, unit="frame", flag="sick", detector="leaf", model_ms=125, link=False):
        import qxp
        import worker
        self.qxp, self.args = qxp, args
        self.unit, self.flag_word = unit, flag
        self.pool = pool
        self.capacity = capacity(pool)
        self.model_ms = model_ms
        self.dir = qxp.frames_dir()
        self.sides = make_sides(args, pool, self.capacity, self.dir, unit)
        ctx = mp.get_context("spawn")
        self.results = ctx.Queue()
        self.link = ctx.Event() if link else None
        if self.link is not None:
            self.link.set()
        self.workers = [ctx.Process(target=worker.main,
                                    args=(s.broker.worker_args(), self.dir, s.key, model_ms, self.results,
                                          detector, self.link),
                                    daemon=True) for s in self.sides]
        for w in self.workers:
            w.start()
        self.frames = {}                 # frame id -> meta (has .level, .flag, .t)
        self.holders = {}                # frame id -> queues that may still hand it to a worker
        self.next_fid = 1
        self.submitted = self.flag_submitted = 0
        self.cap_times = deque()
        self.t0 = time.time()
        self.last_stats = self.last_hist = self.last_log = 0.0
        self.hist = []                   # (t, [MB per side], [flag % per side], extra)
        self.log = deque(maxlen=7)       # (t, side or None, text, colour)
        self.on_command = None           # act callback: (side, kind, t_sub, t_done)

    # ------------------------------------------------------------
    def note(self, side, text, color):
        self.log.append((time.time() - self.t0, side, text, color))

    def new_fid(self):
        fid = self.next_fid
        self.next_fid += 1
        return fid

    def save(self, fid, img):
        """one file per frame, written whole before a worker can see it, and
        removed once neither queue can hand the frame to a worker any more"""
        import numpy as np
        path = os.path.join(self.dir, f"{fid}.npy")
        np.save(path + ".tmp.npy", img)
        os.replace(path + ".tmp.npy", path)

    def release(self, fid):
        n = self.holders.get(fid)
        if n is None:
            return
        if n > 1:
            self.holders[fid] = n - 1
            return
        del self.holders[fid]
        try:
            os.remove(os.path.join(self.dir, f"{fid}.npy"))
        except OSError:
            pass

    def submit(self, fid, cam, meta, now):
        """send one frame (already saved) to both queues at meta.level"""
        self.frames[fid] = meta
        self.holders[fid] = len(self.sides)
        if len(self.frames) > KEEP_META:
            for k in list(self.frames)[:KEEP_META // 4]:
                del self.frames[k]
        self.submitted += 1
        self.flag_submitted += bool(meta.flag)
        self.cap_times.append(now)
        while self.cap_times and now - self.cap_times[0] > 5:
            self.cap_times.popleft()
        rec = self.qxp.record(fid, 0, cam, self.qxp.KIND_FRAME, now)
        for s in self.sides:
            s.broker.submit(b"frame", rec, meta.level)

    def command(self, kind, word):
        rec = self.qxp.record(0, 0, 0, kind, time.time())
        for s in self.sides:
            s.broker.submit(word.lower().encode(), rec, 15)
        self.note(None, f"{word} sent to both queues at level 15", T.TEXT)

    def rate_in(self, now):
        el = now - self.t0
        return len(self.cap_times) / 5.0 if el > 5 else len(self.cap_times) / max(el, 1e-3)

    # ------------------------------------------------------------
    def poll(self, now, on_done):
        qxp = self.qxp
        for s in self.sides:
            for ev, rec in s.broker.events():
                fid, _, _, kind, t_sub = qxp.parse_record(rec)
                if kind != qxp.KIND_FRAME:
                    if ev == "accepted":
                        continue
                    word = {qxp.KIND_STOP: "STOP", qxp.KIND_GO: "GO"}.get(kind, "command")
                    why = "refused: the queue is full" if ev == "refused" else "dropped from the head of the full queue"
                    s.stop_note = (f"{word} {why}", False, now)
                    self.note(s.key, f"{word} {why}", T.RED)
                    continue
                if ev != "accepted":
                    self.release(fid)
                meta = self.frames.get(fid)
                if meta is None:
                    continue
                if ev == "accepted":
                    s.accepted += 1
                    if s.taken_ids.pop(fid, None) is None:
                        s.waiting[fid] = (meta.level, meta.flag)
                elif ev == "refused":
                    s.refused += 1
                    s.refused_flag += bool(meta.flag)
                    s.lose(meta.level, meta.flag, True)
                else:
                    s.waiting.pop(fid, None)
                    s.dropped += 1
                    s.dropped_flag += bool(meta.flag)
                    s.lose(meta.level, meta.flag, False)

        while True:
            try:
                msg = self.results.get_nowait()
            except Exception:
                break
            if msg[0] == "take":
                _, tag, fid, _t = msg
                s = self.sides[tag]
                s.taken += 1
                if s.waiting.pop(fid, None) is None and fid:
                    s.taken_ids[fid] = now
                continue
            _, tag, fid, kind, score, t_sub, t_done = msg
            s = self.sides[tag]
            if kind == qxp.KIND_FRAME:
                self.release(fid)
            if kind != qxp.KIND_FRAME:
                if self.on_command:
                    self.on_command(s, kind, t_sub, t_done, now)
                continue
            meta = self.frames.get(fid)
            if meta is None:
                continue
            s.analysed += 1
            s.analysed_flag += bool(meta.flag)
            on_done(s, fid, meta, score, t_sub, t_done)

        for s in self.sides:                     # a take whose OK never came (refused meanwhile)
            for fid in [f for f, t in s.taken_ids.items() if now - t > 5]:
                del s.taken_ids[fid]

        if now - self.last_stats > 0.25:
            self.last_stats = now
            for s in self.sides:
                try:
                    s.stats = s.broker.stats()
                except Exception:
                    pass
        if now - self.last_hist > 0.25:
            self.last_hist = now
            self.hist.append((now - self.t0,
                              [s.stats.get("mem_kb", -1) / 1024 for s in self.sides],
                              [self.flag_pct(s) for s in self.sides],
                              [s.stats.get("queued", 0) for s in self.sides]))
        if now - self.last_log > 3.0:
            self.last_log = now
            self.log_losses()

    def log_losses(self):
        for s in self.sides:
            if not s.window:
                continue
            n = len(s.window)
            fl = sum(1 for _, f, _ in s.window if f)
            lv = [lv for lv, _, _ in s.window]
            ref = sum(1 for _, _, r in s.window if r)
            u = self.unit + ("s" if n != 1 else "")
            if s.verb == "dropped from the head":
                what = f"dropped {n} {u} from the head"
            elif ref == 0:
                what = f"evicted {n} {u}"
            elif ref == n:
                what = f"refused {n} {u}"
            else:
                what = f"evicted {n - ref} and refused {ref} {u}"
            rng = f"level {lv[0]}" if min(lv) == max(lv) else f"levels {min(lv)} to {max(lv)}"
            self.note(s.key, f"{what}: {fl} {self.flag_word}, {rng}", T.RED if fl else T.DIM)
            s.window = []

    def flag_pct(self, s):
        return 100.0 * s.analysed_flag / max(1, self.flag_submitted)

    def waiting(self, s):
        return len(s.waiting) + max(0, s.taken - s.analysed)

    def summary(self, s):
        st = s.stats
        return dict(title=s.title, rule=s.rule, analysed=s.analysed, analysed_flag=s.analysed_flag,
                    dropped=s.dropped, dropped_flag=s.dropped_flag, refused=s.refused, refused_flag=s.refused_flag,
                    accepted=s.accepted, flag_pct=round(self.flag_pct(s), 2),
                    mem_mb=round(st.get("mem_kb", -1) / 1024, 2), evicted=st.get("evicted"),
                    stats={k: v for k, v in st.items() if k != "classes"})

    def close(self):
        for w in self.workers:
            w.terminate()
        for s in self.sides:
            s.broker.close()
        shutil.rmtree(self.dir, ignore_errors=True)


# ---------------------------------------------------------------- dashboard parts
class Parts:
    """Drawing shared by the acts: header, log, the queue card and its pieces,
    and the memory chart."""

    def __init__(self, pygame, bench):
        self.pg, self.b = pygame, bench
        self.t = T.Theme(pygame)

    # ------------------------------------------------------------
    def header(self, surf, title, subtitle, now, state, keys):
        t, pg = self.t, self.pg
        lr = t.logo_at(surf, (24, 18), 40)
        x = lr.right + 18
        pg.draw.line(surf, T.LINE_STRONG, (x, 22), (x, 58))
        x += 18
        t.pill(surf, "live", (x, 22))
        t.display(surf, title, "d28", T.TEXT, (x + 56, 16))
        t.text(surf, subtitle, "b14", T.MUTED, (x, 48))
        t.text(surf, clock(now - self.b.t0), "mm22", T.TEXT, (W - 24, 14), "topright")
        t.caps(surf, state, T.MUTED, (W - 104, 22), "topright")
        t.caps(surf, keys, T.DIM, (W - 24, 52), "topright", font="l11")

    def logbox(self, surf, rect, now, width=560):
        pg, t, b = self.pg, self.t, self.b
        box = pg.Rect(0, 0, width, 34 + 22 * b.log.maxlen)
        box.bottomright = (rect.right - 16, rect.bottom - 16)
        t.glass(surf, box, 225)
        t.caps(surf, "what is happening", T.MUTED, (box.x + 14, box.y + 11))
        y = box.y + 32
        el = now - b.t0
        for tm, side, text, color in b.log:
            age = el - tm
            alpha = 255 if age < 6 else max(110, int(255 - (age - 6) * 12))
            t.text(surf, clock(tm), "m12", T.DIM, (box.x + 14, y), alpha=alpha)
            x = box.x + 66
            if side is not None:
                s = b.sides[side]
                pg.draw.rect(surf, s.accent, (x, y + 4, 8, 8), border_radius=1)
                x += 14
                r = t.text(surf, s.short, "bm14", T.TEXT, (x, y - 1), alpha=alpha)
                x = r.right + 8
            t.text(surf, text, "b14", color, (x, y - 1), alpha=alpha)
            y += 22
        return box

    # ------------------------------------------------------------ the card
    def card(self, surf, s, rect, now, widget, kpis, rows, pill=None):
        """one queue: name and rule, the act's own widget, what the queue holds,
        four numbers, where the frames went, live counters.
        widget(surf, s, rect, now); kpis [(label, value)]; rows [(label, total, analysed, waiting, lost, lost_flag)]"""
        pg, t = self.pg, self.t
        rect = pg.Rect(rect)
        t.panel(surf, rect)
        pg.draw.rect(surf, s.accent, (rect.x, rect.y, 3, rect.h))
        x0, y0 = rect.x + 22, rect.y
        pg.draw.rect(surf, s.accent, (x0, y0 + 24, 12, 12), border_radius=2)
        t.display(surf, s.title, "d34", T.TEXT, (x0 + 22, y0 + 12))
        t.text(surf, s.rule, "m12", s.accent if s.key == 0 else T.BODY, (x0, y0 + 54))
        t.text(surf, s.blurb, "b13", T.MUTED, (x0, y0 + 73))
        if s.stop_note and now - s.stop_note[2] < 10:
            txt, ok, _ = s.stop_note
            t.pill(surf, txt, (rect.right - 20, y0 + 20), s.accent if ok else T.RED,
                   T.ON_ORANGE, "topright", "l12", (10, 5))
        elif pill:
            t.pill(surf, pill, (rect.right - 20, y0 + 20), T.ORANGE, T.ON_ORANGE, "topright", "l12", (10, 5))

        widget(surf, s, pg.Rect(x0, y0 + 100, 300, 172), now)
        self.memory(surf, s, pg.Rect(x0 + 312, y0 + 100, 366, 172))

        for k, (lab, val) in enumerate(kpis):
            cx = x0 + k * 172
            t.caps(surf, lab, T.MUTED, (cx, y0 + 284), font="l11")
            t.text(surf, val, "d44", s.accent if s.key == 0 else T.TEXT, (cx, y0 + 296))

        cols_x = [x0 + 380, x0 + 480, x0 + 580]
        for cx, (name, col) in zip(cols_x, [("analysed", s.accent), ("waiting", T.LINE_STRONG), ("lost", T.RED)]):
            pg.draw.rect(surf, col, (cx, y0 + 349, 7, 7), border_radius=1)
            t.caps(surf, name, T.MUTED, (cx + 12, y0 + 345), font="l11")
        for k, (label, total, an, wt, lost, lost_flag) in enumerate(rows):
            parts = [(an, s.accent), (wt, T.LINE_STRONG)]
            parts += [(lost - lost_flag, T.DIM), (lost_flag, T.RED)] if lost_flag is not None else [(lost, T.RED)]
            self.fate(surf, x0, y0 + 364 + 22 * k, cols_x, label, total, parts, [an, wt, lost])

        self.counters(surf, s, x0, y0 + 428, rect.right - 20)

    def fate(self, surf, x, y, cols_x, label, total, parts, values):
        pg, t = self.pg, self.t
        t.caps(surf, label, T.MUTED, (x, y + 1), font="l11")
        bar = pg.Rect(x + 96, y + 4, 260, 8)
        pg.draw.rect(surf, T.WELL, bar, border_radius=2)
        bx = bar.x
        tot = max(1, total)
        for v, col in parts:
            w = bar.w * v / tot
            if w >= 1:
                pg.draw.rect(surf, col, (bx, bar.y, math.ceil(w), bar.h))
            bx += w
        for cx, v in zip(cols_x, values):
            t.text(surf, f"{v:,}", "mm13", T.TEXT, (cx + 12, y))

    def counters(self, surf, s, x0, y, right):
        pg, t, b = self.pg, self.t, self.b
        st = s.stats
        rss = st.get("mem_kb", -1)
        mem = f"{rss / 1024:.1f} MB" if rss > 0 else "–"
        cap = b.capacity
        if s.is_quicx:
            used, usable = st.get("used", 0), st.get("usable", 0)
            items = [("queued", f"{st.get('queued', 0)}/{cap}"), ("submitted", f"{st.get('submitted', 0):,}"),
                     ("completed", f"{st.get('completed', 0):,}"), ("evicted", f"{st.get('evicted', 0):,}"),
                     ("worker", "busy" if st.get("busy", 0) else "idle"),
                     ("task memory", f"{used / 1024:.1f}/{usable / 1024:.0f} KiB"), ("process", mem)]
            caption = "live from quicx status"
        else:
            items = [("queued", f"{st.get('queued', 0)}/{cap}"), ("published", f"{s.accepted:,}"),
                     ("delivered", f"{s.taken:,}"), ("dropped", f"{s.dropped:,}"), ("refused", f"{s.refused:,}"),
                     ("limit", f"{cap} msgs"), ("process", mem)]
            caption = "queue length from RabbitMQ, the rest counted by the demo"
        cr = t.caps(surf, caption, T.DIM, (x0, y - 19), font="l11")
        pg.draw.line(surf, T.LINE, (cr.right + 10, cr.centery), (right, cr.centery))
        cw = (right - x0) / len(items)
        for k, (lab, val) in enumerate(items):
            t.caps(surf, lab, T.MUTED, (x0 + k * cw, y), font="l11")
            t.text(surf, val, "mm13", T.TEXT, (x0 + k * cw, y + 15))

    def memory(self, surf, s, m):
        """what the queue holds right now, one cell per waiting frame, coloured by
        its value level and sorted by it; a dot marks a flagged frame. Below, the
        last frames it lost, newest on the right."""
        pg, t, b = self.pg, self.t, self.b
        t.panel(surf, m, T.WELL)
        cols, cell, gap = 21, 13, 2
        pitch = cell + gap
        gx, gy = m.x + 16, m.y + 32
        cap = b.capacity
        if s.is_quicx:
            cl = s.stats.get("classes") or []
            used = sum(a for _, _, a in cl)
            total = sum(n for _, n, _ in cl) or cap
            title, detail = "task memory", f"{used}/{total} blocks of 112 B"
        else:
            title, detail = "messages waiting", f"{s.stats.get('queued', 0)}/{cap}, by priority"
        t.caps(surf, title, T.MUTED, (m.x + 12, m.y + 10), font="l11")
        t.text(surf, detail, "m11", T.BODY, (m.right - 14, m.y + 9), "topright")
        items = sorted(s.waiting.values(), key=lambda v: -v[0])
        for k in range(min(cap, cols * 7)):
            r = pg.Rect(gx + (k % cols) * pitch, gy + (k // cols) * pitch, cell, cell)
            if k < len(items):
                lv, flag = items[k]
                pg.draw.rect(surf, T.level_color(lv), r, border_radius=2)
                if flag:
                    pg.draw.aacircle(surf, T.WHITE, r.center, 2.2)
            else:
                pg.draw.rect(surf, T.BG3, r, 1, border_radius=2)
        ly = gy + 7 * pitch + 6
        t.caps(surf, "last lost, newest right", T.DIM, (m.x + 12, ly), font="l11")
        lost = list(s.recent_lost)
        rx = gx + (cols - len(lost)) * pitch
        for k, (lv, flag) in enumerate(lost):
            r = pg.Rect(rx + k * pitch, ly + 15, cell, cell)
            pg.draw.rect(surf, T.level_color(lv), r, border_radius=2)
            if flag:
                pg.draw.rect(surf, T.RED, r.inflate(2, 2), 2, border_radius=3)
        lx = m.right - 16 - 16 * 5
        for k in range(16):
            pg.draw.rect(surf, T.level_color(k), (lx + k * 5, ly + 4, 5, 6))
        t.caps(surf, "level 0", T.DIM, (lx - 6, ly), "topright", font="l11")
        t.caps(surf, "15", T.DIM, (lx + 84, ly), font="l11")

    # ------------------------------------------------------------ charts
    def memory_chart(self, ch, now):
        b = self.b
        s = ch.begin(now)
        if s is None:
            return
        hist = b.hist
        t1 = max(30.0, hist[-1][0] if hist else 30.0)
        lo, hi = 0.5, 1024.0

        def ly(mb):
            return math.log10(max(lo, min(hi, mb)) / lo) / math.log10(hi / lo)
        for mb in (1, 10, 100, 1000):
            ch.hline(s, ly(mb), f"{mb} MB" if mb < 1000 else "1 GB")
        ends = []
        for i, sd in enumerate(b.sides):
            pts = [(ch.X(h[0] / t1), ch.Y(ly(h[1][i]))) for h in hist if h[1][i] > 0]
            ch.line(s, pts, sd.accent)
            if pts:
                v = hist[-1][1][i]
                ends.append((f"{v:.1f} MB" if v < 100 else f"{v:.0f} MB", sd.accent, pts[-1]))
        ch.end_labels(ends)
        self.time_axis(ch, t1)
        ch.end(s)

    def pct_chart(self, ch, now, series=None):
        """a cumulative share per side, 0-100 %: series(h) -> [pct per side], default the flag share"""
        b = self.b
        s = ch.begin(now)
        if s is None:
            return
        hist = b.hist
        t1 = max(30.0, hist[-1][0] if hist else 30.0)
        get = series or (lambda h: h[2])
        for v in (0, 50, 100):
            ch.hline(s, v / 100, f"{v}%")
        ends = []
        for i, sd in enumerate(b.sides):
            pts = [(ch.X(h[0] / t1), ch.Y(get(h)[i] / 100)) for h in hist]
            ch.line(s, pts, sd.accent)
            if pts:
                ends.append((f"{get(hist[-1])[i]:.0f}%", sd.accent, pts[-1]))
        ch.end_labels(ends)
        self.time_axis(ch, t1)
        ch.end(s)

    def time_axis(self, ch, t1):
        ch.labels.append(("0", "m11", T.DIM, (ch.plot.x, ch.plot.bottom + 4), "topleft"))
        ch.labels.append((f"{t1:.0f} s", "m11", T.DIM, (ch.plot.right, ch.plot.bottom + 4), "topright"))


# ---------------------------------------------------------------- recording
class Recorder:
    """Writes what a run shows, for the film and the video: the dashboard as an
    H.264 file in real time (a frame every 1/30 s of wall time), the MuJoCo state
    at the same rate, and at the end the run's numbers as JSON."""

    FPS = 30

    def __init__(self, folder, size=(W, H)):
        os.makedirs(folder, exist_ok=True)
        if platform.system() == "Darwin":       # a recording is real time: the Mac must not sleep under it
            subprocess.Popen(["caffeinate", "-dims", "-w", str(os.getpid())])
        self.folder = folder
        self.size = size
        self.next = None
        self.frames = 0
        self.states = []
        # software x264: the hardware encoder stops when the display sleeps
        enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-threads", "3"]
        self.ff = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
             "-s", f"{size[0]}x{size[1]}", "-r", str(self.FPS), "-i", "-", *enc, "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", os.path.join(folder, "dashboard.mp4")],
            stdin=subprocess.PIPE)

    def due(self, now):
        """how many video frames are due now (0, 1, or more after a slow frame)"""
        if self.next is None:
            self.next = now
        n = 0
        while now >= self.next:
            n += 1
            self.next += 1.0 / self.FPS
        return n

    def frame(self, pygame, surf, n):
        buf = pygame.image.tobytes(surf, "RGB")
        for _ in range(n):
            self.ff.stdin.write(buf)
            self.frames += 1

    def state(self, row):
        self.states.append(row)

    def close(self, summary):
        try:
            self.ff.stdin.close()
            self.ff.wait(timeout=60)
        except Exception:
            pass
        if self.states:
            import numpy as np
            keys = self.states[0].keys()
            np.savez_compressed(os.path.join(self.folder, "states.npz"),
                                **{k: np.array([r[k] for r in self.states]) for k in keys})
        summary["video_frames"] = self.frames
        with open(os.path.join(self.folder, "summary.json"), "w") as f:
            json.dump(summary, f, indent=1, default=float)


def median(v):
    return statistics.median(v) if v else None


# ---------------------------------------------------------------- the loop
def run(app_factory, args, caption):
    """open the window, run the act until Q or --seconds, record if asked;
    app_factory(pygame) -> app with step(now, dt), poll(now), draw(screen, now),
    key(pygame_key) -> bool handled, state() -> dict or None, summary() -> dict, close()"""
    if args.headless:
        os.environ["SDL_VIDEODRIVER"] = "dummy"
        if platform.system() == "Linux":
            os.environ.setdefault("MUJOCO_GL", "egl")
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    import pygame

    pygame.display.init()
    pygame.font.init()
    pygame.display.set_caption(caption)

    def windowed():
        dw, dh = pygame.display.get_desktop_sizes()[0]
        k = min(1.0, (dw - 40) / W, (dh - 120) / H)
        return pygame.display.set_mode((int(W * k), int(H * k)), pygame.RESIZABLE)

    window = pygame.display.set_mode((0, 0), pygame.FULLSCREEN) if args.fullscreen else windowed()
    screen = pygame.Surface((W, H))
    app = app_factory(pygame)
    rec = Recorder(args.record) if args.record else None
    clock_ = pygame.time.Clock()
    t0 = app.bench.t0
    last = time.time()
    script = sorted((float(t), k.strip()) for t, k in (p.split(":") for p in args.script.split(",") if p))
    fps = []
    try:
        running = True
        while running:
            events = pygame.event.get()
            el = time.time() - t0
            while script and script[0][0] <= el:
                events.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.key.key_code(script.pop(0)[1])))
            for e in events:
                if e.type == pygame.QUIT:
                    running = False
                elif e.type == pygame.KEYDOWN:
                    if e.key in (pygame.K_q, pygame.K_ESCAPE):
                        running = False
                    elif e.key == pygame.K_f:
                        if window.get_flags() & pygame.FULLSCREEN:
                            window = windowed()
                        else:
                            window = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
                    else:
                        app.key(e.key)
            now = time.time()
            dt, last = min(now - last, 0.1), now
            app.step(now, dt)
            app.poll(now)
            app.draw(screen, now)
            if rec:
                n = rec.due(now)
                if n:
                    rec.frame(pygame, screen, n)
                    st = app.state()
                    if st is not None:
                        for _ in range(n):
                            rec.state(st)
            app.parts.t.fit(window, screen, W, H)
            pygame.display.flip()
            clock_.tick(60)
            fps.append(clock_.get_fps())
            if args.seconds and now - t0 > args.seconds:
                running = False
        if args.screenshot:
            pygame.image.save(screen, args.screenshot)
        summary = app.summary()
        summary["frames_on_disk"] = len(app.bench.holders)      # still waiting in a queue at the end
        summary["fps"] = round(statistics.median(fps[30:]) if len(fps) > 40 else 0, 1)
        summary["seconds"] = round(time.time() - t0, 2)
        summary["machine"] = platform.platform()
        print(json.dumps({k: v for k, v in summary.items() if k not in ("hist", "events", "series")},
                         indent=1, default=float))
        if rec:
            rec.close(summary)
    finally:
        app.close()
        pygame.quit()
