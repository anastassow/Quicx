#!/usr/bin/env python3
"""
make_assets.py — the README's banner and results chart, in Quicx branding.

    python3 docs/assets/make_assets.py         (writes docs/assets/*.svg)
    docs/assets/export.sh                       (SVG -> PNG at 2x, needs rsvg-convert)

Uses the drawing code and palettes of docs/report/scripts/make_diagrams.py,
so the README, the diagrams and the website share one look. Every number in
the chart is from docs/report/results (see the report, tables 9 and 12).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "report", "scripts"))
from make_diagrams import Canvas, DARK, LIGHT  # noqa: E402

# measured, docs/report/results/{mac,server}/capacity_*.txt (medians of 3 runs)
CAPACITY_100B = {"v1.0.4": 655, "v2.0.0": 46593}          # identical on both machines
MEMORY_AFTER_BURST_KB = {                                   # after the last burst drains
    "Apple M4 Pro, macOS": {"v1.0.4": 9200, "v2.0.0": 2080},
    "Intel i3-2100, Linux": {"v1.0.4": 9928, "v2.0.0": 2736},
}


def bar(c, x, y, w, h, color):
    """a bar anchored at its left edge, rounded at the data end"""
    r = min(4, w / 2, h / 2)
    c.items.append(
        f'<path d="M{x},{y} H{x + w - r} Q{x + w},{y} {x + w},{y + r} V{y + h - r} '
        f'Q{x + w},{y + h} {x + w - r},{y + h} H{x} Z" fill="{c.c(color)}"/>')


def banner(pal):
    c = Canvas(pal, 1600, 420)
    c.logo(80, 82, 64)
    c.text(80, 238, "The task queue with a hard memory limit.", size=46, weight=700, color="text")
    c.text(80, 290, "One process, one thread, one fixed budget that is never exceeded.", size=23, color="body")
    c.text(80, 324, "v2 fits 71 times more tasks in the same 8 MiB.", size=23, color="body")
    c.text(80, 372, "v2.0.0  ·  C17  ·  macOS and Linux  ·  MIT", size=17, mono=True, color="muted")

    # the allocator's pages, as in the diagrams: in use (finer grid = smaller blocks), warm, cold
    kinds = ["u6", "u6", "u3", "u6", "hl", "w", "u6", "u3",
             "u3", "w", "u6", "u6", "u3", "c", "u6", "w",
             "u6", "u3", "c", "u6", "c", "c", "w", "c",
             "c", "u6", "c", "c", "c", "c", "c", "c"]
    s, g, x0, y0 = 46, 10, 1080, 96
    for i, k in enumerate(kinds):
        x, y = x0 + (i % 8) * (s + g), y0 + (i // 8) * (s + g)
        if k.startswith("u"):
            c.page(x, y, s, "used", grid=int(k[1]))
        elif k == "hl":
            c.page(x, y, s, "used", grid=3, hl=True)
        elif k == "w":
            c.page(x, y, s, "warm")
        else:
            c.page(x, y, s, "cold")
    return c


def results(pal):
    W, H = 1600, 640
    c = Canvas(pal, W, H)
    c.text(60, 70, "v1.0.4 → v2.0.0", size=30, weight=700, color="text")
    c.text(60, 104, "measured on an Apple M4 Pro (macOS) and an Intel Core i3-2100 (Linux), default 8 MiB budget",
           size=18, color="body")
    # legend
    lx = 60
    for name, col in (("v1.0.4  (PMAD, fixed size classes)", "block2"), ("v2.0.0  (apool v2, adaptive pages)", "accent")):
        c.rect(lx, 132, 16, 16, fill=col, stroke=None, rx=3)
        lx += 26 + c.text(lx + 26, 146, name, size=16, color="body") + 32

    def panel(x, title, sub):
        c.rect(x, 180, 720, 400, fill="panel", stroke="line", rx=10)
        c.text(x + 28, 222, title, size=21, weight=600, color="text")
        c.text(x + 28, 250, sub, size=15, color="muted")

    # A: capacity
    panel(60, "Tasks of 100 B that fit", "same count on both machines · higher is better")
    x0, scale = 210, 470 / 50000
    for i, (v, n) in enumerate(CAPACITY_100B.items()):
        y = 316 + i * 96
        c.text(88, y + 21, v, size=17, mono=True, color="body")
        w = max(3, n * scale)
        bar(c, x0, y, w, 30, "accent" if v == "v2.0.0" else "block2")
        c.text(x0 + w + 12, y + 22, f"{n:,}", size=19, weight=600, color="text")
    c.text(88, 540, "71× more in the same memory", size=17, mono=True, color="accent_text")

    # B: memory after a burst
    panel(820, "Memory held after a burst", "KB of physical memory once the queue drains · lower is better")
    x0, scale = 1000, 430 / 10000
    y = 296
    for machine, vals in MEMORY_AFTER_BURST_KB.items():
        c.text(848, y + 4, machine, size=15, color="muted")
        for v, kb in vals.items():
            y += 18
            c.text(848, y + 22, v, size=17, mono=True, color="body")
            w = kb * scale
            bar(c, x0, y, w, 28, "accent" if v == "v2.0.0" else "block2")
            c.text(x0 + w + 12, y + 21, f"{kb:,}", size=19, weight=600, color="text")
            y += 30
        y += 44
    c.text(60, 618, "Source: docs/report (raw runs in docs/report/results). macOS memory is phys_footprint, "
                    "Linux memory is resident set size.", size=14, color="dim")
    return c


# Quicx 2.0.0 on its own, docs/report/results/{mac,server} (medians of 5 runs; memory of 3)
LATENCY_US = {  # submit -> done, open loop: 40k/s on the Mac, 9k/s on the i3
    "p50": (49, 123), "p90": (64, 157), "p99": (98, 198), "p99.9": (143, 208)}
CAPACITY_V2 = [("40 B", 73146), ("100 B", 46593), ("nginx, 188 B", 30947), ("300 B", 22044), ("900 B", 8016)]
MEMORY_V2_KB = [("idle", 1056, 1796), ("queue full", 9088, 9816), ("drained", 2080, 2736)]


def v2(pal):
    W, H = 1600, 860
    c = Canvas(pal, W, H)
    c.text(60, 70, "Quicx 2.0.0, measured", size=30, weight=700, color="text")
    c.text(60, 104, "Apple M4 Pro (macOS) and Intel Core i3-2100 (Linux) · default 8 MiB budget · "
                    "C clients over loopback · medians of repeated runs", size=18, color="body")
    # headline figures
    tiles = [("81,900", "tasks / s", "end to end, one thread, M4 Pro"),
             ("49 µs", "p50", "submit → done at 40k/s, M4 Pro"),
             ("46,593", "tasks", "of 100 B in the 8 MiB budget"),
             ("2,080 KB", "held", "after a burst drains, M4 Pro")]
    for i, (big, unit, note) in enumerate(tiles):
        x = 60 + i * 375
        c.rect(x, 130, 355, 116, fill="panel", stroke="line", rx=10, name=f"t{i}")
        B = c.boxes[f"t{i}"]
        w = c.text(x + 24, 190, big, size=40, weight=700, color="text", within=B)
        c.text(x + 34 + w, 190, unit, size=17, mono=True, color="accent_text", within=B)
        c.text(x + 24, 224, note, size=15, color="muted", within=B)

    def panel(x, w, title, sub, key):
        c.rect(x, 276, w, 520, fill="panel", stroke="line", rx=10, name=key)
        c.text(x + 24, 316, title, size=20, weight=600, color="text")
        c.text(x + 24, 342, sub, size=14.5, color="muted")

    def legend(x, y):
        for j, (name, col) in enumerate((("M4 Pro", "accent"), ("i3-2100", "block2"))):
            c.rect(x + j * 120, y - 12, 14, 14, fill=col, stroke=None, rx=3)
            c.text(x + j * 120 + 22, y, name, size=14, color="body")

    # latency
    panel(60, 480, "Latency, submit → done", "µs · open loop at 40k/s (M4 Pro) and 9k/s (i3)", "pl")
    legend(84, 380)
    x0, scale, y = 160, 300 / 220, 412
    for name, (mac, lin) in LATENCY_US.items():
        c.text(84, y + 30, name, size=16, mono=True, color="body")
        for k, (val, col) in enumerate(((mac, "accent"), (lin, "block2"))):
            yy = y + k * 30
            bar(c, x0, yy, val * scale, 24, col)
            c.text(x0 + val * scale + 10, yy + 18, str(val), size=15, weight=600, color="text")
        y += 92

    # capacity
    panel(560, 480, "Tasks that fit in 8 MiB", "accepted before ERROR 0x01 · same on both machines", "pc")
    x0, scale, y = 720, 230 / 75000, 392
    for name, n in CAPACITY_V2:
        c.text(584, y + 21, name, size=15.5, mono=True, color="body")
        bar(c, x0, y, max(3, n * scale), 30, "accent")
        c.text(x0 + n * scale + 10, y + 22, f"{n:,}", size=16, weight=600, color="text")
        y += 76

    # memory over a burst
    panel(1060, 480, "Memory over one burst", "KB of physical memory of the whole daemon process", "pm")
    legend(1084, 380)
    x0, scale, y = 1200, 250 / 10000, 412
    for name, mac, lin in MEMORY_V2_KB:
        c.text(1084, y + 30, name, size=15.5, mono=True, color="body")
        for k, (val, col) in enumerate(((mac, "accent"), (lin, "block2"))):
            yy = y + k * 30
            bar(c, x0, yy, val * scale, 24, col)
            c.text(x0 + val * scale + 10, yy + 18, f"{val:,}", size=15, weight=600, color="text")
        y += 120

    c.text(60, 836, "Source: docs/report/results. Throughput and latency: median of 5 runs; capacity and memory: "
                    "median of 3. macOS memory is phys_footprint, Linux resident set size.", size=14, color="dim")
    return c


# ---------------------------------------------------------------- memory, from the MuJoCo runs
# demo/mujoco/runs/burst/summary.json (burst_demo.py) and demo/pool/runs/isolation_*.json
# (isolation_test.py): the physical footprint of each whole process, sampled while it ran
DEMO = os.path.join(HERE, "..", "..", "demo")
SERIES = {"dark": ("#f55200", "#1f9ad6"), "light": ("#e24c00", "#1477b8")}   # validated: dataviz validate_palette.js


def memory(pal):
    import json
    a_col, b_col = SERIES["dark" if pal is DARK else "light"]
    burst = json.load(open(os.path.join(DEMO, "mujoco", "runs", "burst", "summary.json")))
    iso = {n: json.load(open(os.path.join(DEMO, "pool", "runs", f"isolation_{n}.json"))) for n in ("camera", "commands")}
    res = json.load(open(os.path.join(DEMO, "pool", "runs", "isolation.json")))
    W, H = 1600, 720
    c = Canvas(pal, W, H)
    c.text(60, 64, "Memory: taken while tasks wait, given back when they are done", size=30, weight=700, color="text")
    c.text(60, 98, "Physical footprint of each whole process on an Apple M4 Pro (macOS), sampled several times a second",
           size=17, color="body")

    def plot(x, w, title, sub, key, names, xs, ys, xticks, yticks, yfmt):
        y = 128
        c.rect(x, y, w, 520, fill="panel", stroke="line", rx=10, name=key)
        c.text(x + 24, y + 40, title, size=20, weight=600, color="text")
        c.text(x + 24, y + 66, sub, size=14.5, color="muted")
        lx = x + 24
        for name, col in zip(names, (a_col, b_col)):
            c.path(f"M{lx},{y + 96} H{lx + 22}", color=col, sw=3)
            lx += 32 + c.text(lx + 30, y + 101, name, size=14, color="body") + 26
        L, R, T, B = x + 92, x + w - 36, y + 150, y + 462
        px = lambda t: L + (t - xs[0]) / (xs[1] - xs[0]) * (R - L)            # noqa: E731
        py = lambda v: B - (v - ys[0]) / (ys[1] - ys[0]) * (B - T)            # noqa: E731
        for v in yticks:
            c.path(f"M{L},{py(v):.1f} H{R}", color="line", sw=1)
            c.text(L - 12, py(v) + 4.5, yfmt(v), size=13, mono=True, color="muted", anchor="end")
        for t in xticks:
            c.text(px(t), B + 26, f"{t:g} s", size=13, mono=True, color="muted", anchor="middle")
        return px, py, (L, R, T, B)

    def line(pts, px, py, col):
        c.path("M" + " L".join(f"{px(t):.1f},{py(v):.1f}" for t, v in pts), color=col, sw=2.5)

    # A: the burst
    q, r = burst["sides"][0], burst["sides"][1]
    px, py, (L, R, T, B) = plot(60, 730, "A burst of 200,000 tasks", "MB · Quicx with a 64 MB budget, RabbitMQ with no limit, 4 workers each",
                                "pa", ("Quicx", "RabbitMQ 4.4.1"), (0, 45), (0, 300), (0, 10, 20, 30, 40), (0, 100, 200, 300),
                                lambda v: f"{v:g} MB")
    line([(t, m) for t, m, *_ in r["samples"] if t <= 45], px, py, b_col)
    line([(t, m) for t, m, *_ in q["samples"] if t <= 45], px, py, a_col)
    e = q["drained_at"]
    c.path(f"M{px(e):.1f},{T - 8} V{B}", color="strong", sw=1.2, dash="3 4")
    c.label(px(e) + 6, T - 14, "queues empty", anchor="start")
    c.text(px(e) + 8, py(r["peak"]) + 5, f"{r['peak']:.0f} MB at its peak", size=14, color="text")
    c.text(px(16), py(222) - 14, f"{r['after']:.0f} MB 5 s after, then down to 125 MB", size=14, color="text")
    c.text(px(e) + 8, py(q["peak"]) - 6, f"{q['peak']:.1f} MB at its peak, falling page by page as the queue drains;",
           size=14, color="text")
    c.text(px(e) + 8, py(q["peak"]) + 13, f"{q['after']:.1f} MB from the moment it is empty", size=14, color="text")

    # B: two daemons, one flooded and then drained
    cam = [(s[0], s[7]) for s in iso["camera"]["timeline"]]
    cmd = [(s[0], s[7]) for s in iso["commands"]["timeline"]]
    end = max(cam[-1][0], cmd[-1][0])
    px, py, (L, R, T, B) = plot(810, 730, "Two daemons of 512 KiB, nothing shared", "KB · the camera's daemon is flooded, then drained; commands every 25 ms",
                                "pb", ("camera daemon", "commands daemon"), (0, end), (960, 1540), (0, 2, 4, 6, 8),
                                (1000, 1100, 1200, 1300, 1400, 1500), lambda v: f"{v:,}")
    f0, f1 = res["flood_at"], res["flood_at"] + res["flood_s"]
    c.rect(px(f0), T, px(f1) - px(f0), B - T, fill="panel2", stroke=None, rx=0)
    c.text(px(f0) + 10, T + 48, f"{res['camera_frames']:,} frames arrive", size=13, mono=True, color="muted")
    d = res["drain_at"]
    c.path(f"M{px(d):.1f},{T - 8} V{B}", color="strong", sw=1.2, dash="3 4")
    c.label(px(d) + 6, T - 14, "a worker drains it", anchor="start")
    line(cmd, px, py, b_col)
    line(cam, px, py, a_col)
    m = res["camera_mem_kb"]
    c.text(px(0.15), py(1400), f"+{(res['camera_pages_max']) * res['page_kb']} KB", size=14, weight=600, color="text")
    c.text(px(0.15), py(1400) + 20, f"as its {res['camera_pages_max']} pages fill", size=14, color="text")
    c.text(px(d) - 10, py(m['full']) - 14, f"full: {res['camera_evicted']:,} evicted", size=14, color="text", anchor="end")
    c.text(px(d) + 10, py(1300), f"{(m['full'] - m['end']) // res['page_kb']} pages back to the OS", size=14, weight=600, color="text")
    c.text(px(d) + 10, py(1300) + 20, f"in {res['drain_s']:.1f} s", size=14, color="text")
    c.text(R, py(m['end']) - 12, f"{m['end']:,} KB: {res['warm_pages']} warm pages kept", size=14, color="text", anchor="end")
    c.text(R, py(res['commands_mem_kb']['max']) + 22, f"{res['commands_mem_kb']['max']:,} KB the whole run", size=14, color="text", anchor="end")

    c.text(60, 690, "Source: demo/mujoco/runs/burst/summary.json (burst_demo.py) and demo/pool/runs/isolation_*.json "
                    "(isolation_test.py). macOS physical footprint, what Activity Monitor shows.", size=14, color="dim")
    return c


def rack_memory(pal):
    """the isolation run in MuJoCo (demo/pool/rack.py stills), with each daemon's measured memory"""
    import base64
    import json
    sys.path.insert(0, os.path.join(DEMO, "pool"))
    import pool_model
    stills = os.path.join(DEMO, "pool", "footage", "stills")
    recs = {n: json.load(open(os.path.join(DEMO, "pool", "runs", f"isolation_{n}.json"))) for n in ("camera", "commands")}
    res = json.load(open(os.path.join(DEMO, "pool", "runs", "isolation.json")))
    moments = [(0.6, "Before the flood", "0.6 s"), (5.95, "Full, frames arriving", "5.9 s"), (8.0, "Drained", "8.0 s")]

    def state(rec, t):
        m = pool_model.Model(rec["task_pages"], rec["warm"])
        ev = done = 0
        for e in pool_model.ordered(rec["events"]):
            if e[1] > t:
                break
            pool_model._apply(m, e)
            ev += e[0] == "evi"
            done += e[0] == "done"
        used = sum(1 for pg in m.pages if pg.bs is not None)
        warm = sum(1 for i in m.warm if m.pages[i].bs is None)
        mem = [s[7] for s in rec["timeline"] if s[0] <= t][-1]
        return used, warm, rec["task_pages"] - used - warm, mem, ev, done

    W, H = 1600, 700
    c = Canvas(pal, W, H)
    c.text(60, 64, "Two daemons in MuJoCo: memory taken while it is needed, given back after", size=30, weight=700, color="text")
    c.text(60, 98, "Each tray is one 16 KiB page of a 512 KiB budget. Raised: it holds tasks. Low: empty and kept warm "
                   "for the next burst. Sunk: its memory is with the OS.", size=17, color="body")
    x0, iw, ih, gap = 250, 420, 155, 18
    for k, (t, name, when) in enumerate(moments):
        x = x0 + k * (iw + gap)
        c.text(x, 152, name, size=17, weight=600, color="text")
        c.text(x + iw, 152, when, size=14, mono=True, color="muted", anchor="end")
    for r, (n, label, sub) in enumerate((("camera", "Camera daemon", "6,000 frames, then a worker"),
                                          ("commands", "Commands daemon", "a command every 25 ms"))):
        y = 172 + r * 250
        c.text(60, y + 70, label, size=18, weight=600, color="text")
        c.text(60, y + 94, sub, size=14, color="muted")
        for k, (t, _, _) in enumerate(moments):
            x = x0 + k * (iw + gap)
            img = base64.b64encode(open(os.path.join(stills, f"isolation_{n}-{t}.jpg"), "rb").read()).decode()
            c.items.append(f'<image x="{x}" y="{y}" width="{iw}" height="{ih}" preserveAspectRatio="xMidYMid slice" '
                           f'href="data:image/jpeg;base64,{img}"/>')
            c.rect(x, y, iw, ih, fill=None, stroke="line", rx=6)
            used, warm, cold, mem, ev, done = state(recs[n], t)
            c.text(x, y + ih + 30, f"{mem:,} KB", size=19, weight=700, color="text")
            parts = [f"{used} in use" if used else "", f"{warm} warm" if warm else "", f"{cold} with the OS" if cold else ""]
            c.text(x + 104, y + ih + 30, " · ".join(p for p in parts if p), size=14.5, color="body")
            if n == "camera" and k == 1:
                c.text(x, y + ih + 54, f"{ev:,} frames evicted for more valuable ones", size=14, color="muted")
            if n == "camera" and k == 2:
                c.text(x, y + ih + 54, f"{done:,} frames done by the worker in {res['drain_s']:.1f} s", size=14, color="muted")
    c.text(60, 670, f"Source: demo/pool/isolation_test.py on an Apple M4 Pro, drawn by demo/pool/rack.py from the run's own events "
                    f"(every stats sample matches). Memory: macOS physical footprint of each whole daemon.", size=14, color="dim")
    return c


def main():
    bad = 0
    for name, fn, title, desc in (
            ("banner", banner, "Quicx", "Quicx, the task queue with a hard memory limit"),
            ("benchmarks", v2, "Quicx 2.0.0 benchmarks",
             "Quicx 2.0.0: 81,900 tasks per second at 49 µs median latency on an Apple M4 Pro, 46,593 tasks "
             "of 100 B in 8 MiB, and about 2 MB of memory held after a burst, on macOS and Linux"),
            ("memory", memory, "Quicx memory, measured",
             "A burst of 200,000 tasks: Quicx's memory falls page by page as the queue drains, to 2.2 MB, while "
             "RabbitMQ peaks at 268 MB and takes about 30 s to come down to 130 MB. Two daemons of 512 KiB: the "
             "flooded camera daemon grows by its 28 pages and gives 24 back once drained; the commands daemon "
             "stays at 1,056 KB"),
            ("rack-memory", rack_memory, "Two Quicx daemons in MuJoCo",
             "The isolation run drawn in MuJoCo at three moments. The camera daemon: 1,024 KB with every page "
             "with the OS, 1,472 KB with all 28 pages in use while frames are evicted, 1,104 KB once drained "
             "with 4 pages kept warm and 24 back with the OS. The commands daemon: 1,056 KB at every moment"),
            ("results", results, "Quicx v1.0.4 vs v2.0.0",
             "v2.0.0 fits 46,593 tasks of 100 B in 8 MiB where v1.0.4 fits 655, and holds about 2 MB "
             "instead of 9 MB after a burst, on macOS and Linux")):
        for variant, pal in (("dark", DARK), ("light", LIGHT)):
            cv = fn(pal)
            with open(os.path.join(HERE, f"{name}-{variant}.svg"), "w") as f:
                f.write(cv.svg(title, desc))
            probs = cv.problems()
            for p in probs:
                print(f"  {name}-{variant}: {p}")
            bad += len(probs)
    print("assets written,", bad, "layout problems")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
