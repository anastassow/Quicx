"""Quicx live demo: a field rover, Quicx against RabbitMQ, one window.

A rover drives a field in MuJoCo. Its two side cameras make 30 frames a second;
the plant model on each worker analyses 8. Every frame goes to two queues with
the same 146-frame limit and the same learned value level:

  Quicx      admission = value: evicts the least valuable waiting frame
  RabbitMQ   classic priority queue, x-max-length, overflow drop-head (its default)

Levels are learned on the producer side from the worker's results (recent share
of sick frames per camera, plus a probe every 0.5 s); both queues get the same
ones. S sends a level-15 STOP through both full queues.

    python3 run_demo.py --quicx ./quicxd                        # against RabbitMQ on localhost
    python3 run_demo.py --quicx ./quicxd --overflow reject-publish
    python3 run_demo.py --quicx ./quicxd --against refuse       # no RabbitMQ: quicx with admission = refuse
"""
import argparse
import math
import os
import statistics
import sys
import time
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import stage   # noqa: E402  (the queues, their bookkeeping, shared dashboard parts, the loop)
import theme as T   # noqa: E402  (colours, fonts, drawing helpers)
from stage import clock   # noqa: E402

# ---------------------------------------------------------------- settings
CAM_HZ = 15              # per camera, two cameras
MODEL_MS = 125           # one worker per queue: 8 frames/s
POOL = "80K"             # quicx's whole queue budget
TAU = 1.5                # s, how fast the learned share forgets
PROBE_EVERY = 0.5        # s, one probe frame per camera
LEARN_WINDOW = 30.0      # s of history on the learned-value chart
CAPACITY = stage.capacity(POOL, 112)

DOT_DONE = T.mix(T.WELL, T.MUTED, 0.7)        # map: analysed, healthy
DOT_PASSED = T.mix(T.WELL, T.MUTED, 0.38)      # map: passed, never analysed
DOT_AHEAD = T.mix(T.WELL, T.MUTED, 0.26)       # map: not reached yet

# kept for older scripts
BG, ORANGE, OTHER, TEXT, MUTED, DIM, GRID = T.BG, T.ORANGE, T.OTHER, T.TEXT, T.MUTED, T.DIM, T.GRID
find_quicx = stage.find_quicx


# ---------------------------------------------------------------- learning
class Learner:
    """What is a frame from this camera worth right now? Estimated from the
    worker's scores, dated by when each frame was submitted, with spaced probes
    so a camera that looked healthy is still looked at."""

    def __init__(self):
        self.obs = [deque(), deque()]
        self.next_probe = [0.0, 0.0]
        self.on = True
        self.last = [(8, False), (8, False)]
        self.est = [0.0, 0.0]

    def update(self, cam, t_sub, score):
        self.obs[cam].append((t_sub, score))

    def share(self, cam, now):
        q = self.obs[cam]
        while q and now - q[0][0] > 8 * TAU:
            q.popleft()
        sw = s = 0.0
        for t, sc in q:
            w = math.exp(-(now - t) / TAU)
            sw += w
            s += w * sc
        return s / sw if sw > 0.05 else 0.0

    def level(self, cam, now):
        self.est[cam] = self.share(cam, now)
        if not self.on:
            self.last[cam] = (8, False)
            return 8
        if now >= self.next_probe[cam]:
            self.next_probe[cam] = now + PROBE_EVERY
            self.last[cam] = (13, True)
            return 13
        lv = 2 + int(round(10 * self.est[cam]))
        self.last[cam] = (lv, False)
        return lv


class Frame:
    """what the producer knows about one frame it sent"""
    __slots__ = ("cam", "t", "vis", "flag", "season", "level")

    def __init__(self, cam, t, vis, flag, season, level):
        self.cam, self.t, self.vis, self.flag, self.season, self.level = cam, t, vis, flag, season, level


class FieldState:
    """per queue: what its worker found in this field"""

    def __init__(self, n):
        import numpy as np
        self.state = np.zeros(n, np.uint8)   # 0 nothing, 1 analysed healthy, 2 found sick
        self.flash = np.full(n, -1e9)


class Finds:
    """per queue, over all fields: the patches found and how long each took"""

    def __init__(self):
        self.patches = set()
        self.delays = []                # s from a patch coming into view to the first sick frame found in it
        self.at = []                    # (s since start, delay) per patch found
        self.sick_fast = 0              # sick frames analysed within 1 s of the camera


# ---------------------------------------------------------------- the app
class Demo:
    def __init__(self, args, pygame):
        import mujoco
        import numpy as np
        import qxp
        import scene
        import worker

        self.np, self.mj, self.qxp, self.scene, self.worker = np, mujoco, qxp, scene, worker
        self.args = args

        self.model = mujoco.MjModel.from_xml_string(scene.build_mjcf())
        self.data = mujoco.MjData(self.model)
        self.field = scene.Field(self.model)
        self.path = scene.Path()
        self.season = 0
        self.field.new_season(self.model, args.seed)
        self.wheel_q = [self.model.jnt_qposadr[mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_JOINT, f"j{i}")]
                        for i in range(4)]

        rs = args.render_scale
        self.view_w, self.view_h = 1136, 610
        self.r_main = mujoco.Renderer(self.model, int(self.view_h * rs), int(self.view_w * rs))
        self.r_cam = mujoco.Renderer(self.model, 176, 192)
        self.cam = mujoco.MjvCamera()
        self.cam.distance, self.cam.elevation = 4.5, -27
        self.cam_az = None
        # the main view shows every plant group; a side camera only the rows
        # beside the rover, without shadows: 2 ms a frame instead of 32
        self.opt_main = mujoco.MjvOption()
        self.opt_main.geomgroup[:5] = 1
        self.opt_cam = mujoco.MjvOption()
        self.frames_late = 0

        n = self.field.n
        self.bench = stage.Bench(args, POOL, unit="frame", flag="sick", detector="leaf", model_ms=MODEL_MS)
        self.bench.on_command = self.on_command
        self.sides = self.bench.sides
        self.found = [FieldState(n) for _ in self.sides]
        self.finds = [Finds() for _ in self.sides]

        self.learner = Learner()
        self.first_seen = np.full(n, np.nan)
        self.patch_seen = {}           # (season, patch) -> time it first came into view
        self.s = 0.0                   # distance along the path
        self.halted = False
        self.paused = False
        self.t0 = self.bench.t0
        self.next_cap = [self.t0, self.t0 + 0.5 / CAM_HZ]
        self.last_frame = [None, None]     # (image with the detector's pixels marked, share of sick pixels)
        self.truth = [0.0, 0.0]            # share of frames with disease in view, faded like the learner
        self.truth_t = [self.t0, self.t0]
        self.learn_hist = [deque(), deque()]   # per camera: (t, estimate, truth, level, probe)
        self.logged_level = [8, 8]
        self.logged_at = [0.0, 0.0]
        self.banner = None
        self.events = []                   # (t, what) for the video
        self.ui = UI(self, pygame)
        self.parts = self.ui.parts
        self.note(None, f"field 1: {len(self.field.patches)} disease patches", T.MUTED)

    def note(self, side, text, color):
        self.bench.note(side, text, color)

    def key(self, k):
        pg = self.ui.pg
        if k == pg.K_s:
            self.send_command()
        elif k == pg.K_l:
            self.toggle_learning()
        elif k == pg.K_r:
            self.s = (int(self.s // self.path.length) + 1) * self.path.length
            self.new_season()
        elif k == pg.K_SPACE:
            self.paused = not self.paused

    def draw(self, screen, now):
        self.ui.draw(screen, now)

    def state(self):
        """one row of the state log, for film.py"""
        np = self.np
        now = time.time()
        passed = ~np.isnan(self.first_seen) & (now - np.nan_to_num(self.first_seen, nan=now) > 1.0)
        return dict(t=now - self.t0, mocap_pos=self.data.mocap_pos[0].copy(), mocap_quat=self.data.mocap_quat[0].copy(),
                    s=self.s, season=self.season, found=self.found[0].state == 2,
                    missed=self.field.sick & passed & (self.found[0].state != 2),
                    levels=np.array([self.learner.last[c][0] for c in (0, 1)]),
                    probes=np.array([self.learner.last[c][1] for c in (0, 1)]),
                    learning=self.learner.on, halted=self.halted or self.paused)

    # ------------------------------------------------------------ simulation
    def step(self, now, dt):
        if not self.paused and not self.halted:
            s_new = self.s + self.scene.SPEED * dt
            if int(s_new // self.path.length) != int(self.s // self.path.length):
                self.new_season()
            self.s = s_new
        x, y, yaw = self.path.at(self.s)
        d = self.data
        d.mocap_pos[0] = [x, y, 0]
        d.mocap_quat[0] = [math.cos(yaw / 2), 0, 0, math.sin(yaw / 2)]
        for a in self.wheel_q:
            d.qpos[a] = self.s / 0.11
        self.mj.mj_forward(self.model, d)
        self.pose = (x, y, yaw)

        if self.paused or self.halted:          # a stopped rover stops its cameras too
            self.next_cap = [now, now + 0.5 / CAM_HZ]
            return
        for c in (0, 1):
            # catch up when a slow frame made the loop late, so the cameras
            # really deliver CAM_HZ each; past 0.25 s behind, frames are skipped
            k = 0
            while now >= self.next_cap[c] and k < 4:
                self.capture(c, self.next_cap[c] if now - self.next_cap[c] < 0.25 else now)
                self.next_cap[c] = max(self.next_cap[c] + 1.0 / CAM_HZ, now - 0.25)
                k += 1
            if k > 1:
                self.frames_late += k - 1

    def new_season(self):
        self.season += 1
        self.field.new_season(self.model, self.args.seed + self.season)
        self.first_seen[:] = self.np.nan
        self.found = [FieldState(self.field.n) for _ in self.sides]
        self.events.append((time.time() - self.t0, f"field {self.season + 1}"))
        self.note(None, f"field {self.season + 1}: {len(self.field.patches)} disease patches", T.MUTED)

    def capture(self, c, now):
        np = self.np
        vis = self.scene.visible(self.field, *self.pose, c)
        sick = bool(self.field.sick[vis].any())
        if True:
            o = self.opt_cam
            o.geomgroup[:] = 0
            o.geomgroup[0] = 1
            for g in self.scene.near_groups(self.pose[1]):
                o.geomgroup[g] = 1
            self.r_cam.update_scene(self.data, ("cam_left", "cam_right")[c], scene_option=o)
            self.r_cam.scene.flags[self.mj.mjtRndFlag.mjRND_SHADOW] = 0
            img = self.r_cam.render()[:136]      # the bottom of the view is the rover's own wheels
        fid = self.bench.new_fid()
        self.bench.save(fid, img)

        # what the model sees: the same detector the workers run, its pixels marked
        mask = self.worker.sick_mask(img)
        shown = img.copy()
        shown[mask] = (shown[mask] * 0.25 + np.array(T.ORANGE) * 0.75).astype(np.uint8)
        self.last_frame[c] = (shown, float(mask.mean()))

        for p in vis:
            if np.isnan(self.first_seen[p]):
                self.first_seen[p] = now
            pid = self.field.patch_of[p]
            if pid >= 0 and (self.season, pid) not in self.patch_seen:
                self.patch_seen[(self.season, int(pid))] = now
        level = self.learner.level(c, now)
        w = math.exp(-(now - self.truth_t[c]) / TAU)
        self.truth[c] = w * self.truth[c] + (1 - w) * sick
        self.truth_t[c] = now
        probe = self.learner.last[c][1]
        h = self.learn_hist[c]
        h.append((now, self.learner.est[c], self.truth[c], level, probe))
        while h and now - h[0][0] > LEARN_WINDOW + 2:
            h.popleft()
        if self.learner.on and not probe and abs(level - self.logged_level[c]) >= 5 and now - self.logged_at[c] > 2:
            self.logged_level[c], self.logged_at[c] = level, now
            self.note(None, f"{('left', 'right')[c]} camera: sick share {self.learner.est[c]:.2f}, "
                            f"frames now level {level}", T.ORANGE_BRIGHT)

        self.bench.submit(fid, c, Frame(c, now, vis, sick, self.season, level), now)

    def send_command(self):
        go = self.halted
        self.bench.command(self.qxp.KIND_GO if go else self.qxp.KIND_STOP, "GO" if go else "STOP")
        self.events.append((time.time() - self.t0, "GO sent" if go else "STOP sent"))

    def on_command(self, s, kind, t_sub, t_done, now):
        qxp = self.qxp
        word = "STOP" if kind == qxp.KIND_STOP else "GO"
        ms = (t_done - t_sub) * 1000
        s.stop_note = (f"{word} delivered in {ms:.0f} ms", True, now)
        self.note(s.key, f"{word} delivered through the full queue in {ms:.0f} ms", s.accent)
        self.events.append((now - self.t0, f"{s.short} {word} delivered {ms:.0f} ms"))
        if s.key == 0:
            self.halted = kind == qxp.KIND_STOP
            self.banner = (word, t_done - t_sub, now)

    def toggle_learning(self):
        self.learner.on = not self.learner.on
        self.note(None, "learned value on" if self.learner.on else "learned value off: every frame gets level 8",
                  T.ORANGE_BRIGHT if self.learner.on else T.MUTED)

    # ------------------------------------------------------------ results
    def poll(self, now):
        self.bench.poll(now, self.on_done)

    def on_done(self, s, fid, meta, score, t_sub, t_done):
        now = time.time()
        if s.key == 0:
            self.learner.update(meta.cam, t_sub, score)
        if meta.season != self.season:
            return
        fd = self.finds[s.key]
        if meta.flag and t_done - meta.t < 1.0:
            fd.sick_fast += 1
        fs = self.found[s.key]
        fs.flash[meta.vis] = now
        for p in meta.vis:
            if score and self.field.sick[p]:
                if fs.state[p] != 2:
                    fs.state[p] = 2
                    key = (meta.season, int(self.field.patch_of[p]))
                    if key not in fd.patches:
                        fd.patches.add(key)
                        delay = t_done - self.patch_seen.get(key, meta.t)
                        fd.delays.append(delay)
                        fd.at.append((t_done - self.t0, delay))
                        self.note(s.key, f"found patch {len(fd.patches)}, "
                                         f"{delay:.1f} s after it came into view", s.accent)
            elif fs.state[p] == 0:
                fs.state[p] = 1

    # ------------------------------------------------------------ numbers
    def numbers(self, s):
        fd = self.finds[s.key]
        return dict(
            sick_pct=self.bench.flag_pct(s),
            fast=100.0 * fd.sick_fast / max(1, self.bench.flag_submitted),
            found=len(fd.patches), seen=len(self.patch_seen),
            median=statistics.median(fd.delays) if fd.delays else None,
            lost=s.lost, lost_sick=s.lost_flag,
        )

    def summary(self):
        b = self.bench
        out = dict(act="rover", against=self.args.against, overflow=self.args.overflow, seed=self.args.seed,
                   frames=b.submitted, sick_frames=b.flag_submitted, capacity=CAPACITY, pool=POOL,
                   model_ms=MODEL_MS, cam_hz=2 * CAM_HZ, frames_late=self.frames_late,
                   patches_seen=len(self.patch_seen), events=self.events,
                   hist=[(round(h[0], 2), h[1], [round(v, 2) for v in h[2]], h[3]) for h in b.hist],
                   sides=[])
        for s in self.sides:
            n = self.numbers(s)
            d = b.summary(s)
            d.update(sick_pct=round(n["sick_pct"], 2), sick_fast_pct=round(n["fast"], 2),
                     patches_found=n["found"], median_find=n["median"],
                     finds=[(round(a, 2), round(c, 3)) for a, c in self.finds[s.key].at])
            out["sides"].append(d)
        return out

    def close(self):
        self.bench.close()


# ---------------------------------------------------------------- drawing
class UI:
    """The dashboard, 1920 x 1080: the 3D view and four charts on the left, one
    card per queue on the right."""

    M = 24                       # outer margin
    VIEW = (24, 80, 1136, 610)
    CARDS = [(1176, 80, 720, 480), (1176, 576, 720, 480)]

    def __init__(self, demo, pygame):
        self.d, self.pg = demo, pygame
        self.parts = stage.Parts(pygame, demo.bench)
        self.t = self.parts.t
        x0, y0 = 24, 706
        cw, ch = 560, 167
        self.charts = [
            T.Chart(self.t, (x0, y0, cw, ch), "Memory of the whole process",
                    f"{demo.qxp.MEMORY_MEASURE}, log scale"),
            T.Chart(self.t, (x0 + cw + 16, y0, cw, ch), "Sick frames analysed", "% of all sick frames so far"),
            T.Chart(self.t, (x0, y0 + ch + 16, cw, ch), "Learned value per camera",
                    f"line: learned   area: true share   ticks: probes   {LEARN_WINDOW:.0f} s"),
            T.Chart(self.t, (x0 + cw + 16, y0 + ch + 16, cw, ch), "Time to find each patch",
                    "log scale, dashed line: median"),
        ]

    # ------------------------------------------------------------
    def draw(self, surf, now):
        d = self.d
        surf.fill(T.BG)
        state = "paused" if d.paused else ("stopped" if d.halted else "driving")
        self.parts.header(surf, f"Field rover  ·  Quicx against {d.sides[1].title}",
                          f"Both queues get the same frames, the same learned value levels and the same "
                          f"{CAPACITY}-frame limit. Only the queue differs.", now,
                          f"field {d.season + 1}  ·  {state}",
                          "S stop/go   L learning   R new field   space pause   F full screen   Q quit")
        self.view(surf, now)
        self.draw_charts(surf, now)
        for i, s in enumerate(d.sides):
            self.card(surf, s, self.CARDS[i], now)

    # ------------------------------------------------------------ the 3D view
    def overlays(self, scn):
        """the cameras' footprints on the ground, brighter for a higher learned
        level, and a pin over every plant Quicx found sick (red: passed, missed)"""
        d, mj, np = self.d, self.d.mj, self.d.np
        x, y, yaw = d.pose
        c, s = math.cos(yaw), math.sin(yaw)
        R = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], float).flatten()
        eye = np.eye(3).flatten()

        def add(kind, size, pos, mat, rgba, emission):
            if scn.ngeom >= scn.maxgeom:
                return
            g = scn.geoms[scn.ngeom]
            mj.mjv_initGeom(g, kind, np.asarray(size, float), np.asarray(pos, float), mat,
                            np.asarray(rgba, np.float32))
            g.emission = emission
            scn.ngeom += 1

        if not (d.paused or d.halted):
            for cam in (0, 1):
                lv, probe = d.learner.last[cam]
                side = 1 if cam == 0 else -1
                cx, cy = x + side * 0.55 * -s, y + side * 0.55 * c
                if d.learner.on:
                    a = 0.95 if probe else 0.12 + 0.6 * lv / 15
                    col = (*[v / 255 for v in T.level_color(lv)], min(0.75, a))
                else:
                    col = (0.63, 0.69, 0.73, 0.22)
                add(mj.mjtGeom.mjGEOM_BOX, [0.5, 0.3, 0.003], [cx, cy, 0.032], R, col, 0.5)

        s0 = d.found[0]
        f = d.field
        for i in np.nonzero(f.sick)[0]:
            px, py = f.pos[i]
            if s0.state[i] == 2:
                add(mj.mjtGeom.mjGEOM_SPHERE, [0.026, 0, 0], [px, py, 0.36], eye, (1.0, 0.34, 0.0, 1.0), 0.7)
            elif not np.isnan(d.first_seen[i]) and time.time() - d.first_seen[i] > 1.0:
                add(mj.mjtGeom.mjGEOM_SPHERE, [0.02, 0, 0], [px, py, 0.36], eye, (0.95, 0.42, 0.36, 1.0), 0.4)

    def view(self, surf, now):
        pg, d, t = self.pg, self.d, self.t
        x, y, yaw = d.pose
        az = math.degrees(yaw) + 150
        if d.cam_az is None:
            d.cam_az = az
        d.cam_az += ((az - d.cam_az + 180) % 360 - 180) * 0.04
        d.cam.azimuth = d.cam_az
        la = d.cam.lookat
        la[:] = [la[0] + (x - la[0]) * 0.15, la[1] + (y - la[1]) * 0.15, 0.0]   # rover above the panels
        if d.args.no_view:
            img = d.np.zeros((d.view_h, d.view_w, 3), d.np.uint8)
        else:
            d.r_main.update_scene(d.data, d.cam, scene_option=d.opt_main)
            self.overlays(d.r_main.scene)
            img = d.r_main.render()
        h, w = img.shape[:2]
        s = pg.image.frombuffer(img.tobytes(), (w, h), "RGB")
        if (w, h) != (d.view_w, d.view_h):
            s = pg.transform.smoothscale(s, (d.view_w, d.view_h))
        rect = pg.Rect(self.VIEW)
        surf.blit(s, rect)
        pg.draw.rect(surf, T.LINE_STRONG, rect, 1)

        # top left: run state and what the marks in the field mean
        el = now - d.t0
        chip = pg.Rect(rect.x + 16, rect.y + 16, 500, 74)
        t.glass(surf, chip)
        pg.draw.circle(surf, T.DIM if (d.paused or d.halted) else T.ORANGE, (chip.x + 16, chip.y + 18), 4)
        t.caps(surf, f"{clock(el)}   field {d.season + 1}   {d.bench.rate_in(now):.0f} frames/s in, "
                     f"{1000 / MODEL_MS:.0f}/s analysed per queue   {d.bench.submitted:,} so far",
               T.TEXT, (chip.x + 28, chip.y + 11))
        t.text(surf, "ground patches: what each camera sees, brighter = higher learned level", "b13", T.MUTED,
               (chip.x + 14, chip.y + 32))
        t.text(surf, "orange pins: sick plants Quicx found   red pins: passed, not found", "b13", T.MUTED,
               (chip.x + 14, chip.y + 51))

        # top right: learned value on or off
        on = d.learner.on
        lr = pg.Rect(0, 0, 240, 34)
        lr.topright = (rect.right - 16, rect.y + 16)
        t.glass(surf, lr)
        t.caps(surf, "learned value", T.TEXT, (lr.x + 14, lr.centery), "midleft")
        t.pill(surf, "on" if on else "off", (lr.right - 10, lr.centery), T.ORANGE if on else T.LINE_STRONG,
               T.ON_ORANGE if on else T.MUTED, "midright")

        self.cameras(surf, rect, on)
        self.logbox(surf, rect, now)

        if d.paused:
            t.display(surf, "Paused", "d44", T.WHITE, (rect.centerx, rect.y + 70), "center")
        if (d.banner and now - d.banner[2] < 4.0) or d.halted:
            word = "Stopped" if d.halted else "Moving again"
            ms = d.banner[1] * 1000 if d.banner else 0
            box = pg.Rect(0, 0, 560, 92)
            box.midtop = (rect.centerx + 40, rect.y + 92)
            t.glass(surf, box, 225)
            pg.draw.rect(surf, T.ORANGE if d.halted else T.LINE_STRONG, (box.x, box.y, 4, box.h))
            t.display(surf, word, "d44", T.ORANGE if d.halted else T.TEXT, (box.x + 22, box.y + 10))
            t.text(surf, f"a level-15 command through the full Quicx queue in {ms:.0f} ms", "b15", T.BODY,
                   (box.x + 22, box.y + 60))

    def cameras(self, surf, rect, on):
        pg, d, t = self.pg, self.d, self.t
        for c in (0, 1):
            pr = pg.Rect(rect.x + 16 + c * 262, rect.bottom - 16 - 230, 250, 230)
            t.glass(surf, pr, 225)
            lv, probe = d.learner.last[c]
            t.caps(surf, ("left camera", "right camera")[c], T.TEXT, (pr.x + 12, pr.y + 11))
            badge = f"level {lv}"
            t.pill(surf, badge, (pr.right - 10, pr.y + 8), T.level_color(lv) if on else T.LINE_STRONG,
                   T.ON_ORANGE if (on and lv >= 10) else T.TEXT, "topright")
            frame = d.last_frame[c]
            fr = pg.Rect(pr.x + 9, pr.y + 34, 232, 164)
            if frame is not None:
                img, share = frame
                hh, ww = img.shape[:2]
                cs = pg.image.frombuffer(img.tobytes(), (ww, hh), "RGB")
                surf.blit(pg.transform.smoothscale(cs, fr.size), fr)
                verdict = "sick" if share > d.worker.SICK_SHARE else "healthy"
                tag = pg.Rect(fr.x + 6, fr.bottom - 26, 0, 0)
                t.pill(surf, f"model: {share * 100:.0f}% diseased leaf, {verdict}", (tag.x, tag.y),
                       T.ORANGE if verdict == "sick" else T.WELL, T.ON_ORANGE if verdict == "sick" else T.BODY)
            if probe and on:
                t.pill(surf, "probe", (fr.right - 6, fr.y + 6), T.TEXT, T.ON_ORANGE, "topright")
            for k in range(16):
                col = (T.level_color(k) if on else T.DIM) if k <= lv else T.LINE_STRONG
                pg.draw.rect(surf, col, (pr.x + 9 + k * 14.6, pr.bottom - 22, 12, 6), border_radius=1)

    def logbox(self, surf, rect, now):
        self.parts.logbox(surf, rect, now)

    # ------------------------------------------------------------ charts
    def draw_charts(self, surf, now):
        d, pg = self.d, self.pg
        hist = d.bench.hist
        t1 = max(30.0, hist[-1][0] if hist else 30.0)
        cols = [s.accent for s in d.sides]
        self.parts.memory_chart(self.charts[0], now)
        self.parts.pct_chart(self.charts[1], now)

        # 3. learned value: what the producer believes against what is true, per camera
        ch = self.charts[2]
        s = ch.begin(now)
        if s is not None:
            el = now
            hh = s.get_height()
            strip = (hh - 8 * ch.SS) / 2
            for cam in (0, 1):
                top = cam * (strip + 8 * ch.SS)
                h = d.learn_hist[cam]
                pts_e, pts_t = [], []
                for tt, est, tru, lv, probe in h:
                    fx = 1 - (el - tt) / LEARN_WINDOW
                    if fx < 0:
                        continue
                    X = ch.X(fx)
                    pts_e.append((X, top + strip * (1 - est)))
                    pts_t.append((X, top + strip * (1 - tru)))
                    if probe:
                        pg.draw.line(s, T.ORANGE_BRIGHT, (X, top), (X, top + 7 * ch.SS), ch.SS)
                pg.draw.line(s, T.GRID, (0, top + strip), (s.get_width(), top + strip), ch.SS)
                if len(pts_t) > 1:
                    poly = pts_t + [(pts_t[-1][0], top + strip), (pts_t[0][0], top + strip)]
                    pg.draw.polygon(s, (*T.LINE_STRONG, 255), poly)
                ch.line(s, pts_e, T.ORANGE if d.learner.on else T.DIM, 2)
                ch.labels.append((("left", "right")[cam].upper(), "l11", T.MUTED,
                                  (ch.plot.x - 8, ch.plot.y + (top + strip / 2) / ch.SS), "midright"))
                if pts_e:
                    lv = d.learner.last[cam][0]
                    ch.label(f"level {lv}", "mm13", T.ORANGE if d.learner.on else T.DIM,
                             (pts_e[-1][0] - 10, max(top + 16 * ch.SS, pts_e[-1][1] - 4)))
            ch.end(s)

        # 4. time to find each patch
        ch = self.charts[3]
        s = ch.begin(now)
        if s is not None:
            lo, hi = 0.1, 30.0

            def ly(v):
                return math.log10(max(lo, min(hi, v)) / lo) / math.log10(hi / lo)
            for v, lab in ((0.1, "0.1 s"), (1, "1 s"), (10, "10 s")):
                ch.hline(s, ly(v), lab)
            meds = []
            for i in (1, 0):
                fd = d.finds[i]
                for tt, dl in fd.at:
                    pg.draw.circle(s, cols[i], (ch.X(min(tt, t1) / t1), ch.Y(ly(dl))), 4 * ch.SS)
                if fd.delays:
                    med = statistics.median(fd.delays)
                    y = ch.Y(ly(med))
                    for xx in range(0, s.get_width(), 14 * ch.SS):
                        pg.draw.line(s, cols[i], (xx, y), (xx + 7 * ch.SS, y), ch.SS)
                    meds.append((i, med, y))
            if len(meds) == 2 and abs(meds[0][2] - meds[1][2]) < 18 * ch.SS:
                hi_i = min(meds, key=lambda m: m[2])
                meds = [(i, med, y - (9 * ch.SS if (i, med, y) == hi_i else -9 * ch.SS)) for i, med, y in meds]
            for i, med, y in meds:
                ch.label(f"median {med:.2f} s", "mm13", cols[i], (s.get_width(), y + 8 * ch.SS), "midright")
            ch.labels.append(("0", "m11", T.DIM, (ch.plot.x, ch.plot.bottom + 4), "topleft"))
            ch.labels.append((f"{t1:.0f} s", "m11", T.DIM, (ch.plot.right, ch.plot.bottom + 4), "topright"))
            ch.end(s)

        for c in self.charts:
            c.draw(surf)

    # ------------------------------------------------------------ one queue
    def card(self, surf, s, rect, now):
        d = self.d
        pill = None
        if s.key == 0 and d.bench.flag_submitted >= 60:
            a, b = d.numbers(d.sides[0]), d.numbers(d.sides[1])
            if b["sick_pct"] > 0 and a["sick_pct"] / b["sick_pct"] >= 1.1:
                pill = f"{a['sick_pct'] / b['sick_pct']:.1f}x the sick frames {d.sides[1].short} analysed"
        n = d.numbers(s)
        kpis = [
            ("sick frames analysed", f"{n['sick_pct']:.0f}%"),
            ("sick, within 1 s", f"{n['fast']:.0f}%"),
            ("patches found", f"{n['found']}/{n['seen']}"),
            ("median time to find", "–" if n["median"] is None else f"{n['median']:.1f} s"),
        ]
        b = d.bench
        sick_wait = sum(1 for _, sk in s.waiting.values() if sk)
        rows = [("all frames", b.submitted, s.analysed, b.waiting(s), s.lost, s.lost_flag),
                ("sick frames", b.flag_submitted, s.analysed_flag, sick_wait, s.lost_flag, None)]
        self.parts.card(surf, s, rect, now, self.field_map, kpis, rows, pill)

    def field_map(self, surf, s, m, now):
        """every plant a dot: filled when this queue's worker found disease there,
        a red ring for a sick plant passed and never found, a ring for 'being analysed now'"""
        pg, d, t, np = self.pg, self.d, self.t, self.d.np
        t.panel(surf, m, T.WELL)
        t.caps(surf, "field  ·  what this queue's worker found", T.MUTED, (m.x + 12, m.y + 10), font="l11")
        plot = pg.Rect(m.x + 16, m.y + 34, m.w - 32, m.h - 46)
        f, sc = d.field, d.scene
        sx = plot.w / (sc.X1 - sc.X0 + 1.2)
        sy = plot.h / (sc.ROWS - 1 + 0.6)
        k = min(sx, sy)

        def P(px, py):
            return (plot.x + (px - sc.X0 + 0.6) * sx, plot.bottom - (py + 0.3) * sy)

        fs = d.found[s.key]
        for i in range(f.n):
            c = P(*f.pos[i])
            st = fs.state[i]
            passed = not np.isnan(d.first_seen[i]) and now - d.first_seen[i] > 1.0
            if st == 2:
                pg.draw.aacircle(surf, s.accent if s.key == 0 else T.TEXT, c, 0.2 * k + 1.6)
            elif f.sick[i] and passed:
                pg.draw.aacircle(surf, T.RED, c, 0.2 * k + 1.2, 1)
            elif st == 1:
                pg.draw.aacircle(surf, DOT_DONE, c, 1.8)
            else:
                pg.draw.aacircle(surf, DOT_PASSED if passed else DOT_AHEAD, c, 1.5)
            if now - fs.flash[i] < 0.5:
                pg.draw.aacircle(surf, T.WHITE, c, 0.2 * k + 3.5, 1)
        x, y, yaw = d.pose
        c = P(x, y)
        tri = [(c[0] + 9 * math.cos(yaw), c[1] - 9 * math.sin(yaw)),
               (c[0] + 6 * math.cos(yaw + 2.4), c[1] - 6 * math.sin(yaw + 2.4)),
               (c[0] + 6 * math.cos(yaw - 2.4), c[1] - 6 * math.sin(yaw - 2.4))]
        pg.draw.polygon(surf, T.WHITE, tri)

# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    stage.common_args(ap)
    ap.add_argument("--no-view", action="store_true", help="skip the 3D view (tests on machines without a GPU)")
    args = ap.parse_args()
    stage.run(lambda pygame: Demo(args, pygame), args, "Quicx live demo: field rover")


if __name__ == "__main__":
    main()
