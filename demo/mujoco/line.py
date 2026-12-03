"""Quicx live demo, act 2: an inspection line with two Franka Emika Panda arms.

Two identical conveyor lines carry the same parts. Three cameras at the inspection
station (top, near side, far side) take 30 frames a second each; a cheap check at
the cameras scores each frame by the warm marks it sees (corrosion, but also
harmless brown labels), and that score is the frame's value level. The model
behind each queue (8 frames a second) tells corrosion from a label. Each line's Panda pushes into the reject bin the parts its
queue's model found corroded, if the verdict came in before the part reached it.
Everything else is shipped.

    python3 line.py --quicx ./quicxd                       # against RabbitMQ (drop-head)
    python3 line.py --quicx ./quicxd --overflow reject-publish
    python3 line.py --quicx ./quicxd --against refuse      # no RabbitMQ needed
"""
import argparse
import math
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import line_scene as L   # noqa: E402
import stage   # noqa: E402
import theme as T   # noqa: E402

CAM_HZ = 30
MODEL_MS = 125
POOL = "80K"
CAPACITY = stage.capacity(POOL, 112)
WARMUP = 4.0            # s of belt before the first part reaches the camera is skipped


class Frame:
    __slots__ = ("t", "cam", "slot", "serial", "flag", "level", "part")

    def __init__(self, t, cam, slot, serial, flag, level, part):
        self.t, self.cam, self.slot, self.serial, self.flag, self.level, self.part = t, cam, slot, serial, flag, level, part


class Outcome:
    """per line: what happened to the parts"""

    def __init__(self):
        self.verdict = {}           # part serial -> time the first 'corroded' verdict came in
        self.checked = set()        # serials with at least one frame analysed
        self.decided = {}           # serial -> 'reject' | 'pass', fixed when the part reached the arm
        self.late = set()           # corroded verdict after the part had passed the arm
        self.busy = set()           # found in time, but the arm was still busy
        self.missed_push = 0        # pushed, but the part stayed on the belt
        self.flag_scores = {}       # serial -> model scores of analysed frames that showed corrosion
        self.why = []               # for each corroded part shipped: what its frames went through
        self.shipped_bad = self.shipped_good = self.binned_bad = self.binned_good = 0
        self.latency = []           # s from the first frame showing corrosion to the verdict
        self.series = []            # (t, defective shipped so far)


class Demo:
    def __init__(self, args, pygame):
        import mujoco
        import numpy as np
        import qxp
        import worker
        self.np, self.mj, self.qxp, self.worker, self.args = np, mujoco, qxp, worker, args
        L.RUST_P = args.rust
        self.model = L.build()
        self.data = mujoco.MjData(self.model)
        self.arms = [L.Arm(self.model, self.data, k) for k in range(2)]
        for a in self.arms:
            a.reset(self.data)
        self.line = L.Line(self.model, self.data, args.seed)
        mujoco.mj_forward(self.model, self.data)
        for _ in range(600):                    # settle the arms at their ready pose
            for a in self.arms:
                a.target = a.ready
                a.ik(self.data)
            mujoco.mj_step(self.model, self.data)

        rs = args.render_scale
        self.view_w, self.view_h = 1136, 610
        self.r_main = mujoco.Renderer(self.model, int(self.view_h * rs), int(self.view_w * rs))
        self.r_cam = mujoco.Renderer(self.model, L.CAM_HH, L.CAM_W)
        self.cam = mujoco.MjvCamera()
        self.cam.lookat[:] = [0.1, 0.5, 0.45]
        self.cam.distance, self.cam.azimuth, self.cam.elevation = 4.4, 80, -42
        self.opt = mujoco.MjvOption()
        self.opt_cam = mujoco.MjvOption()          # the station cameras cannot see the arms: skip their meshes
        self.opt_cam.geomgroup[2] = self.opt_cam.geomgroup[3] = 0
        self.shown_at = [0.0, 0.0, 0.0]

        self.bench = stage.Bench(args, POOL, unit="frame", flag="corroded", detector="rust", model_ms=MODEL_MS)
        self.sides = self.bench.sides
        self.out = [Outcome() for _ in self.sides]
        self.t0 = self.bench.t0
        self.sim_t = 0.0
        self.paused = False
        self.next_cap = self.t0
        self.frames_late = 0
        self.last_frame = [None, None, None]   # per camera: (shown image, level, marks, verdict text)
        self.first_rust = {}                # serial -> time corrosion was first in view
        self.flag_frames = {}               # serial -> frames that showed its corrosion
        self.defective = 0                  # corroded parts that reached the arm
        self.serial_rust = {}               # serial -> corroded?
        self.events = []
        self.ui = UI(self, pygame)
        self.parts = self.ui.parts
        self.note(None, "line running: both lines get the same parts", T.MUTED)

    def note(self, side, text, color):
        self.bench.note(side, text, color)

    # ------------------------------------------------------------ simulation
    def step(self, now, dt):
        if self.paused:
            self.next_cap = now
            return
        mj, m, d = self.mj, self.model, self.data
        n = max(1, int(round(dt / m.opt.timestep)))
        line = self.line
        for k in range(n):
            line.drive(m.opt.timestep)
            self.sim_t += m.opt.timestep
            for a in self.arms:
                if a.job:
                    i, ts = a.job
                    a.target = a.plan(line.pos(a.k, i)[0], self.sim_t - ts)
                    if self.sim_t - ts > a.PHASES[-1]:
                        a.job = None
                else:
                    a.target = a.ready
                a.ik(d)
            mj.mj_step(m, d)
        for k_, i, where in line.tick(self.sim_t):
            self.ended(k_, i, where, now)
        self.commit(now)
        # the cameras: 30 frames a second each, caught up after a slow frame
        k = 0
        while now >= self.next_cap and k < 4:
            self.capture(self.next_cap if now - self.next_cap < 0.25 else now)
            self.next_cap = max(self.next_cap + 1.0 / CAM_HZ, now - 0.25)
            k += 1
        if k > 1:
            self.frames_late += k - 1

    def capture(self, now):
        """one frame from each of the three cameras, sent to both queues"""
        np, line = self.np, self.line
        i = line.in_view()
        serial = int(line.serial[i]) if i is not None else 0
        if i is not None:
            self.serial_rust[serial] = bool(line.rust[i])
        hl = self.model.vis.headlight
        keep = hl.diffuse.copy(), hl.ambient.copy()
        hl.diffuse[:], hl.ambient[:] = 0.75, 0.38           # the station's ring lights
        imgs = []
        for c in range(3):
            self.r_cam.update_scene(self.data, f"inspect0_{c}", scene_option=self.opt_cam)
            self.r_cam.scene.flags[self.mj.mjtRndFlag.mjRND_SHADOW] = 0
            imgs.append(self.r_cam.render())
        hl.diffuse[:], hl.ambient[:] = keep
        for c, img in enumerate(imgs):
            level, marks = L.cheap_level(img, i is not None)
            flag = line.rust_in_view(i, c)
            if flag:
                self.flag_frames[serial] = self.flag_frames.get(serial, 0) + 1
                if serial not in self.first_rust:
                    self.first_rust[serial] = now
            if now - self.shown_at[c] > 0.12:      # what the dashboard shows: the detector's view, 8 times a second
                self.shown_at[c] = now
                rm = self.worker.rust_mask(img)
                mm = L.mark_mask(img) & ~rm
                shown = img.copy()
                shown[rm] = (shown[rm] * 0.2 + np.array(T.ORANGE) * 0.8).astype(np.uint8)
                shown[mm] = (shown[mm] * 0.45 + np.array(T.TEXT) * 0.55).astype(np.uint8)
                verdict = "corrosion" if int(rm.sum()) >= self.worker.RUST_PIXELS else (
                    "label, no corrosion" if marks >= 60 else ("no marks" if i is not None else "no part"))
                self.last_frame[c] = (shown, level, marks, verdict)
            if self.sim_t < WARMUP and i is None:
                continue
            fid = self.bench.new_fid()
            self.bench.save(fid, img)
            self.bench.submit(fid, c, Frame(now, c, i, serial, flag, level, i is not None), now)

    def commit(self, now):
        """parts reaching the arm: reject those this line's model found corroded in time"""
        line = self.line
        for k, (s, o, arm) in enumerate(zip(self.sides, self.out, self.arms)):
            for i in self.np.nonzero(line.active)[0]:
                serial = int(line.serial[i])
                if line.state[k, i] or serial in o.decided:
                    continue
                x = line.pos(k, i)[0]
                if x < L.COMMIT_X:
                    continue
                if k == 0 and line.rust[i]:
                    self.defective += 1
                found = serial in o.verdict
                if found and (arm.job is None or self.sim_t - arm.job[1] > arm.PHASES[2]):
                    arm.job = (int(i), self.sim_t)
                    arm.pushes += 1
                    o.decided[serial] = "reject"
                elif found:
                    o.decided[serial] = "pass"
                    o.busy.add(serial)
                    self.note(s.key, f"part {serial} found corroded, but the arm was busy", T.RED)
                else:
                    o.decided[serial] = "pass"
                    if line.rust[i]:
                        self.note(s.key, f"part {serial} passed the arm: corrosion not found", T.RED)

    def ended(self, k, i, where, now):
        line, o, s = self.line, self.out[k], self.sides[k]
        bad = bool(line.rust[i])
        serial = int(line.serial[i])
        if where == "bin":
            if bad:
                o.binned_bad += 1
                self.note(s.key, f"part {serial} rejected: corrosion", s.accent)
            else:
                o.binned_good += 1
        else:
            if o.decided.get(serial) == "reject":
                o.missed_push += 1
                self.note(s.key, f"part {serial}: the push missed it", T.RED)
            if bad:
                o.shipped_bad += 1
                o.series.append((now - self.t0, o.shipped_bad))
                o.why.append(dict(serial=serial, face=L.CAMS[int(line.face[i])], label=bool(line.label[i]),
                                  frames_showing=self.flag_frames.get(serial, 0),
                                  analysed_scores=o.flag_scores.get(serial, [])))
                self.events.append((now - self.t0, f"{s.short} shipped corroded part {serial}"))
            else:
                o.shipped_good += 1

    def on_done(self, s, fid, meta, score, t_sub, t_done):
        if not meta.part:
            return
        o = self.out[s.key]
        o.checked.add(meta.serial)
        if meta.flag:
            o.flag_scores.setdefault(meta.serial, []).append(score)
        if score and meta.serial not in o.verdict:
            o.verdict[meta.serial] = t_done
            seen = self.first_rust.get(meta.serial, meta.t)
            if o.decided.get(meta.serial) == "pass":
                o.late.add(meta.serial)
                self.note(s.key, f"part {meta.serial}: corrosion found {t_done - seen:.1f} s late, past the arm",
                          T.RED)
            else:
                o.latency.append(t_done - seen)

    def poll(self, now):
        self.bench.poll(now, self.on_done)

    def key(self, k):
        pg = self.ui.pg
        if k == pg.K_SPACE:
            self.paused = not self.paused

    def draw(self, screen, now):
        self.ui.draw(screen, now)

    # ------------------------------------------------------------ numbers
    def numbers(self, s):
        o = self.out[s.key]
        found = o.binned_bad
        return dict(
            shipped_bad=o.shipped_bad, binned_bad=o.binned_bad, binned_good=o.binned_good,
            shipped_good=o.shipped_good, found=found,
            flag_pct=self.bench.flag_pct(s),
            median=statistics.median(o.latency) if o.latency else None,
            late=len(o.late), busy=len(o.busy), missed_push=o.missed_push,
        )

    def pin_state(self, k):
        """per pool slot: 0 nothing, 1 found (to be rejected or rejected), 2 corroded and passed unfound"""
        np, line, o = self.np, self.line, self.out[k]
        out = np.zeros(L.POOL, np.int8)
        for i in np.nonzero(line.active)[0]:
            if not line.rust[i]:
                continue
            serial = int(line.serial[i])
            if o.decided.get(serial) == "reject":
                out[i] = 1
            elif serial in o.decided:
                out[i] = 2
            elif serial in o.verdict:
                out[i] = 1
        return out

    def state(self):
        d, line = self.data, self.line
        return dict(t=time.time() - self.t0, qpos=d.qpos.copy(), active=line.active.copy(), rust=line.rust.copy(),
                    label=line.label.copy(), marks=line.marks.copy(), face=line.face.copy(), pins=self.np.stack([self.pin_state(0),
                                                                                           self.pin_state(1)]))

    def summary(self):
        b = self.bench
        out = dict(act="line", against=self.args.against, overflow=self.args.overflow, seed=self.args.seed,
                   frames=b.submitted, flag_frames=b.flag_submitted, capacity=CAPACITY, pool=POOL,
                   model_ms=MODEL_MS, cam_hz=CAM_HZ, frames_late=self.frames_late, parts=self.line.count,
                   defective_at_arm=self.defective, rust_share=self.args.rust, events=self.events,
                   hist=[(round(h[0], 2), h[1], [round(v, 2) for v in h[2]], h[3]) for h in b.hist], sides=[])
        for s in self.sides:
            n = self.numbers(s)
            dd = b.summary(s)
            dd.update(n)
            dd["series"] = self.out[s.key].series
            dd["latency"] = [round(v, 3) for v in self.out[s.key].latency]
            dd["why_shipped"] = self.out[s.key].why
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
            T.Chart(self.t, (x0 + cw + 16, y0, cw, ch), "Frames showing corrosion analysed",
                    "% of all such frames so far"),
            T.Chart(self.t, (x0, y0 + ch + 16, cw, ch), "Corroded parts shipped", "count, as they reach the crate"),
            T.Chart(self.t, (x0 + cw + 16, y0 + ch + 16, cw, ch), "Camera to verdict, corroded parts",
                    "log scale, dashed line: median"),
        ]

    def draw(self, surf, now):
        d = self.d
        surf.fill(T.BG)
        self.parts.header(surf, f"Inspection line  ·  Quicx against {d.sides[1].title}",
                          "Both lines get the same parts and the same frames. Each Panda rejects the parts its "
                          f"queue's model found corroded, if it knows in time. Same {CAPACITY}-frame limit.", now,
                          "paused" if d.paused else f"{d.line.count} parts so far",
                          "space pause   F full screen   Q quit")
        self.view(surf, now)
        self.draw_charts(surf, now)
        for i, s in enumerate(d.sides):
            self.card(surf, s, self.CARDS[i], now)

    # ------------------------------------------------------------ 3D
    def overlays(self, scn):
        d, mj, np = self.d, self.d.mj, self.d.np
        line = d.line
        eye = np.eye(3).flatten()
        for k in range(2):
            pins = d.pin_state(k)
            for i in np.nonzero(pins)[0]:
                if scn.ngeom >= scn.maxgeom:
                    return
                x, y, z = line.pos(k, i)
                if line.state[k, i] == 1 or z < L.BELT_Z - 0.05:
                    continue
                col = (1.0, 0.34, 0.0, 1.0) if pins[i] == 1 else (0.95, 0.42, 0.36, 1.0)
                g = scn.geoms[scn.ngeom]
                mj.mjv_initGeom(g, mj.mjtGeom.mjGEOM_SPHERE, np.array([0.018, 0, 0]),
                                np.array([x, y, z + 0.12]), eye, np.array(col, np.float32))
                g.emission = 0.6
                scn.ngeom += 1

    def project(self, p):
        """world point -> pixel in the 3D view"""
        np, c = self.d.np, self.d.cam
        az, el = math.radians(c.azimuth), math.radians(c.elevation)
        fwd = np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])
        eye = np.array(c.lookat) - c.distance * fwd
        right = np.cross(fwd, [0, 0, 1])
        right /= np.linalg.norm(right)
        up = np.cross(right, fwd)
        v = np.asarray(p) - eye
        z = v @ fwd
        th = math.tan(math.radians(self.d.model.vis.global_.fovy) / 2)
        x = (v @ right) / (z * th) * (self.d.view_h / self.d.view_w)
        y = (v @ up) / (z * th)
        return (self.VIEW[0] + (x + 1) / 2 * self.VIEW[2], self.VIEW[1] + (1 - y) / 2 * self.VIEW[3])

    def view(self, surf, now):
        pg, d, t = self.pg, self.d, self.t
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

        # name each line where it starts
        for k, sd in enumerate(d.sides):
            x, y = self.project((L.BELT_X0 + 0.15, L.LINES_Y[k] - L.BELT_HW - 0.02, L.BELT_Z))
            tag = f"{sd.short} line"
            t.pill(surf, tag, (int(x), int(y) + 8), sd.accent if k == 0 else T.TEXT, T.ON_ORANGE, "topleft",
                   "l12", (9, 4))

        el = now - d.t0
        chip = pg.Rect(rect.x + 16, rect.y + 16, 540, 74)
        t.glass(surf, chip)
        pg.draw.circle(surf, T.DIM if d.paused else T.ORANGE, (chip.x + 16, chip.y + 18), 4)
        t.caps(surf, f"{stage.clock(el)}   {d.bench.rate_in(now):.0f} frames/s in, {1000 / MODEL_MS:.0f}/s analysed "
                     f"per queue   {d.line.count} parts   {d.bench.submitted:,} frames",
               T.TEXT, (chip.x + 28, chip.y + 11))
        t.text(surf, "orange pins: corroded parts the line's model found (the arm rejects them)", "b13", T.MUTED,
               (chip.x + 14, chip.y + 32))
        t.text(surf, "red pins: corroded parts that passed the arm unfound: they will be shipped", "b13", T.MUTED,
               (chip.x + 14, chip.y + 51))

        self.camera(surf, rect)
        self.parts.logbox(surf, rect, now)
        if d.paused:
            t.display(surf, "Paused", "d44", T.WHITE, (rect.centerx, rect.y + 70), "center")

    def camera(self, surf, rect):
        pg, d, t = self.pg, self.d, self.t
        pr = pg.Rect(rect.right - 16 - 528, rect.y + 16, 528, 206)
        t.glass(surf, pr, 225)
        t.caps(surf, "inspection station, three cameras, both lines", T.TEXT, (pr.x + 12, pr.y + 11))
        for c in range(3):
            fr = pg.Rect(pr.x + 10 + c * 172, pr.y + 34, 164, 109)
            f = d.last_frame[c]
            if f is None:
                continue
            img, level, marks, verdict = f
            hh, ww = img.shape[:2]
            cs = pg.image.frombuffer(img.tobytes(), (ww, hh), "RGB")
            surf.blit(pg.transform.smoothscale(cs, fr.size), fr)
            t.pill(surf, f"level {level}", (fr.right - 4, fr.y + 4), T.level_color(level),
                   T.ON_ORANGE if level >= 10 else T.TEXT, "topright", "l11", (6, 2))
            t.caps(surf, L.CAMS[c], T.MUTED, (fr.x, fr.bottom + 6), font="l11")
            bad = verdict == "corrosion"
            t.text(surf, verdict, "bm14" if bad else "b13", T.ORANGE if bad else T.BODY, (fr.x, fr.bottom + 21))
        t.text(surf, "orange: what the model calls corrosion.  light: marks the cheap check counts.", "b13",
               T.MUTED, (pr.x + 12, pr.bottom - 24))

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
            top = max(4, max((o.shipped_bad for o in d.out), default=0) + 1)
            for v in sorted({0, top // 2, top}):
                ch.hline(s, v / top, str(v))
            ends = []
            for k, sd in enumerate(d.sides):
                o = d.out[k]
                pts, y = [(0, ch.Y(0))], 0
                for tt, n in o.series:
                    x = ch.X(min(tt, t1) / t1)
                    pts += [(x, ch.Y(y / top)), (x, ch.Y(n / top))]
                    y = n
                pts.append((ch.X(min(now - d.t0, t1) / t1), ch.Y(y / top)))
                ch.line(s, pts, sd.accent)
                ends.append((f"{y} shipped", sd.accent, pts[-1]))
            ch.end_labels(ends)
            self.parts.time_axis(ch, t1)
            ch.end(s)

        ch = self.charts[3]
        s = ch.begin(now)
        if s is not None:
            lo, hi = 0.05, 10.0

            def ly(v):
                return math.log10(max(lo, min(hi, v)) / lo) / math.log10(hi / lo)
            for v, lab in ((0.1, "0.1 s"), (1, "1 s"), (10, "10 s")):
                ch.hline(s, ly(v), lab)
            arm_s = (L.COMMIT_X - L.CAM_X) / L.SPEED
            y = ch.Y(ly(arm_s))
            pg.draw.line(s, T.RED, (0, y), (s.get_width(), y), ch.SS)
            ch.label(f"part reaches the arm: {arm_s:.1f} s", "m11", T.RED, (s.get_width(), y - 3 * ch.SS))
            for k in (1, 0):
                o, col = d.out[k], d.sides[k].accent
                n = len(o.latency)
                for j, v in enumerate(o.latency):
                    pg.draw.circle(s, col, (ch.X((j + 0.5) / max(n, 1)), ch.Y(ly(v))), 4 * ch.SS)
                if o.latency:
                    med = statistics.median(o.latency)
                    yy = ch.Y(ly(med))
                    for xx in range(0, s.get_width(), 14 * ch.SS):
                        pg.draw.line(s, col, (xx, yy), (xx + 7 * ch.SS, yy), ch.SS)
            ch.labels.append(("each corroded part found, in order", "m11", T.DIM, (ch.plot.x, ch.plot.bottom + 4),
                              "topleft"))
            ch.end(s)

        for c in self.charts:
            c.draw(surf)

    # ------------------------------------------------------------ cards
    def card(self, surf, s, rect, now):
        d = self.d
        n = d.numbers(s)
        bad_done = n["shipped_bad"] + n["binned_bad"]
        pill = None
        if s.key == 0 and bad_done >= 3:
            other = d.numbers(d.sides[1])
            pill = f"{n['shipped_bad']} corroded parts shipped, {d.sides[1].short}: {other['shipped_bad']}"
        kpis = [
            ("corroded, shipped", f"{n['shipped_bad']}"),
            ("corroded, rejected", f"{n['binned_bad']}/{bad_done}" if bad_done else "–"),
            ("corrosion frames seen", f"{n['flag_pct']:.0f}%"),
            ("camera to verdict", "–" if n["median"] is None else f"{n['median']:.2f} s"),
        ]
        b = d.bench
        fw = sum(1 for _, f in s.waiting.values() if f)
        rows = [("all frames", b.submitted, s.analysed, b.waiting(s), s.lost, s.lost_flag),
                ("corrosion", b.flag_submitted, s.analysed_flag, fw, s.lost_flag, None)]
        self.parts.card(surf, s, rect, now, self.belt, kpis, rows, pill)

    def belt(self, surf, s, m, now):
        """the line from above, camera to crate: every part, coloured by what this
        line knows about it"""
        pg, d, t, np = self.pg, self.d, self.t, self.d.np
        t.panel(surf, m, T.WELL)
        t.caps(surf, "the line  ·  camera to crate", T.MUTED, (m.x + 12, m.y + 10), font="l11")
        k, line, o = s.key, d.line, d.out[s.key]
        x0, x1 = L.BELT_X0, L.BELT_X1 + 0.5
        band = pg.Rect(m.x + 14, m.y + 56, m.w - 28, 28)

        def X(x):
            return band.x + (x - x0) / (x1 - x0) * band.w
        pg.draw.rect(surf, T.BG3, (band.x, band.y, X(L.BELT_X1) - band.x, band.h), border_radius=2)
        for xx, lab in ((L.CAM_X, "camera"), (L.PUSH_X, "arm")):
            pg.draw.line(surf, T.LINE_STRONG, (X(xx), band.y - 14), (X(xx), band.bottom + 4))
            t.caps(surf, lab, T.DIM, (X(xx), band.y - 16), "bottomleft", font="l11")
        crate = pg.Rect(X(L.BELT_X1) + 8, band.y, band.right - X(L.BELT_X1) - 8, band.h)
        pg.draw.rect(surf, T.BG3, crate, 1, border_radius=2)
        t.caps(surf, "crate", T.DIM, (crate.x, band.y - 16), "bottomleft", font="l11")
        for i in np.nonzero(line.active)[0]:
            if line.state[k, i]:
                continue
            x = line.pos(k, i)[0]
            if x < x0:
                continue
            serial = int(line.serial[i])
            r = pg.Rect(0, 0, 13, 13)
            r.center = (X(x), band.centery)
            if serial in o.verdict:
                pg.draw.rect(surf, s.accent if k == 0 else T.TEXT, r, border_radius=2)
            elif line.rust[i] and serial in o.decided:
                pg.draw.rect(surf, T.RED, r, 2, border_radius=2)
            elif serial in o.checked:
                pg.draw.rect(surf, T.MUTED, r, 1, border_radius=2)
            else:
                pg.draw.rect(surf, T.DIM, r, 1, border_radius=2)
        n = d.numbers(s)
        y = band.bottom + 10
        t.caps(surf, "reject bin", T.MUTED, (m.x + 14, y), font="l11")
        t.text(surf, f"{n['binned_bad']} corroded", "mm13", T.TEXT, (m.x + 14, y + 15))
        t.text(surf, f"{n['binned_good']} good", "mm13", T.TEXT, (m.x + 14, y + 31))
        t.caps(surf, "shipped", T.MUTED, (m.x + 150, y), font="l11")
        t.text(surf, f"{n['shipped_bad']} corroded", "mm13", T.RED if n["shipped_bad"] else T.TEXT, (m.x + 150, y + 15))
        t.text(surf, f"{n['shipped_good']} good", "mm13", T.TEXT, (m.x + 150, y + 31))
        fill = pg.Rect(m.x + 14, m.bottom - 22, 8, 8)
        pg.draw.rect(surf, s.accent if k == 0 else T.TEXT, fill, border_radius=1)
        t.text(surf, "found corroded", "b13", T.MUTED, (fill.right + 6, fill.y - 4))
        r2 = pg.Rect(m.x + 124, m.bottom - 22, 8, 8)
        pg.draw.rect(surf, T.RED, r2, 2, border_radius=1)
        t.text(surf, "corroded, passed unfound", "b13", T.MUTED, (r2.right + 6, r2.y - 4))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    stage.common_args(ap)
    ap.add_argument("--rust", type=float, default=L.RUST_P, help="share of parts with corrosion")
    args = ap.parse_args()
    stage.run(lambda pygame: Demo(args, pygame), args, "Quicx live demo: inspection line")


if __name__ == "__main__":
    main()
