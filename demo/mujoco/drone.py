"""Quicx live demo, act 3: a Skydio X2 surveys a solar farm, past its radio's range.

The X2 flies a survey over six panel rows with a thermal camera pointing down at
30 frames a second. The queue is on the drone; the model runs at the ground
station, at 8 frames a second, and takes work over the radio. A cheap check on
the drone scores each frame by its hottest reading: that is the frame's value
level. Over the far rows the drone is out of the radio's range: the ground
station can take nothing, and the onboard queue has to keep what matters until
the link is back.

    python3 drone.py --quicx ./quicxd                       # against RabbitMQ (drop-head)
    python3 drone.py --quicx ./quicxd --overflow reject-publish
    python3 drone.py --quicx ./quicxd --against refuse      # no RabbitMQ needed
"""
import argparse
import math
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import drone_scene as D   # noqa: E402
import stage   # noqa: E402
import theme as T   # noqa: E402

CAM_HZ = 30
MODEL_MS = 125
POOL = "80K"
CAPACITY = stage.capacity(POOL, 112)
MISSED_AFTER = 25.0     # s after a hotspot was last in view, unfound counts as missed


class Frame:
    __slots__ = ("t", "flag", "level", "hots", "link")

    def __init__(self, t, flag, level, hots, link):
        self.t, self.flag, self.level, self.hots, self.link = t, flag, level, hots, link


class Finds:
    def __init__(self):
        self.found = {}          # hotspot index -> time found
        self.delays = []         # s from first seen to found
        self.at = []             # (s since start, delay, seen beyond range)
        self.after_link = []     # s from the link coming back to finding a hotspot seen while it was down


class Demo:
    def __init__(self, args, pygame):
        import mujoco
        import numpy as np
        import qxp
        import worker
        self.np, self.mj, self.qxp, self.worker, self.args = np, mujoco, qxp, worker, args
        self.model, self.hot = D.build(args.seed)
        self.data = mujoco.MjData(self.model)
        self.flight = D.Flight(self.model, self.data)
        self.path = D.Path()
        p0, d0, _ = self.path.at(0)
        self.yaw = math.atan2(d0[1], d0[0])
        self.flight.place([p0[0], p0[1], D.ALT], self.yaw)
        gid = mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_BODY, "gimbal")
        self.mocap = self.model.body_mocapid[gid]
        mujoco.mj_forward(self.model, self.data)
        self.thermal = D.Thermal(self.model, self.hot, args.seed)
        self.hot_index = {int(g): k for k, g in enumerate(self.thermal.hot_ids)}

        rs = args.render_scale
        self.view_w, self.view_h = 1136, 610
        self.r_main = mujoco.Renderer(self.model, int(self.view_h * rs), int(self.view_w * rs))
        self.cam = mujoco.MjvCamera()
        self.cam.distance, self.cam.elevation = 17.0, -33
        self.cam_az = None
        self.opt = mujoco.MjvOption()

        self.bench = stage.Bench(args, POOL, unit="frame", flag="hot", detector="hotspot", model_ms=MODEL_MS,
                                 link=True)
        self.sides = self.bench.sides
        self.finds = [Finds() for _ in self.sides]
        self.t0 = self.bench.t0
        self.s = 0.0
        self.paused = False
        self.link = True
        self.link_changed = self.t0
        self.outages = []                    # (start, end or None) in s since start
        self.next_cap = self.t0
        self.frames_late = 0
        self.last_frame = None               # (rgb, level, verdict, hot px)
        self.first_seen = {}                 # hotspot index -> time first in view
        self.last_seen = {}
        self.seen_down = set()               # hotspots first seen while the link was down
        self.loops = 0
        self.events = []
        self.held = []                       # (s since start, [hot frames waiting per side])
        self.held_at = 0.0
        self.ui = UI(self, pygame)
        self.parts = self.ui.parts
        self.note(None, f"survey: {D.ROWS} rows, radio range {D.RANGE:.0f} m from the ground station", T.MUTED)

    def note(self, side, text, color):
        self.bench.note(side, text, color)

    # ------------------------------------------------------------ flight
    def step(self, now, dt):
        if self.paused:
            self.next_cap = now
            return
        mj, m, d = self.mj, self.model, self.data
        n = max(1, int(round(dt / m.opt.timestep)))
        fl = self.flight
        for _ in range(n):
            p, dv, v = self.path.at(self.s)
            yaw_d = math.atan2(dv[1], dv[0])
            dy = (yaw_d - self.yaw + math.pi) % (2 * math.pi) - math.pi
            self.yaw += max(-1.2 * m.opt.timestep, min(1.2 * m.opt.timestep, dy))
            fl.control(self.np.array([p[0], p[1], D.ALT]), self.np.array([dv[0] * v, dv[1] * v, 0.0]),
                       self.np.zeros(3), self.yaw)
            mj.mj_step(m, d)
            s_new = self.s + v * m.opt.timestep
            if int(s_new // self.path.length) != int(self.s // self.path.length):
                self.loops += 1
                self.note(None, f"survey loop {self.loops} done, starting again", T.MUTED)
            self.s = s_new
        q = fl.pos()
        d.mocap_pos[self.mocap] = q - [0, 0, 0.15]
        d.mocap_quat[self.mocap] = [math.cos(self.yaw / 2), 0, 0, math.sin(self.yaw / 2)]
        self.radio(q, now)
        k = 0
        while now >= self.next_cap and k < 4:
            self.capture(self.next_cap if now - self.next_cap < 0.25 else now)
            self.next_cap = max(self.next_cap + 1.0 / CAM_HZ, now - 0.25)
            k += 1
        if k > 1:
            self.frames_late += k - 1

    def radio(self, q, now):
        up = D.link_up(q, self.link)
        if up == self.link:
            return
        self.link = up
        el = now - self.t0
        if up:
            self.bench.link.set()
            self.outages[-1] = (self.outages[-1][0], el)
            self.note(None, f"radio link back after {el - self.outages[-1][0]:.0f} s: the ground station takes "
                            "work again", T.TEXT)
        else:
            self.bench.link.clear()
            self.outages.append((el, None))
            self.note(None, "radio link down: out of range, the ground station cannot take work", T.RED)
        self.link_changed = now
        self.events.append((el, "link up" if up else "link down"))

    def capture(self, now):
        img, counts = self.thermal.frame(self.data)
        hots = tuple(sorted(self.hot_index[g] for g, c in counts.items() if c >= 3))
        for h in hots:
            if h not in self.first_seen:
                self.first_seen[h] = now
                if not self.link:
                    self.seen_down.add(h)
            self.last_seen[h] = now
        # the cheap check on the drone: the hottest reading of a quarter of the pixels
        tmax = D.T_MIN + float(img[::2, ::2].max()) / 255.0 * (D.T_MAX - D.T_MIN)
        level = int(max(1, min(14, 2 + round((tmax - 48.0) / 2.5))))
        fid = self.bench.new_fid()
        self.bench.save(fid, img)
        hot_px = int(self.worker.hot_mask(img).sum())
        verdict = "hotspot" if self.worker.hotspot_score(img) else ("warm, not a hotspot" if level >= 6 else "normal")
        if self.last_frame is None or now - getattr(self, "_shown_at", 0) > 0.06:
            self._shown_at = now
            rgb = D.thermal_rgb(img)
            self.last_frame = (rgb, level, verdict, hot_px)
        self.bench.submit(fid, 0, Frame(now, bool(hots), level, hots, self.link), now)

    # ------------------------------------------------------------ results
    def on_done(self, s, fid, meta, score, t_sub, t_done):
        if not (score and meta.hots):
            return
        f = self.finds[s.key]
        for h in meta.hots:
            if h in f.found:
                continue
            f.found[h] = t_done
            delay = t_done - self.first_seen.get(h, meta.t)
            down = h in self.seen_down
            f.delays.append(delay)
            f.at.append((t_done - self.t0, delay, down))
            where = "seen beyond radio range, " if down else ""
            self.note(s.key, f"found hotspot {h + 1} on row {self.hot[h][3] + 1}, {where}{delay:.1f} s after the "
                             "camera saw it", s.accent)
            if down and self.outages and self.outages[-1][1] is not None:
                f.after_link.append(t_done - self.t0 - self.outages[-1][1])

    def poll(self, now):
        self.bench.poll(now, self.on_done)
        if now - self.held_at > 0.25:
            self.held_at = now
            self.held.append((now - self.t0, [sum(1 for _, f in sd.waiting.values() if f) for sd in self.sides]))

    def key(self, k):
        if k == self.ui.pg.K_SPACE:
            self.paused = not self.paused

    def draw(self, screen, now):
        self.ui.draw(screen, now)

    def missed(self, k, now):
        """hotspots seen, gone from view for a while, never found by side k"""
        f = self.finds[k]
        return [h for h, t in self.last_seen.items() if h not in f.found and now - t > MISSED_AFTER]

    def numbers(self, s, now=None):
        now = now or time.time()
        f = self.finds[s.key]
        seen = len(self.first_seen)
        down = [h for h in self.seen_down]
        return dict(found=len(f.found), seen=seen,
                    found_down=sum(1 for h in down if h in f.found), seen_down=len(down),
                    flag_pct=self.bench.flag_pct(s), missed=len(self.missed(s.key, now)),
                    median=statistics.median(f.delays) if f.delays else None)

    def state(self):
        np = self.np
        now = time.time()
        found = np.zeros(len(self.hot), np.int8)
        for h in range(len(self.hot)):
            if h in self.finds[0].found:
                found[h] = 1
            elif h in self.missed(0, now):
                found[h] = 2
            elif h in self.first_seen:
                found[h] = 3
        return dict(t=now - self.t0, qpos=self.data.qpos.copy(), mocap_pos=self.data.mocap_pos.copy(),
                    mocap_quat=self.data.mocap_quat.copy(), link=self.link, pins=found, yaw=self.yaw)

    def summary(self):
        b = self.bench
        now = time.time()
        out = dict(act="drone", against=self.args.against, overflow=self.args.overflow, seed=self.args.seed,
                   frames=b.submitted, hot_frames=b.flag_submitted, capacity=CAPACITY, pool=POOL, model_ms=MODEL_MS,
                   cam_hz=CAM_HZ, frames_late=self.frames_late, hotspots=len(self.hot), seen=len(self.first_seen),
                   seen_beyond_range=len(self.seen_down), loops=self.loops,
                   outages=[(round(a, 2), None if e is None else round(e, 2)) for a, e in self.outages],
                   events=self.events, held=[(round(a, 2), v) for a, v in self.held],
                   hist=[(round(h[0], 2), h[1], [round(v, 2) for v in h[2]], h[3]) for h in b.hist], sides=[])
        for s in self.sides:
            dd = b.summary(s)
            dd.update(self.numbers(s, now))
            f = self.finds[s.key]
            dd["finds"] = [(round(a, 2), round(c, 3), dn) for a, c, dn in f.at]
            dd["after_link"] = [round(v, 2) for v in f.after_link]
            out["sides"].append(dd)
        return out

    def close(self):
        self.bench.close()


# ---------------------------------------------------------------- drawing
class UI:
    VIEW = (24, 80, 1136, 610)
    CARDS = [(1176, 80, 720, 480), (1176, 576, 720, 480)]

    def __init__(self, demo, pygame):
        self.d, self.pg = demo, pygame
        self.parts = stage.Parts(pygame, demo.bench)
        self.t = self.parts.t
        x0, y0, cw, ch = 24, 706, 560, 167
        self.charts = [
            T.Chart(self.t, (x0, y0, cw, ch), "Memory of the whole process",
                    f"{demo.qxp.MEMORY_MEASURE}, log scale"),
            T.Chart(self.t, (x0 + cw + 16, y0, cw, ch), "Frames with a hotspot analysed",
                    "% of all such frames so far"),
            T.Chart(self.t, (x0, y0 + ch + 16, cw, ch), "Hot frames held on the drone",
                    "shaded: radio link down"),
            T.Chart(self.t, (x0 + cw + 16, y0 + ch + 16, cw, ch), "Time to find each hotspot",
                    "log scale, ring: seen beyond range"),
        ]

    def draw(self, surf, now):
        d = self.d
        surf.fill(T.BG)
        state = "paused" if d.paused else ("link up" if d.link else "link down")
        self.parts.header(surf, f"Solar farm survey  ·  Quicx against {d.sides[1].title}",
                          "Both queues are on the drone and get the same thermal frames and levels. The model is "
                          f"on the ground and takes work over the radio. Same {CAPACITY}-frame limit.", now,
                          f"loop {d.loops + 1}  ·  {state}", "space pause   F full screen   Q quit")
        self.view(surf, now)
        self.draw_charts(surf, now)
        for i, s in enumerate(d.sides):
            self.card(surf, s, self.CARDS[i], now)

    # ------------------------------------------------------------ 3D
    def overlays(self, scn):
        d, mj, np = self.d, self.d.mj, self.d.np
        eye = np.eye(3).flatten()

        def add(kind, size, pos, mat, rgba, emission=0.3):
            if scn.ngeom >= scn.maxgeom:
                return None
            g = scn.geoms[scn.ngeom]
            mj.mjv_initGeom(g, kind, np.asarray(size, float), np.asarray(pos, float), mat, np.asarray(rgba, np.float32))
            g.emission = emission
            scn.ngeom += 1
            return g

        # the radio's range on the ground
        sx, sy = D.STATION
        n = 90
        col = (1.0, 0.34, 0.0, 0.55) if d.link else (0.95, 0.42, 0.36, 0.8)
        for k in range(n):
            a0, a1 = 2 * math.pi * k / n, 2 * math.pi * (k + 0.6) / n
            p0 = [sx + D.RANGE * math.cos(a0), sy + D.RANGE * math.sin(a0), 0.05]
            p1 = [sx + D.RANGE * math.cos(a1), sy + D.RANGE * math.sin(a1), 0.05]
            g = add(mj.mjtGeom.mjGEOM_CAPSULE, [0.08, 0, 0], [0, 0, 0], eye, col)
            if g is not None:
                mj.mjv_connector(g, mj.mjtGeom.mjGEOM_CAPSULE, 0.08, np.array(p0, float), np.array(p1, float))
        # what the thermal camera sees, on the ground
        q = d.flight.pos()
        half_h = D.ALT * math.tan(math.radians(D.TH_FOVY) / 2)
        half_w = half_h * D.TH_W / D.TH_H
        c, s_ = math.cos(d.yaw), math.sin(d.yaw)
        R = np.array([[c, -s_, 0], [s_, c, 0], [0, 0, 1]], float).flatten()
        add(mj.mjtGeom.mjGEOM_BOX, [half_h, half_w, 0.01], [q[0], q[1], 0.06], R, (1.0, 0.48, 0.2, 0.16), 0.2)
        # hotspots once seen: orange when Quicx found it, red when it was missed
        now = time.time()
        missed = set(d.missed(0, now))
        for h, (x, y, z, r, k) in enumerate(d.hot):
            if h in d.finds[0].found:
                rgba = (1.0, 0.34, 0.0, 1.0)
            elif h in missed:
                rgba = (0.95, 0.42, 0.36, 1.0)
            else:
                continue
            add(mj.mjtGeom.mjGEOM_SPHERE, [0.32, 0, 0], [x, y, z + 2.2], eye, rgba, 0.6)
            g = add(mj.mjtGeom.mjGEOM_CAPSULE, [0.05, 0, 0], [0, 0, 0], eye, rgba, 0.6)
            if g is not None:
                mj.mjv_connector(g, mj.mjtGeom.mjGEOM_CAPSULE, 0.05, np.array([x, y, z + 0.1]),
                                 np.array([x, y, z + 2.0]))

    def view(self, surf, now):
        pg, d, t = self.pg, self.d, self.t
        q = d.flight.pos()
        az = math.degrees(d.yaw) + 215
        if d.cam_az is None:
            d.cam_az = az
        d.cam_az += ((az - d.cam_az + 180) % 360 - 180) * 0.03
        d.cam.azimuth = d.cam_az
        la = d.cam.lookat
        la[:] = [la[0] + (q[0] - la[0]) * 0.2, la[1] + (q[1] - la[1]) * 0.2, la[2] + (q[2] - 5.0 - la[2]) * 0.2]
        d.r_main.update_scene(d.data, d.cam, scene_option=d.opt)
        self.overlays(d.r_main.scene)
        img = d.r_main.render()
        h, w = img.shape[:2]
        s = pg.image.frombuffer(img.tobytes(), (w, h), "RGB")
        if (w, h) != (d.view_w, d.view_h):
            s = pg.transform.smoothscale(s, (d.view_w, d.view_h))
        rect = pg.Rect(self.VIEW)
        surf.blit(s, rect)
        pg.draw.rect(surf, T.LINE_STRONG, rect, 1)

        el = now - d.t0
        chip = pg.Rect(rect.x + 16, rect.y + 16, 540, 74)
        t.glass(surf, chip)
        pg.draw.circle(surf, T.DIM if d.paused else T.ORANGE, (chip.x + 16, chip.y + 18), 4)
        t.caps(surf, f"{stage.clock(el)}   {d.bench.rate_in(now):.0f} frames/s in, {1000 / MODEL_MS:.0f}/s analysed "
                     f"per queue   {d.bench.submitted:,} frames", T.TEXT, (chip.x + 28, chip.y + 11))
        t.text(surf, "ring: the radio's range from the ground station.  patch: what the camera sees", "b13",
               T.MUTED, (chip.x + 14, chip.y + 32))
        t.text(surf, "orange pins: hotspots Quicx found   red pins: seen, never found", "b13", T.MUTED,
               (chip.x + 14, chip.y + 51))

        # the radio
        lr = pg.Rect(0, 0, 300, 52)
        lr.topright = (rect.right - 16, rect.y + 16)
        t.glass(surf, lr, 225)
        if d.link:
            t.pill(surf, "radio link up", (lr.x + 12, lr.y + 9), T.ORANGE, T.ON_ORANGE)
            t.text(surf, "the ground station takes work", "b13", T.BODY, (lr.x + 12, lr.y + 30))
        else:
            t.pill(surf, f"link down  {now - d.link_changed:.0f} s", (lr.x + 12, lr.y + 9), T.RED, T.ON_ORANGE)
            t.text(surf, "out of range: the queues must hold what matters", "b13", T.BODY, (lr.x + 12, lr.y + 30))

        self.camera(surf, rect)
        self.parts.logbox(surf, rect, now)
        if d.paused:
            t.display(surf, "Paused", "d44", T.WHITE, (rect.centerx, rect.y + 70), "center")

    def camera(self, surf, rect):
        pg, d, t = self.pg, self.d, self.t
        pr = pg.Rect(rect.x + 16, rect.bottom - 16 - 290, 340, 290)
        t.glass(surf, pr, 225)
        t.caps(surf, "thermal camera, pointing down", T.TEXT, (pr.x + 12, pr.y + 11))
        if d.last_frame is None:
            return
        rgb, level, verdict, hot_px = d.last_frame
        t.pill(surf, f"level {level}", (pr.right - 10, pr.y + 8), T.level_color(level),
               T.ON_ORANGE if level >= 10 else T.TEXT, "topright")
        fr = pg.Rect(pr.x + 10, pr.y + 34, 320, 240)
        cs = pg.image.frombuffer(rgb.tobytes(), (rgb.shape[1], rgb.shape[0]), "RGB")
        surf.blit(pg.transform.scale(cs, fr.size), fr)
        bad = verdict == "hotspot"
        t.pill(surf, f"model: {verdict}", (fr.x + 6, fr.bottom - 26), T.ORANGE if bad else T.WELL,
               T.ON_ORANGE if bad else T.BODY)

    # ------------------------------------------------------------ charts
    def draw_charts(self, surf, now):
        d, pg = self.d, self.pg
        self.parts.memory_chart(self.charts[0], now)
        self.parts.pct_chart(self.charts[1], now)
        hist = d.bench.hist
        t1 = max(30.0, hist[-1][0] if hist else 30.0)

        ch = self.charts[2]
        s = ch.begin(now)
        if s is not None:
            for a, e in d.outages:
                x0 = ch.X(min(a, t1) / t1)
                x1 = ch.X(min(e if e is not None else now - d.t0, t1) / t1)
                pg.draw.rect(s, T.mix(T.BG2, T.RED, 0.16), (x0, 0, max(1, x1 - x0), s.get_height()))
            top = max(40, max((max(v) for _, v in d.held), default=0) + 10)
            top = int(math.ceil(top / 20.0) * 20)
            for v in (0, top // 2, top):
                ch.hline(s, v / top, str(v))
            ends = []
            for i, sd in enumerate(d.sides):
                pts = [(ch.X(tt / t1), ch.Y(min(v[i], top) / top)) for tt, v in d.held]
                ch.line(s, pts, sd.accent, 2)
                if pts:
                    ends.append((f"{d.held[-1][1][i]} hot", sd.accent, pts[-1]))
            ch.end_labels(ends)
            self.parts.time_axis(ch, t1)
            ch.end(s)

        ch = self.charts[3]
        s = ch.begin(now)
        if s is not None:
            lo, hi = 0.1, 60.0

            def ly(v):
                return math.log10(max(lo, min(hi, v)) / lo) / math.log10(hi / lo)
            for v, lab in ((0.1, "0.1 s"), (1, "1 s"), (10, "10 s")):
                ch.hline(s, ly(v), lab)
            for k in (1, 0):
                f, col = d.finds[k], d.sides[k].accent
                for tt, dl, down in f.at:
                    c = (ch.X(min(tt, t1) / t1), ch.Y(ly(dl)))
                    if down:
                        pg.draw.circle(s, col, c, 6 * ch.SS, 2 * ch.SS)
                    else:
                        pg.draw.circle(s, col, c, 4 * ch.SS)
            self.parts.time_axis(ch, t1)
            ch.end(s)

        for c in self.charts:
            c.draw(surf)

    # ------------------------------------------------------------ cards
    def card(self, surf, s, rect, now):
        d = self.d
        n = d.numbers(s, now)
        pill = None
        if s.key == 0 and n["seen_down"]:
            o = d.numbers(d.sides[1], now)
            pill = f"beyond range: found {n['found_down']}/{n['seen_down']}, {d.sides[1].short} {o['found_down']}"
        kpis = [
            ("hotspots found", f"{n['found']}/{n['seen']}"),
            ("seen beyond range", f"{n['found_down']}/{n['seen_down']}" if n["seen_down"] else "–"),
            ("hot frames analysed", f"{n['flag_pct']:.0f}%"),
            ("median time to find", "–" if n["median"] is None else f"{n['median']:.1f} s"),
        ]
        b = d.bench
        fw = sum(1 for _, f in s.waiting.values() if f)
        rows = [("all frames", b.submitted, s.analysed, b.waiting(s), s.lost, s.lost_flag),
                ("hot frames", b.flag_submitted, s.analysed_flag, fw, s.lost_flag, None)]
        self.parts.card(surf, s, rect, now, self.farm, kpis, rows, pill)

    def farm(self, surf, s, m, now):
        """the farm from above: rows, the radio's range, the drone, hotspots"""
        pg, d, t = self.pg, self.d, self.t
        t.panel(surf, m, T.WELL)
        t.caps(surf, "farm  ·  what this queue's model found", T.MUTED, (m.x + 12, m.y + 10), font="l11")
        plot = pg.Rect(m.x + 12, m.y + 30, m.w - 24, m.h - 40)
        x0, x1, y0, y1 = -9.0, D.ROW_LEN + 4.0, -9.0, D.row_y(D.ROWS - 1) + 3.0
        k = min(plot.w / (x1 - x0), plot.h / (y1 - y0))

        def P(x, y):
            return (plot.x + (x - x0) * k, plot.bottom - (y - y0) * k)
        clip = surf.get_clip()
        surf.set_clip(plot)
        sx, sy = P(*D.STATION)
        pg.draw.aacircle(surf, T.mix(T.WELL, T.ORANGE, 0.5), (sx, sy), D.RANGE * k, 1)
        surf.set_clip(clip)
        for r in range(D.ROWS):
            a, b = P(0, D.row_y(r)), P(D.ROW_LEN, D.row_y(r))
            pg.draw.line(surf, T.LINE_STRONG, a, b, 3)
        pg.draw.rect(surf, T.MUTED, (sx - 3, sy - 3, 6, 6))
        missed = set(d.missed(s.key, now))
        f = d.finds[s.key]
        for h, (x, y, z, r, kk) in enumerate(d.hot):
            c = P(x, y)
            if h in f.found:
                pg.draw.aacircle(surf, s.accent if s.key == 0 else T.TEXT, c, 4.5)
            elif h in missed:
                pg.draw.aacircle(surf, T.RED, c, 5, 2)
            elif h in d.first_seen:
                pg.draw.aacircle(surf, T.MUTED, c, 4, 1)
        q = d.flight.pos()
        c = P(q[0], q[1])
        yaw = d.yaw
        tri = [(c[0] + 8 * math.cos(yaw), c[1] - 8 * math.sin(yaw)),
               (c[0] + 5 * math.cos(yaw + 2.4), c[1] - 5 * math.sin(yaw + 2.4)),
               (c[0] + 5 * math.cos(yaw - 2.4), c[1] - 5 * math.sin(yaw - 2.4))]
        pg.draw.polygon(surf, T.WHITE if d.link else T.RED, tri)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    stage.common_args(ap)
    args = ap.parse_args()
    stage.run(lambda pygame: Demo(args, pygame), args, "Quicx live demo: solar farm survey")


if __name__ == "__main__":
    main()
