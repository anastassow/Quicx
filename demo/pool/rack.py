"""The Quicx memory pool as a machine in MuJoCo, replaying a recorded test.

    python3 demo/pool/rack.py demo/pool/runs/capacity.json          # -> demo/pool/footage/capacity.mp4 + .json
    python3 demo/pool/rack.py demo/pool/runs/*.json --still 3.0     # one frame per test, to look at

The plate is the fixed budget: 28 wells, one per 16 KiB page, and it never
grows. Each page is a tray on a slide joint driven by a position actuator
(real dynamics: it accelerates, overshoots a little and settles):

  raised   a block size owns the page
  low      the page is free and still backed by memory (one of the 4 kept warm)
  sunk     the page's memory is with the OS (never used yet, or given back)

Inside an owned tray, one cell per block slot in the size's layout (146 slots
of 112 B, 35 of 464 B, 16 of 976 B); a filled cell is a live task, brighter for
a more valuable one. Which page and slot each task gets comes from
pool_model.py, apool's own page rules replayed from the test's events and
checked against every stats sample.

Tasks that leave the pool other than by finishing are rigid bodies with
contacts: an evicted task is thrown out of its slot into the bin on the left,
a refused one into the bin at the front, and in the order test each task a
worker takes lands in the next place on the worker's board, in the order it
was delivered.

Writes footage/<test>.mp4 (1920x1080, 60 fps) and footage/<test>.json: per
frame (30 fps) the stats the daemon reported at that moment, and where the
plate's parts are on screen, so labels in the video sit on what they name.
"""
import argparse
import collections
import json
import math
import os
import subprocess
import sys

import mujoco
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pool_model  # noqa: E402

W, H, FPS = 1920, 1080, 60
DT = 1.0 / 600

COLS, ROWS = 7, 4
TW, TD = 0.110, 0.090          # tray, outside
PX, PY = 0.128, 0.108          # pitch of the wells
WELL = 0.008                   # clearance around a tray
WALL, TRAY_H = 0.003, 0.016
PLATE_H, MARGIN = 0.060, 0.045
UP, LOW, SUNK = 0.016, 0.003, -0.017      # slide targets: owned, warm, cold
TABLE_Z = -PLATE_H

SMALL, BIG = 0.0032, 0.0062    # half sizes of a thrown task: 112 B and 976 B blocks
N_SMALL, N_BIG = 440, 130

BINS = {  # name: centre x, y, half sizes x, y, wall height
    "refused": (-0.20, -0.40, 0.13, 0.075, 0.055),
    "evicted": (-0.68, 0.06, 0.10, 0.19, 0.055),
    "board": (-0.27, -0.385, 0.17, 0.058, 0.010),
}
BOARD_COLS = 20
BOARD_PITCH = 0.0158

# value levels to colour: clay for the least valuable, Quicx orange, pale for the most
STOPS = [(0, (0x55, 0x3a, 0x2e)), (4, (0x8a, 0x44, 0x24)), (8, (0xe0, 0x4e, 0x02)),
         (11, (0xff, 0x57, 0x00)), (13, (0xff, 0x7a, 0x33)), (15, (0xff, 0xd0, 0xb0))]


def level_rgba(lv, a=1.0):
    lv = max(0, min(15, lv))
    for (l0, c0), (l1, c1) in zip(STOPS, STOPS[1:]):
        if lv <= l1:
            u = (lv - l0) / (l1 - l0)
            return [((c0[k] + (c1[k] - c0[k]) * u) / 255) for k in range(3)] + [a]
    return [1, 0.82, 0.69, a]


TRAY_LIT = np.array([0.17, 0.245, 0.28, 1.0], dtype=np.float32)
TRAY_DARK = np.array([0.075, 0.11, 0.13, 1.0], dtype=np.float32)
SLOT_RGBA = np.array([0.105, 0.165, 0.195, 1.0], dtype=np.float32)


def tray_xy(i):
    col, row = i % COLS, i // COLS
    return (col - (COLS - 1) / 2) * PX, ((ROWS - 1) / 2 - row) * PY


def layout(cap):
    """columns and rows of a page's slots, close to the tray's shape"""
    aspect = (TW - 2 * WALL) / (TD - 2 * WALL)
    for c in range(1, cap + 1):
        if cap % c == 0 and 0.75 < (c / (cap // c)) / aspect < 1.5:
            return c, cap // c
    c = math.ceil(math.sqrt(cap * aspect))
    return c, math.ceil(cap / c)


def slot_geometry(cap):
    """local x, y of each slot and the half size of a cell"""
    c, r = layout(cap)
    iw, idp = TW - 2 * WALL - 0.006, TD - 2 * WALL - 0.006
    sx, sy = iw / c, idp / r
    xy = [(-iw / 2 + (s % c + 0.5) * sx, idp / 2 - (s // c + 0.5) * sy) for s in range(cap)]
    return xy, (sx * 0.36, sy * 0.36)


# ------------------------------------------------------------------ the scene
def box(name, pos, size, mat=None, rgba=None, contype=1, conaffinity=1, extra=""):
    m = f' material="{mat}"' if mat else ""
    c = f' rgba="{" ".join(f"{v:.3f}" for v in rgba)}"' if rgba else ""
    n = f' name="{name}"' if name else ""
    return (f'<geom{n} type="box" pos="{pos[0]:.4f} {pos[1]:.4f} {pos[2]:.4f}" '
            f'size="{size[0]:.4f} {size[1]:.4f} {size[2]:.4f}"{m}{c} '
            f'contype="{contype}" conaffinity="{conaffinity}"{extra}/>')


FIXTURES = {"capacity": [], "never_up": ["refused"], "must_fit": ["refused"],
            "value_eviction": ["evicted"], "order": ["board"], "isolation_camera": ["evicted"]}


def scene_xml(n_pages, fixtures=()):
    g = []
    half_w = COLS * PX / 2 + MARGIN
    half_d = ROWS * PY / 2 + MARGIN
    floor_z = -PLATE_H + 0.026                # bottom of the wells
    # the base and the floor of the wells
    g.append(box("base", (0, 0, (TABLE_Z + floor_z) / 2), (half_w, half_d, (floor_z - TABLE_Z) / 2), "plate"))
    g.append(box("wells", (0, 0, floor_z + 0.0005), (half_w - 0.004, half_d - 0.004, 0.0005), "well",
                 contype=0, conaffinity=0))
    # the top frame around the wells: bars between the rows, then between the wells of a row
    wy = [tray_xy(r * COLS)[1] for r in range(ROWS)]
    edges = [half_d]
    for y in wy:
        edges += [y + (TD + WELL) / 2, y - (TD + WELL) / 2]
    edges.append(-half_d)
    top_h = (0 - floor_z) / 2
    for k in range(0, len(edges), 2):
        y0, y1 = edges[k], edges[k + 1]
        g.append(box(None, (0, (y0 + y1) / 2, floor_z + top_h), (half_w, (y0 - y1) / 2, top_h), "plate"))
    wx = [tray_xy(c)[0] for c in range(COLS)]
    xs = [-half_w]
    for x in wx:
        xs += [x - (TW + WELL) / 2, x + (TW + WELL) / 2]
    xs.append(half_w)
    for y in wy:
        for k in range(0, len(xs), 2):
            x0, x1 = xs[k], xs[k + 1]
            g.append(box(None, ((x0 + x1) / 2, y, floor_z + top_h), ((x1 - x0) / 2, (TD + WELL) / 2, top_h), "plate"))

    trim = 0.0025
    for sx, sy, hx, hy in ((0, half_d - trim, half_w, trim), (0, -half_d + trim, half_w, trim),
                           (half_w - trim, 0, trim, half_d), (-half_w + trim, 0, trim, half_d)):
        g.append(box(None, (sx, sy, 0.0006), (hx, hy, 0.0006), "trim", contype=0, conaffinity=0))

    trays = []
    for i in range(n_pages):
        x, y = tray_xy(i)
        b = [f'<body name="page{i}" pos="{x:.4f} {y:.4f} 0" gravcomp="1">',
             f'<joint name="lift{i}" type="slide" axis="0 0 1" range="-0.03 0.03" damping="2.2" armature="0.0005"/>',
             box(f"floor{i}", (0, 0, -TRAY_H + 0.0015), (TW / 2, TD / 2, 0.0015), "tray", contype=2, conaffinity=0,
                 extra=' density="2700"'),
             box(None, (0, TD / 2 - WALL / 2, -TRAY_H / 2), (TW / 2, WALL / 2, TRAY_H / 2), "tray", contype=2,
                 conaffinity=0, extra=' density="2700"'),
             box(None, (0, -TD / 2 + WALL / 2, -TRAY_H / 2), (TW / 2, WALL / 2, TRAY_H / 2), "tray", contype=2,
                 conaffinity=0, extra=' density="2700"'),
             box(None, (TW / 2 - WALL / 2, 0, -TRAY_H / 2), (WALL / 2, TD / 2 - WALL, TRAY_H / 2), "tray", contype=2,
                 conaffinity=0, extra=' density="2700"'),
             box(None, (-TW / 2 + WALL / 2, 0, -TRAY_H / 2), (WALL / 2, TD / 2 - WALL, TRAY_H / 2), "tray", contype=2,
                 conaffinity=0, extra=' density="2700"'),
             "</body>"]
        trays.append("\n".join(b))

    bins = []
    for name, (x, y, hx, hy, wh) in BINS.items():
        if name not in fixtures:
            continue
        t = 0.004
        # the floor is only seen: tasks land on the table under it, which nothing can pass through
        bins += [box(f"{name}_floor", (x, y, TABLE_Z + 0.0004), (hx, hy, 0.0004), "bin", contype=0, conaffinity=0),
                 box(None, (x, y + hy - t / 2, TABLE_Z + wh / 2), (hx, t / 2, wh / 2), "bin"),
                 box(None, (x, y - hy + t / 2, TABLE_Z + wh / 2), (hx, t / 2, wh / 2), "bin"),
                 box(None, (x + hx - t / 2, y, TABLE_Z + wh / 2), (t / 2, hy - t, wh / 2), "bin"),
                 box(None, (x - hx + t / 2, y, TABLE_Z + wh / 2), (t / 2, hy - t, wh / 2), "bin")]

    tokens = []
    for k in range(N_SMALL + N_BIG):
        s = SMALL if k < N_SMALL else BIG
        px, py = 25 + (k % 24) * 0.04, 25 + (k // 24) * 0.04
        tokens.append(f'<body name="tok{k}" pos="{px:.3f} {py:.3f} -0.4" gravcomp="1"><freejoint/>'
                      f'<geom name="tokg{k}" type="box" size="{s} {s} {s}" mass="{0.003 if s == SMALL else 0.02}" '
                      f'rgba="1 0.34 0 1" contype="1" conaffinity="2" friction="1.4 0.02 0.002" '
                      f'solref="0.004 1" material="token"/></body>')

    acts = "\n".join(f'<position joint="lift{i}" kp="70" ctrlrange="-0.03 0.03"/>' for i in range(n_pages))
    return f"""<mujoco model="quicx memory pool">
  <compiler angle="degree" autolimits="true"/>
  <option timestep="{DT}" integrator="implicitfast" cone="elliptic"/>
  <size memory="200M"/>
  <statistic extent="1.1" center="-0.1 -0.05 -0.03"/>
  <visual>
    <global offwidth="{W}" offheight="{H}" fovy="28"/>
    <quality shadowsize="8192" offsamples="8"/>
    <headlight ambient="0.13 0.15 0.16" diffuse="0.14 0.14 0.14" specular="0.03 0.03 0.03"/>
    <map znear="0.01" zfar="20" shadowclip="1.2" shadowscale="0.6" fogstart="1.9" fogend="4.2"/>
    <rgba fog="0.036 0.072 0.088 1" haze="0.05 0.1 0.12 1"/>
  </visual>
  <asset>
    <texture name="sky" type="skybox" builtin="gradient" rgb1="0.05 0.095 0.115" rgb2="0.02 0.04 0.05" width="800" height="800"/>
    <material name="table" rgba="0.075 0.125 0.145 1" reflectance="0.08" specular="0.18" shininess="0.3"/>
    <material name="trim" rgba="0.36 0.45 0.5 1" specular="0.9" shininess="0.9"/>
    <material name="plate" rgba="0.095 0.15 0.18 1" specular="0.5" shininess="0.55"/>
    <material name="well" rgba="0.02 0.035 0.045 1" specular="0.05"/>
    <material name="tray" rgba="0.17 0.245 0.28 1" specular="0.55" shininess="0.65"/>
    <material name="bin" rgba="0.12 0.185 0.215 1" specular="0.4" shininess="0.5"/>
    <material name="token" specular="0.35" shininess="0.5"/>
  </asset>
  <worldbody>
    <light name="key" directional="true" pos="-1 -1.5 2" dir="0.32 0.58 -1" diffuse="0.95 0.9 0.84" specular="0.4 0.38 0.35" castshadow="true"/>
    <light name="rim" directional="true" pos="1 2 1" dir="-0.3 -0.7 -0.45" diffuse="0.16 0.22 0.26" specular="0.2 0.25 0.28" castshadow="false"/>
    <geom name="table" type="plane" size="4 4 0.1" pos="0 0 {TABLE_Z}" material="table" contype="1" conaffinity="1"/>
    {chr(10).join(g)}
    {chr(10).join(trays)}
    {chr(10).join(bins)}
    {chr(10).join(tokens)}
  </worldbody>
  <actuator>
{acts}
  </actuator>
</mujoco>"""


# ------------------------------------------------------------------ cameras
def lerp(a, b, u):
    return [x + (y - x) * u for x, y in zip(a, b)]


def smooth(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


SHOTS = {  # lookat, distance, azimuth, elevation
    "wide": ((-0.12, -0.07, -0.02), 2.0, 90, -40),
    "wide_in": ((-0.06, -0.01, -0.01), 1.55, 90, -45),
    "top": ((0, -0.03, 0), 1.55, 90, -76),
    "iso": ((-0.13, -0.01, -0.02), 1.9, 90, -52),
    "low": ((-0.02, 0.0, -0.02), 1.42, 80, -25),
    "back_left": ((0.0, 0.11, -0.01), 1.2, 90, -52),
    "evict": ((-0.43, 0.08, -0.01), 0.80, 70, -44),
    "refuse": ((-0.16, -0.24, -0.03), 1.05, 98, -38),
    "order": ((-0.29, -0.17, -0.04), 1.28, 90, -60),
    "board_close": ((-0.27, -0.40, -0.06), 0.62, 90, -64),
    "hero_a": ((0.16, 0.06, -0.01), 0.62, 128, -17),
    "hero_b": ((-0.02, 0.0, -0.01), 1.38, 104, -33),
    "fill_low": ((0.02, 0.02, -0.01), 1.22, 106, -25),
}


def camera_at(keys, t):
    """keys: [(time, shot)]: holds a shot, then moves to the next with a smoothstep"""
    if t <= keys[0][0]:
        return SHOTS[keys[0][1]]
    for (t0, s0), (t1, s1) in zip(keys, keys[1:]):
        if t <= t1:
            u = smooth((t - t0) / (t1 - t0))
            a, b = SHOTS[s0], SHOTS[s1]
            return (lerp(a[0], b[0], u), a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u, a[3] + (b[3] - a[3]) * u)
    return SHOTS[keys[-1][1]]


def phases(rec):
    ev = rec["events"]

    def first(kind, cond=lambda e: True):
        ts = [e[1] for e in ev if e[0] == kind and cond(e)]
        return min(ts) if ts else None

    def last(kind):
        ts = [e[1] for e in ev if e[0] == kind]
        return max(ts) if ts else None
    return dict(acc0=first("acc"), acc1=last("acc"), ref0=first("ref"), ref1=last("ref"), evi0=first("evi"),
                evi1=last("evi"), done0=first("done"), done1=last("done"))


def camera_plan(rec, camera=None):
    """the camera's path for each test, keyed on when things happen in it"""
    p = phases(rec)
    end = max(e[1] for e in rec["events"])
    n = rec["name"]
    if camera == "hero":
        return [(0, "hero_a"), (end + 1.5, "hero_b")]
    if camera == "explain":
        return [(0, "wide"), (p["acc1"] + 0.4, "wide_in")]
    if n == "size_classes":
        return [(0, "back_left"), (end + 1.2, "back_left")]
    if n == "capacity":
        return [(0, "wide"), (p["acc1"], "wide_in"), (end + 4.5, "wide_in")]
    if n.startswith("isolation"):
        return [(0, "iso"), (end + 1.5, "iso")]
    if n == "value_eviction":
        return [(0, "wide"), (p["evi0"] - 0.6, "evict"), (end + 1.5, "evict")]
    if n in ("never_up", "must_fit"):
        return [(0, "wide"), (p["ref0"] - 0.6, "refuse"), (end + 1.5, "refuse")]
    if n == "pages_move":
        return [(0, "top"), (end + 1.5, "top")]
    if n == "order":
        return [(0, "back_left"), (p["done0"] - 0.1, "order"), (p["done1"] + 0.2, "board_close"), (end + 1.5, "board_close")]
    if n == "memory_back":
        return [(0, "fill_low"), (p["done0"], "low"), (end + 1.5, "low")]
    return [(0, "wide")]


# ------------------------------------------------------------------ the replay
class Rack:
    def __init__(self, rec):
        self.rec = rec
        self.m = mujoco.MjModel.from_xml_string(scene_xml(rec["task_pages"], FIXTURES.get(rec["name"], [])))
        self.d = mujoco.MjData(self.m)
        self.pool = pool_model.Model(rec["task_pages"], rec["warm"])
        self.tray_body = [self.m.body(f"page{i}").id for i in range(rec["task_pages"])]
        self.tok_body = [self.m.body(f"tok{k}").id for k in range(N_SMALL + N_BIG)]
        self.tok_geom = [self.m.geom(f"tokg{k}").id for k in range(N_SMALL + N_BIG)]
        self.next_small, self.next_big = 0, N_SMALL
        self.rng = np.random.default_rng(7)
        self.born = {}          # (page, slot) -> time the task landed in it
        self.leaving = []       # [time, page, slot, level, block size]
        self.board_next = 0
        self.counts = dict(accepted=0, refused=0, evicted=0, done=0)
        for i in range(rec["task_pages"]):
            self.d.qpos[self.m.jnt_qposadr[self.m.joint(f"lift{i}").id]] = SUNK
            self.d.ctrl[i] = SUNK
        mujoco.mj_forward(self.m, self.d)
        self.geo = {}           # block size -> (slot xy, cell half size)
        self.tray_geoms = [[g for g in range(self.m.ngeom) if self.m.geom_bodyid[g] == b] for b in self.tray_body]

    def slots(self, bs):
        if bs not in self.geo:
            self.geo[bs] = slot_geometry(16384 // bs)
        return self.geo[bs]

    def cell_world(self, page, slot, bs):
        xy, half = self.slots(bs)
        p = self.d.xpos[self.tray_body[page]]
        return np.array([p[0] + xy[slot][0], p[1] + xy[slot][1], p[2] - TRAY_H + 0.003 + half[0]]), half

    # a rigid body thrown from p0 to land at p1 after `flight` seconds
    def throw(self, p0, p1, level, big, flight, spin=True):
        if big:
            k = self.next_big
            self.next_big = N_SMALL + (self.next_big - N_SMALL + 1) % N_BIG
        else:
            k = self.next_small
            self.next_small = (self.next_small + 1) % N_SMALL
        b = self.tok_body[k]
        self.m.body_gravcomp[b] = 0
        self.m.geom_rgba[self.tok_geom[k]] = level_rgba(level)
        jq = self.m.jnt_qposadr[self.m.body_jntadr[b]]
        jv = self.m.jnt_dofadr[self.m.body_jntadr[b]]
        self.d.qpos[jq:jq + 3] = p0
        ang = self.rng.normal(0, 0.25, 3)
        q = np.zeros(4)
        mujoco.mju_euler2Quat(q, ang if spin else np.zeros(3), "xyz")
        self.d.qpos[jq + 3:jq + 7] = q
        g = 9.81
        v = (np.asarray(p1) - np.asarray(p0)) / flight
        v[2] += 0.5 * g * flight
        self.d.qvel[jv:jv + 3] = v
        self.d.qvel[jv + 3:jv + 6] = self.rng.normal(0, 9, 3) if spin else 0

    def bin_target(self, name, big=False):
        x, y, hx, hy, _ = BINS[name]
        s = BIG if big else SMALL
        return (x + self.rng.uniform(-hx + 0.02, hx - 0.02), y + self.rng.uniform(-hy + 0.02, hy - 0.02),
                TABLE_Z + s)

    def apply(self, e, t):
        kind = e[0]
        if kind == "acc":
            self.counts["accepted"] += 1
            where = self.pool.alloc(e[2], e[5], e[4])
            if where:
                self.born[where] = t
        elif kind == "ref":
            self.counts["refused"] += 1
            if "refused" not in FIXTURES.get(self.rec["name"], []):
                return             # a refused task never enters the pool: drawn only where a test is about it
            big = e[4] >= 512
            tx, ty, tz = self.bin_target("refused", big)
            self.throw((tx + self.rng.normal(0, 0.01), ty + self.rng.normal(0, 0.01), 0.24), (tx, ty, tz), e[3], big, 0.26)
        elif kind in ("evi", "done") and e[2] in self.pool.where:
            pi, slot = self.pool.where[e[2]]
            bs = self.pool.pages[pi].bs
            level = self.pool.level[e[2]]
            p0, _ = self.cell_world(pi, slot, bs)
            self.pool.free(e[2])
            self.born.pop((pi, slot), None)
            if kind == "evi" and "evicted" not in FIXTURES.get(self.rec["name"], []):
                self.counts["evicted"] += 1
                self.leaving.append([t, pi, slot, level, bs, p0])
            elif kind == "evi":
                self.counts["evicted"] += 1
                self.throw(p0 + [0, 0, 0.012], self.bin_target("evicted"), level, bs >= 512, 0.5)
            else:
                self.counts["done"] += 1
                if self.rec["name"] == "order":
                    k = self.board_next
                    self.board_next += 1
                    bx, by, hx, hy, _ = BINS["board"]
                    tx = bx - hx + 0.012 + (k % BOARD_COLS) * BOARD_PITCH
                    ty = by + hy - 0.012 - (k // BOARD_COLS) * BOARD_PITCH
                    self.throw(p0 + [0, 0, 0.02], (tx, ty, TABLE_Z + BIG), level, True, 0.5, spin=False)
                else:
                    self.leaving.append([t, pi, slot, level, bs, p0])

    def tray_targets(self):
        warm = set(self.pool.warm)
        for pg in self.pool.pages:
            backed = pg.bs is not None or pg.i in warm
            self.d.ctrl[pg.i] = UP if pg.bs is not None else (LOW if backed else SUNK)
            for gid in self.tray_geoms[pg.i]:
                self.m.geom_rgba[gid] = TRAY_LIT if backed else TRAY_DARK

    def page_states(self):
        warm = set(self.pool.warm)
        return [("owned" if pg.bs is not None else "warm" if pg.i in warm else "cold") for pg in self.pool.pages]

    # cells drawn into the scene: a task in each filled slot, a flat mark in each empty one
    def draw_cells(self, scn, t):
        mat = np.eye(3).flatten()

        def add(pos, size, rgba):
            if scn.ngeom >= scn.maxgeom:
                return
            g = scn.geoms[scn.ngeom]
            mujoco.mjv_initGeom(g, mujoco.mjtGeom.mjGEOM_BOX, np.asarray(size, dtype=np.float64),
                                np.asarray(pos, dtype=np.float64), mat, np.asarray(rgba, dtype=np.float32))
            scn.ngeom += 1

        for pg in self.pool.pages:
            if pg.bs is None:
                continue
            xy, half = self.slots(pg.bs)
            tp = self.d.xpos[self.tray_body[pg.i]]
            z0 = tp[2] - TRAY_H + 0.003
            hz = min(half) * 0.9
            for s in range(pg.cap):
                x, y = tp[0] + xy[s][0], tp[1] + xy[s][1]
                tid = pg.slots.get(s)
                if tid is None:
                    add((x, y, z0 + 0.0004), (half[0], half[1], 0.0004), SLOT_RGBA)
                    continue
                age = t - self.born.get((pg.i, s), -9)
                drop = 1 - smooth(age / 0.14) if age < 0.14 else 0.0
                add((x, y, z0 + hz + drop * 0.03), (half[0], half[1], hz), level_rgba(self.pool.level[tid]))
        keep = []
        for item in self.leaving:
            t0, pi, slot, level, bs, p0 = item
            u = (t - t0) / 0.18
            if u >= 1:
                continue
            keep.append(item)
            xy, half = self.slots(bs)
            sc = 1 - smooth(u)
            add((p0[0], p0[1], p0[2] + 0.03 * smooth(u)), (half[0] * sc, half[1] * sc, min(half) * 0.9 * sc),
                level_rgba(level, 1.0))
        self.leaving = keep


LATE = 0.2        # s: the most an event is drawn after the producer saw it


def retime(rec):
    """put each event at the stats sample that first showed it, spread evenly since the one before"""
    _, _, _, _, _, seen = pool_model.check(rec)
    evs = pool_model.ordered(rec["events"])
    out = []
    prev_t = 0.0
    k = 0
    while k < len(evs):
        if seen[k] is None:
            out.append(list(evs[k]))
            k += 1
            continue
        j = k
        while j < len(evs) and seen[j] == seen[k]:
            j += 1
        t1 = seen[k]
        t0 = max(prev_t, evs[k][1] - 0.15, t1 - 0.25)
        for n, e in enumerate(evs[k:j]):
            e = list(e)
            e[1] = t0 + (t1 - t0) * (n + 1) / (j - k)
            out.append(e)
        prev_t = t1
        k = j
    # where the stats cannot tell events apart (a full pool evicting: pages and live blocks
    # stay the same), the matched sample can be long after the event; the producer's own
    # record of it (OK, FAILED) is then the better clock, so never later than that plus a poll
    for o, e in zip(out, evs):
        o[1] = min(o[1], e[1] + LATE)
    # keep the model's order (a task is taken before it is freed); times only move forward
    for i in range(1, len(out)):
        out[i][1] = max(out[i][1], out[i - 1][1])
    return out


def project(scn, p):
    """pixel position of a world point in the frame MuJoCo draws (mono: the two eyes averaged)"""
    c0, c1 = scn.camera[0], scn.camera[1]
    pos = (np.array(c0.pos) + np.array(c1.pos)) / 2
    fwd = np.array(c0.forward)
    up = np.array(c0.up)
    right = np.cross(fwd, up)
    d = np.asarray(p) - pos
    z = d @ fwd
    if z <= 1e-6:
        return None
    # frustum at the near plane; a width of 0 means "from the aspect ratio"
    half_h = (c0.frustum_top - c0.frustum_bottom) / 2
    half_w = c0.frustum_width if c0.frustum_width > 0 else half_h * W / H
    xn = (d @ right) * c0.frustum_near / z
    yn = (d @ up) * c0.frustum_near / z
    u = (xn - c0.frustum_center + half_w) / (2 * half_w)
    v = (c0.frustum_top - yn) / (c0.frustum_top - c0.frustum_bottom)
    return [round(u * W, 1), round(v * H, 1)]


def render(rec_path, out_dir, still=None, camera=None, speed=1.0, until=None, tail=1.6):
    rec = json.load(open(rec_path))
    events = retime(rec)
    rack = Rack(rec)
    m, d = rack.m, rack.d
    renderer = mujoco.Renderer(m, H, W, max_geom=16000)
    opt = mujoco.MjvOption()
    cam = mujoco.MjvCamera()
    cam.type = mujoco.mjtCamera.mjCAMERA_FREE
    plan = camera_plan(rec, camera)
    lead = 0.6
    t_end = until if until is not None else max(e[1] for e in events) + tail
    n_frames = int((t_end + lead) / speed * FPS)
    os.makedirs(out_dir, exist_ok=True)
    name = rec["name"] + (f"-{camera}" if camera else "")

    timeline = rec["timeline"]
    ti = 0
    ei = 0
    per_frame = []
    anchors = {f"page{i}": [] for i in range(rec["task_pages"])}
    anchors.update({k: [] for k in FIXTURES.get(rec["name"], [])})
    ff = None
    if still is None:
        ff = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                               "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "slow",
                               "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                               os.path.join(out_dir, f"{name}.mp4")], stdin=subprocess.PIPE)
    frames = range(n_frames) if still is None else [int((still + lead) / speed * FPS)]
    sim_t = -lead
    for f in range(max(frames) + 1):
        t = f / FPS * speed - lead
        while ei < len(events) and events[ei][1] <= t:
            rack.apply(events[ei], events[ei][1])
            ei += 1
        rack.tray_targets()
        while sim_t < t:
            mujoco.mj_step(m, d)
            sim_t += DT
        if f not in frames and f % 2:
            continue
        la, dist, az, el = camera_at(plan, max(0.0, t))
        cam.lookat[:] = la
        cam.distance, cam.azimuth, cam.elevation = dist, az, el
        renderer.update_scene(d, cam, opt)
        scn = renderer.scene
        scn.flags[mujoco.mjtRndFlag.mjRND_FOG] = True
        if f % 2 == 0:
            while ti + 1 < len(timeline) and timeline[ti + 1][0] <= t:
                ti += 1
            s = timeline[ti] if t >= 0 else None
            states = rack.page_states()
            per_frame.append(dict(
                t=round(t, 4),
                stats=None if s is None else dict(queued=s[1], submitted=s[2], completed=s[3], evicted=s[4],
                                                    used=s[5], classes=s[6], mem_kb=s[7]),
                client=dict(rack.counts),
                pages=dict(owned=states.count("owned"), warm=states.count("warm"), cold=states.count("cold")),
                sizes={str(bs): n for bs, n in collections.Counter(
                    pg.bs for pg in rack.pool.pages if pg.bs is not None).items()}))
            for i in range(rec["task_pages"]):
                p = d.xpos[rack.tray_body[i]]
                anchors[f"page{i}"].append(project(scn, (p[0], p[1], p[2])))
            for k in FIXTURES.get(rec["name"], []):
                x, y, hx, hy, wh = BINS[k]
                anchors[k].append(project(scn, (x, y, TABLE_Z + wh)))
        if f not in frames:
            continue
        rack.draw_cells(scn, t)
        img = renderer.render()
        if still is not None:
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                            "-i", "-", "-frames:v", "1", os.path.join(out_dir, f"{name}-still.png")], input=img.tobytes())
        else:
            ff.stdin.write(img.tobytes())
        if f % 300 == 0:
            print(f"  {name} {f}/{n_frames}", flush=True)
    if ff:
        ff.stdin.close()
        ff.wait()
        with open(os.path.join(out_dir, f"{name}.json"), "w") as fh:
            json.dump(dict(name=name, fps=FPS, data_fps=FPS // 2, lead=lead, speed=speed, frames=n_frames, plan=plan,
                           phases=phases(rec), frames_data=per_frame, anchors=anchors,
                           counts=rack.counts, reshapes=rack.pool.reshapes, purges=rack.pool.purges), fh)
    return rack


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--out", default=os.path.join(HERE, "footage"))
    ap.add_argument("--still", type=float, help="render one frame at this test time instead of the footage")
    ap.add_argument("--camera", help="another camera path: hero, explain")
    ap.add_argument("--speed", type=float, default=1.0, help="test seconds per footage second (0.42: slow motion, simulated, not stretched)")
    ap.add_argument("--until", type=float, help="end the footage at this test time")
    ap.add_argument("--tail", type=float, default=1.6, help="seconds of footage after the last event")
    a = ap.parse_args()
    for p in a.runs:
        if p.endswith("terminal.json"):
            continue
        rack = render(p, a.out, a.still, a.camera, a.speed, a.until, a.tail)
        print(os.path.basename(p), rack.counts, "reshapes", rack.pool.reshapes, "purges", rack.pool.purges)


if __name__ == "__main__":
    main()
