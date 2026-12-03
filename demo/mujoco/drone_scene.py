"""The solar farm survey: panel rows, inverters, a ground station with a radio
mast, and MuJoCo Menagerie's Skydio X2 quadrotor flying a survey pattern.

The X2 flies on its four rotor thrusts. A geometric controller (position and
velocity to a thrust and an attitude, attitude to body torques, torques to the
four motors through the X2's own rotor positions and yaw coefficients) follows a
lawnmower path over the rows. The thermal camera hangs on a gimbal that keeps it
pointing straight down: a camera on a mocap body that follows the drone.

The thermal frame is made from MuJoCo's segmentation render: every pixel knows
which geom it shows, and every geom has a temperature. Panels run warm, a few
cells are hot (the defects to find), inverters are warm but not defects. Sensor
noise is added. Nothing in the frame is decided from where the hotspots are.
"""
import math
import os
import random

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
X2 = os.path.join(HERE, "menagerie", "skydio_x2", "x2.xml")
ASSETS = os.path.join(HERE, "assets")

ROWS = 6
ROW_PITCH = 6.0               # m between row centres (y)
ROW_LEN = 36.0                # m (x from 0)
TABLE = 4.0                   # m per table along the row
TABLE_W = 2.2                 # m, the tilted width
TILT = math.radians(25)
TABLE_Z = 1.25                # centre height of a table
ALT = 9.0                     # m above ground, survey altitude
SPEED = 8.0                   # m/s on the straight passes
A_TURN = 3.5                  # m/s^2, the most sideways acceleration in turns
STATION = (-7.0, -7.0)        # the ground station with the model and the radio
RANGE = 33.0                  # m, radio range from the station's mast
TH_W, TH_H = 160, 120         # thermal frame, pixels
TH_FOVY = 38.0
T_MIN, T_MAX = 20.0, 90.0     # degC mapped onto 0..255
HOTSPOTS = 11

T_GROUND, T_PANEL, T_FRAME, T_HOT, T_INVERTER = 31.0, 46.0, 38.0, 77.0, 61.0


def to8(t):
    return np.clip((t - T_MIN) / (T_MAX - T_MIN) * 255.0, 0, 255)


def row_y(r):
    return r * ROW_PITCH


def _panel_texture(path):
    """one table seen from above: 2 x 4 modules of 6 x 10 cells, silver frames"""
    if os.path.exists(path):
        return
    import pygame
    w, h = 512, 256
    img = np.zeros((h, w, 3), np.uint8)
    img[:] = (24, 34, 66)
    mw, mh = w // 4, h // 2
    for mx in range(4):
        for my in range(2):
            x0, y0 = mx * mw, my * mh
            for cx in range(1, 10):
                img[y0:y0 + mh, x0 + cx * mw // 10] = (40, 52, 84)
            for cy in range(1, 6):
                img[y0 + cy * mh // 6, x0:x0 + mw] = (40, 52, 84)
            img[y0:y0 + mh, x0:x0 + 2] = (150, 156, 164)
            img[y0:y0 + mh, x0 + mw - 2:x0 + mw] = (150, 156, 164)
            img[y0:y0 + 2, x0:x0 + mw] = (150, 156, 164)
            img[y0 + mh - 2:y0 + mh, x0:x0 + mw] = (150, 156, 164)
    pygame.image.save(pygame.surfarray.make_surface(img.transpose(1, 0, 2)), path)


def _world_xml(seed):
    rnd = random.Random(seed)
    tex = os.path.join(ASSETS, "panel.png")
    _panel_texture(tex)
    q = (math.cos(TILT / 2), math.sin(TILT / 2), 0, 0)     # tilted toward -y (the sun)
    geoms = []
    for r in range(ROWS):
        y = row_y(r)
        for k in range(int(ROW_LEN / TABLE)):
            x = k * TABLE + TABLE / 2
            geoms.append(f'<geom name="panel{r}_{k}" type="box" size="{TABLE / 2 - 0.05} {TABLE_W / 2} 0.025" '
                         f'pos="{x} {y} {TABLE_Z}" quat="{q[0]} {q[1]} {q[2]} {q[3]}" material="panel"/>')
            for dx in (-TABLE / 2 + 0.3, TABLE / 2 - 0.3):
                for dy, hz in ((-0.6, 0.45), (0.6, 0.75)):
                    geoms.append(f'<geom type="cylinder" size="0.04 {hz}" pos="{x + dx} {y + dy} {hz}" material="post"/>')
        geoms.append(f'<geom name="inverter{r}" type="box" size="0.45 0.3 0.55" pos="{ROW_LEN + 1.4} {y} 0.55" material="inverter"/>')
    # hot cells: thin boxes on the panel surface, only drawn in the thermal view (group 4)
    hot = []
    taken = set()
    while len(hot) < HOTSPOTS:
        r, k = rnd.randrange(ROWS), rnd.randrange(int(ROW_LEN / TABLE))
        if (r, k) in taken:
            continue
        taken.add((r, k))
        u, v = rnd.uniform(-1.6, 1.6), rnd.uniform(-0.8, 0.8)
        x = k * TABLE + TABLE / 2 + u
        y = row_y(r) + v * math.cos(TILT)
        z = TABLE_Z + v * math.sin(TILT) + 0.03
        hot.append((x, y, z, r, k))
        geoms.append(f'<geom name="hot{len(hot) - 1}" type="box" size="0.17 0.17 0.004" pos="{x} {y} {z}" '
                     f'quat="{q[0]} {q[1]} {q[2]} {q[3]}" group="4" rgba="1 0.4 0 1" contype="0" conaffinity="0"/>')
    sx, sy = STATION
    xml = f'''<mujoco model="solar farm">
  <compiler autolimits="true"/>
  <option timestep="0.005" density="1.225" viscosity="1.8e-5"/>
  <visual>
    <global offwidth="1920" offheight="1088" fovy="40"/>
    <quality shadowsize="4096"/>
    <headlight ambient="0.35 0.35 0.35" diffuse="0.45 0.45 0.45" specular="0.05 0.05 0.05"/>
    <map znear="0.05" zfar="400" haze="0.25"/>
    <rgba haze="0.07 0.13 0.16 1"/>
  </visual>
  <asset>
    <texture name="sky" type="skybox" builtin="gradient" rgb1="0.10 0.17 0.21" rgb2="0.04 0.09 0.11" width="256" height="256"/>
    <texture name="ground" type="2d" builtin="checker" rgb1="0.26 0.29 0.20" rgb2="0.25 0.28 0.195" width="512" height="512"/>
    <material name="ground" texture="ground" texrepeat="40 40"/>
    <texture name="panel" type="2d" file="{tex}"/>
    <material name="panel" texture="panel" specular="0.6" shininess="0.8" reflectance="0.15"/>
    <material name="post" rgba="0.55 0.57 0.6 1"/>
    <material name="inverter" rgba="0.72 0.74 0.76 1"/>
    <material name="mast" rgba="0.62 0.64 0.66 1"/>
    <material name="hut" rgba="0.30 0.33 0.35 1"/>
  </asset>
  <worldbody>
    <light directional="true" pos="0 0 30" dir="0.2 0.55 -1" diffuse="0.75 0.75 0.75" specular="0.2 0.2 0.2" castshadow="true"/>
    <light directional="true" pos="0 0 30" dir="-0.4 -0.3 -1" diffuse="0.2 0.2 0.2" specular="0 0 0" castshadow="false"/>
    <geom name="ground" type="plane" size="200 200 0.1" material="ground"/>
    {"".join(geoms)}
    <geom name="hut" type="box" size="1.4 1.0 1.2" pos="{sx - 1.6} {sy - 1.4} 1.2" material="hut"/>
    <geom name="mast" type="cylinder" size="0.07 5" pos="{sx} {sy} 5" material="mast"/>
    <geom name="antenna" type="box" size="0.05 0.05 0.5" pos="{sx} {sy} 10.4" material="mast"/>
    <body name="gimbal" mocap="true" pos="0 0 {ALT}">
      <camera name="thermal" pos="0 0 -0.12" xyaxes="0 -1 0 1 0 0" fovy="{TH_FOVY}"/>
    </body>
  </worldbody>
</mujoco>'''
    return xml, hot


def build(seed=5):
    """the farm plus the X2, as an MjModel, and the hotspot list"""
    import mujoco
    xml, hot = _world_xml(seed)
    spec = mujoco.MjSpec.from_string(xml)
    x2 = mujoco.MjSpec.from_file(X2)
    x2.option.timestep = spec.option.timestep
    frame = spec.worldbody.add_frame(pos=[0, 0, 0])
    frame.attach_body(x2.body("x2"), "x2/", "")
    return spec.compile(), hot


# ---------------------------------------------------------------- the path
def _chaikin(pts, n):
    for _ in range(n):
        out = [pts[0]]
        for i in range(len(pts) - 1):
            p, q = pts[i], pts[i + 1]
            out.append((0.75 * p[0] + 0.25 * q[0], 0.75 * p[1] + 0.25 * q[1]))
            out.append((0.25 * p[0] + 0.75 * q[0], 0.25 * p[1] + 0.75 * q[1]))
        out.append(pts[-1])
        pts = out
    return pts


class Path:
    """the survey: one pass along every row (over its centre), turning at the ends,
    and back to the start; a speed for every point, slower in the turns"""

    def __init__(self):
        a, b = -5.0, ROW_LEN + 5.0
        wp = []
        for r in range(ROWS):
            y = row_y(r) - 0.3
            wp += [(a, y), (b, y)] if r % 2 == 0 else [(b, y), (a, y)]
        last = wp[-1]
        wp += [(a - 3, last[1] - 8), (a - 3, -6), (a, row_y(0) - 0.3)]     # home along the west edge
        dense = []
        for i in range(len(wp) - 1):
            p, q = wp[i], wp[i + 1]
            k = max(1, int(math.dist(p, q) / 1.0))
            for t in range(k):
                dense.append((p[0] + (q[0] - p[0]) * t / k, p[1] + (q[1] - p[1]) * t / k))
        dense.append(wp[-1])
        pts = np.array(_chaikin(dense, 5))
        seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
        keep = np.concatenate([[True], seg > 1e-6])
        pts = pts[keep]
        seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
        self.pts = pts
        self.s = np.concatenate([[0], np.cumsum(seg)])
        self.length = float(self.s[-1])
        # curvature -> speed
        d1 = np.gradient(pts, self.s, axis=0)
        d2 = np.gradient(d1, self.s, axis=0)
        kappa = np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]) / np.maximum(np.linalg.norm(d1, axis=1) ** 3, 1e-9)
        v = np.minimum(SPEED, np.sqrt(A_TURN / np.maximum(kappa, 1e-6)))
        for _ in range(3):                    # ease into and out of the slow parts
            for i in range(1, len(v)):
                ds = self.s[i] - self.s[i - 1]
                v[i] = min(v[i], math.sqrt(v[i - 1] ** 2 + 2 * 2.0 * ds))
            for i in range(len(v) - 2, -1, -1):
                ds = self.s[i + 1] - self.s[i]
                v[i] = min(v[i], math.sqrt(v[i + 1] ** 2 + 2 * 2.0 * ds))
        self.v = v

    def at(self, s):
        """position, velocity, speed at arc length s (wraps)"""
        s = s % self.length
        i = int(np.searchsorted(self.s, s, side="right") - 1)
        i = min(max(i, 0), len(self.pts) - 2)
        t = (s - self.s[i]) / max(self.s[i + 1] - self.s[i], 1e-9)
        p = self.pts[i] + (self.pts[i + 1] - self.pts[i]) * t
        d = self.pts[min(i + 2, len(self.pts) - 1)] - self.pts[max(i - 1, 0)]
        d = d / max(np.linalg.norm(d), 1e-9)
        v = self.v[i] + (self.v[i + 1] - self.v[i]) * t
        return p, d, float(v)


# ---------------------------------------------------------------- flight
class Flight:
    """the X2's controller: path -> thrust and attitude -> four motor thrusts"""

    def __init__(self, model, data):
        import mujoco
        self.mj, self.m, self.d = mujoco, model, data
        self.body = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "x2/x2")
        j = model.body_jntadr[self.body]
        self.qa, self.va = model.jnt_qposadr[j], model.jnt_dofadr[j]
        self.mass = float(model.body_subtreemass[self.body])
        self.J = model.body_inertia[self.body].copy()
        acts = [mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, f"x2/thrust{i}") for i in range(1, 5)]
        self.acts = acts
        com = model.body_ipos[self.body]
        A = np.zeros((4, 4))
        for c, a in enumerate(acts):
            site = model.actuator_trnid[a, 0]
            r = model.site_pos[site] - com
            A[0, c] = 1.0
            A[1, c] = r[1]
            A[2, c] = -r[0]
            A[3, c] = model.actuator_gear[a, 5]
        self.Ainv = np.linalg.inv(A)
        self.fmax = float(model.actuator_ctrlrange[acts[0], 1])
        self.yaw = 0.0

    def place(self, p, yaw):
        d = self.d
        d.qpos[self.qa:self.qa + 3] = p
        d.qpos[self.qa + 3:self.qa + 7] = [math.cos(yaw / 2), 0, 0, math.sin(yaw / 2)]
        d.qvel[self.va:self.va + 6] = 0
        self.yaw = yaw

    def control(self, p_d, v_d, a_d, yaw_d):
        d = self.d
        p = d.qpos[self.qa:self.qa + 3]
        v = d.qvel[self.va:self.va + 3]
        w = d.qvel[self.va + 3:self.va + 6]                 # body frame
        R = d.xmat[self.body].reshape(3, 3)
        e_p, e_v = p - p_d, v - v_d
        e_p = np.clip(e_p, -3, 3)
        F = self.mass * (-np.array([2.2, 2.2, 6.0]) * e_p - np.array([2.6, 2.6, 4.0]) * e_v + a_d + [0, 0, 9.81])
        b3 = F / np.linalg.norm(F)
        c1 = np.array([math.cos(yaw_d), math.sin(yaw_d), 0.0])
        b2 = np.cross(b3, c1)
        b2 /= np.linalg.norm(b2)
        b1 = np.cross(b2, b3)
        Rd = np.column_stack([b1, b2, b3])
        f = float(F @ R[:, 2])
        E = 0.5 * (Rd.T @ R - R.T @ Rd)
        e_R = np.array([E[2, 1], E[0, 2], E[1, 0]])
        tau = -np.array([0.9, 0.9, 0.35]) * e_R * self.J * 60 - np.array([0.12, 0.12, 0.08]) * w * self.J * 60
        tau += np.cross(w, self.J * w)
        u = self.Ainv @ np.concatenate([[f], tau])
        d.ctrl[self.acts] = np.clip(u, 0.0, self.fmax)

    def pos(self):
        return self.d.qpos[self.qa:self.qa + 3]

    def vel(self):
        return self.d.qvel[self.va:self.va + 3]


# ---------------------------------------------------------------- the thermal frame
class Thermal:
    """temperature per geom, a segmentation render, noise: an 8-bit thermal frame"""

    def __init__(self, model, hot, seed):
        import mujoco
        self.mj, self.m = mujoco, model
        rnd = np.random.default_rng(seed)
        t = np.full(model.ngeom + 1, T_GROUND, np.float32)      # last entry: background (sky)
        names = [mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_GEOM, g) or "" for g in range(model.ngeom)]
        self.hot_ids = []
        for g, n in enumerate(names):
            if n.startswith("panel"):
                t[g] = T_PANEL + rnd.normal(0, 1.2)
            elif n.startswith("hot"):
                t[g] = T_HOT + rnd.normal(0, 2.0)
                self.hot_ids.append(g)
            elif n.startswith("inverter"):
                t[g] = T_INVERTER + rnd.normal(0, 1.5)
            elif n in ("hut",):
                t[g] = 36.0
            elif model.geom_bodyid[g] != 0:                        # the drone itself
                t[g] = 40.0
            elif n not in ("ground",):
                t[g] = T_FRAME
        t[-1] = 15.0
        self.temp = t
        self.hot_ids = np.array(self.hot_ids)
        self.hot_set = set(int(g) for g in self.hot_ids)
        self.renderer = mujoco.Renderer(model, TH_H, TH_W)
        self.opt = mujoco.MjvOption()
        self.opt.geomgroup[:] = 0
        self.opt.geomgroup[0] = self.opt.geomgroup[4] = 1          # world, hot cells; not the drone (it is above)
        self.rng = np.random.default_rng(seed + 1)
        self.renderer.enable_segmentation_rendering()

    def frame(self, data):
        """(8-bit thermal frame, per-hotspot pixel counts)"""
        r = self.renderer
        r.update_scene(data, "thermal", scene_option=self.opt)
        seg = r.render()[..., 0]
        ids = np.where(seg < 0, self.m.ngeom, seg)
        t = self.temp[ids]
        t = t + self.rng.normal(0, 0.6, t.shape).astype(np.float32)
        img = to8(t).astype(np.uint8)
        hs = self.hot_set
        counts = {int(g): int(n) for g, n in zip(*np.unique(ids, return_counts=True)) if int(g) in hs}
        return img, counts


def thermal_rgb(img):
    """the frame in the brand's heat scale: ink, deep orange, orange, white"""
    stops = np.array([[0, 6, 16, 21], [50, 16, 30, 37], [100, 74, 92, 100], [140, 150, 62, 22], [175, 214, 76, 8],
                      [205, 255, 104, 16], [255, 255, 236, 220]], np.float32)
    x = img.astype(np.float32)
    out = np.zeros(img.shape + (3,), np.float32)
    for a, b in zip(stops[:-1], stops[1:]):
        m = (x >= a[0]) & (x <= b[0])
        u = ((x - a[0]) / (b[0] - a[0]))[m][:, None]
        out[m] = a[1:] + (b[1:] - a[1:]) * u
    return out.astype(np.uint8)


def link_up(p, was_up):
    """the radio: in range of the mast, with a little hysteresis"""
    dist = math.hypot(p[0] - STATION[0], p[1] - STATION[1])
    return dist < (RANGE + 1.0 if was_up else RANGE - 1.0)
