"""The field and the rover: an MJCF scene, the rover's path, and which plants each camera sees."""
import math
import random

import numpy as np

ROWS = 8                 # plant rows, 1 m apart, along x
ROW_GAP = 1.0
PLANT_GAP = 0.4
X0, X1 = 0.0, 16.0       # first and last plant of a row
PLANTS_PER_ROW = int(round((X1 - X0) / PLANT_GAP)) + 1
SPEED = 0.6              # m/s

HEALTHY = [(0.20, 0.55, 0.22), (0.24, 0.62, 0.25), (0.18, 0.50, 0.20), (0.28, 0.60, 0.24)]
SICK = (0.80, 0.58, 0.16)
SICK_SPOT = (0.45, 0.28, 0.10)


def plant_group(i):
    """MuJoCo geom group of plant i: one group per pair of rows (1..4), so a side
    camera can draw only the rows beside the rover. Group 0 is everything else."""
    return 1 + (i // PLANTS_PER_ROW) // 2


def near_groups(y, reach=1.6):
    """the plant groups with a row within `reach` metres of y"""
    return sorted({1 + r // 2 for r in range(ROWS) if abs(r * ROW_GAP - y) <= reach})


def plant_positions():
    out = []
    for r in range(ROWS):
        for k in range(PLANTS_PER_ROW):
            out.append((X0 + k * PLANT_GAP, r * ROW_GAP))
    return out


def _leaf_quats(n, seed):
    rnd = random.Random(seed)
    qs = []
    base = rnd.uniform(0, 2 * math.pi)
    for i in range(n):
        yaw = base + i * 2 * math.pi / n
        tilt = rnd.uniform(0.35, 0.6)   # leaves lean outwards
        cy, sy = math.cos(yaw / 2), math.sin(yaw / 2)
        cp, sp = math.cos(tilt / 2), math.sin(tilt / 2)
        # yaw about z, then tilt about the leaf's own y
        w = cy * cp
        x = -sy * sp
        y = cy * sp
        z = sy * cp
        qs.append((w, x, y, z, yaw))
    return qs


VARIANTS = 24            # plant shapes; each plant uses one, turned by its own angle
SPOT_LEAVES = (1, 4)     # the leaves that carry the dark spots on a sick plant


def _quat_mat(w, x, y, z):
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                     [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                     [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


def _ellipsoid(radii, nu=12, nv=7):
    """a closed ellipsoid surface, faces counter-clockwise seen from outside"""
    rx, ry, rz = radii
    v = [(0.0, 0.0, rz)]
    for i in range(1, nv):
        th = math.pi * i / nv
        for j in range(nu):
            ph = 2 * math.pi * j / nu
            v.append((rx * math.sin(th) * math.cos(ph), ry * math.sin(th) * math.sin(ph), rz * math.cos(th)))
    v.append((0.0, 0.0, -rz))
    f = [(0, 1 + j, 1 + (j + 1) % nu) for j in range(nu)]
    for i in range(nv - 2):
        a, b = 1 + i * nu, 1 + (i + 1) * nu
        for j in range(nu):
            j2 = (j + 1) % nu
            f += [(a + j, b + j, b + j2), (a + j, b + j2, a + j2)]
    last, a = len(v) - 1, 1 + (nv - 2) * nu
    f += [(last, a + (j + 1) % nu, a + j) for j in range(nu)]
    return np.array(v), f


class _Mesh:
    def __init__(self):
        self.v, self.f = [], []

    def add(self, verts, faces, rot=None, pos=(0, 0, 0)):
        if rot is not None:
            verts = verts @ rot.T
        verts = verts + np.asarray(pos)
        k = len(self.v)
        self.v += [tuple(p) for p in verts]
        self.f += [(a + k, b + k, c + k) for a, b, c in faces]

    def xml(self, name):
        vs = " ".join(f"{c:.4f}" for p in self.v for c in p)
        fs = " ".join(str(i) for t in self.f for i in t)
        return f'<mesh name="{name}" vertex="{vs}" face="{fs}"/>'


def _plant_meshes(k):
    """variant k as two meshes: stem, centre and three leaves; the two spot leaves.
    One plant used to be seven geoms; two meshes draw the same shape much faster."""
    rnd = random.Random(k * 7919)
    h = rnd.uniform(0.17, 0.24)
    a, b = _Mesh(), _Mesh()
    leaf_v, leaf_f = _ellipsoid((0.085, 0.04, 0.008))
    for j, (w, qx, qy, qz, yaw) in enumerate(_leaf_quats(5, k)):
        r = 0.075
        pos = (r * math.cos(yaw), r * math.sin(yaw), h - 0.02 - 0.01 * (j % 2))
        (b if j in SPOT_LEAVES else a).add(leaf_v, leaf_f, _quat_mat(w, qx, qy, qz), pos)
    cv, cf = _ellipsoid((0.04, 0.04, 0.05), 10, 6)
    a.add(cv, cf, None, (0, 0, h))
    sv, sf = _ellipsoid((0.012, 0.012, h / 2), 6, 3)
    a.add(sv, sf, None, (0, 0, h / 2))
    return a, b


def build_mjcf():
    plants = plant_positions()
    meshes, geoms = [], []
    for k in range(VARIANTS):
        a, b = _plant_meshes(k)
        meshes += [a.xml(f"plant{k}a"), b.xml(f"plant{k}b")]
    for i, (x, y) in enumerate(plants):
        rnd = random.Random(i * 7919)
        k = rnd.randrange(VARIANTS)
        yaw = rnd.uniform(0, 360)
        grp = plant_group(i)
        geoms.append(f'<body name="p{i}" pos="{x:.3f} {y:.3f} 0" euler="0 0 {yaw:.1f}">')
        for part in "ab":
            geoms.append(f'<geom name="p{i}{part}" type="mesh" mesh="plant{k}{part}" material="leaf" '
                         f'rgba="0.2 0.55 0.22 1" group="{grp}" contype="0" conaffinity="0"/>')
        geoms.append('</body>')

    ridges = []
    for r in range(ROWS):
        ridges.append(f'<geom type="box" size="{(X1 - X0) / 2 + 0.4:.2f} 0.16 0.025" '
                      f'pos="{(X0 + X1) / 2:.2f} {r * ROW_GAP:.2f} 0.0" material="ridge"/>')

    return f"""
<mujoco model="quicx-field">
  <visual>
    <global offwidth="1920" offheight="1080" fovy="45"/>
    <quality shadowsize="4096" offsamples="8"/>
    <headlight ambient="0.32 0.33 0.36" diffuse="0.25 0.25 0.25" specular="0.05 0.05 0.05"/>
    <map fogstart="4" fogend="16" haze="0.5" shadowclip="7"/>
    <rgba fog="0.72 0.80 0.86 1" haze="0.86 0.90 0.94 1"/>
  </visual>
  <asset>
    {''.join(meshes)}
    <texture name="sky" type="skybox" builtin="gradient" rgb1="0.62 0.75 0.88" rgb2="0.95 0.93 0.88" width="512" height="512"/>
    <texture name="soil" type="2d" builtin="flat" rgb1="0.36 0.27 0.20" rgb2="0.27 0.20 0.15" mark="random" random="0.25" markrgb="0.45 0.36 0.27" width="512" height="512"/>
    <material name="soil" texture="soil" texrepeat="40 40" reflectance="0"/>
    <material name="ridge" rgba="0.30 0.22 0.16 1"/>
    <material name="leaf" specular="0.15" shininess="0.3"/>
    <material name="stem" rgba="0.25 0.42 0.18 1"/>
    <material name="body" rgba="0.075 0.153 0.188 1" specular="0.5" shininess="0.6"/>
    <material name="accent" rgba="1.0 0.34 0.0 1" specular="0.4" shininess="0.5" emission="0.15"/>
    <material name="steel" rgba="0.55 0.63 0.67 1" specular="0.8" shininess="0.9"/>
    <material name="rubber" rgba="0.06 0.06 0.07 1" specular="0.1"/>
    <material name="lens" rgba="0.05 0.08 0.12 1" specular="1" shininess="1"/>
  </asset>
  <worldbody>
    <light name="sun" directional="true" pos="0 0 10" dir="-0.35 -0.25 -1" diffuse="0.85 0.82 0.76" specular="0.2 0.2 0.2" castshadow="true"/>
    <geom name="ground" type="plane" size="40 40 0.1" pos="8 3.5 0" material="soil"/>
    {''.join(ridges)}
    {''.join(geoms)}
    <body name="rover" mocap="true" pos="0 0.5 0">
      <geom type="box" size="0.36 0.21 0.07" pos="0 0 0.25" material="body"/>
      <geom type="box" size="0.30 0.17 0.025" pos="0 0 0.335" material="steel"/>
      <geom type="box" size="0.362 0.212 0.012" pos="0 0 0.205" material="accent"/>
      <geom type="box" size="0.06 0.22 0.05" pos="0.33 0 0.18" material="body"/>
      <geom type="box" size="0.06 0.22 0.05" pos="-0.33 0 0.18" material="body"/>
      <geom type="capsule" size="0.018" fromto="0 0 0.34 0 0 0.86" material="steel"/>
      <geom type="box" size="0.05 0.17 0.035" pos="0 0 0.86" material="body"/>
      <geom type="box" size="0.045 0.045 0.035" pos="0 0.19 0.86" material="accent"/>
      <geom type="box" size="0.045 0.045 0.035" pos="0 -0.19 0.86" material="accent"/>
      <geom type="cylinder" size="0.022 0.01" pos="0 0.237 0.86" quat="0.7071 -0.7071 0 0" material="lens"/>
      <geom type="cylinder" size="0.022 0.01" pos="0 -0.237 0.86" quat="0.7071 0.7071 0 0" material="lens"/>
      <geom type="cylinder" size="0.06 0.03" pos="0.18 0 0.39" material="steel"/>
      <geom type="cylinder" size="0.045 0.012" pos="0.18 0 0.43" material="accent"/>
      <geom type="capsule" size="0.006" fromto="-0.26 0.12 0.34 -0.26 0.12 0.72" material="steel"/>
      <geom type="sphere" size="0.016" pos="-0.26 0.12 0.73" material="accent"/>
      <camera name="cam_left"  pos="0  0.20 0.86" xyaxes="1 0 0 0 0.906 0.423" fovy="52"/>
      <camera name="cam_right" pos="0 -0.20 0.86" xyaxes="-1 0 0 0 -0.906 0.423" fovy="52"/>
      <body name="w0" pos="0.25 0.27 0.11"><joint name="j0" type="hinge" axis="0 1 0"/>
        <geom type="cylinder" size="0.11 0.04" quat="0.7071 0.7071 0 0" material="rubber"/>
        <geom type="box" size="0.07 0.045 0.012" material="steel"/></body>
      <body name="w1" pos="-0.25 0.27 0.11"><joint name="j1" type="hinge" axis="0 1 0"/>
        <geom type="cylinder" size="0.11 0.04" quat="0.7071 0.7071 0 0" material="rubber"/>
        <geom type="box" size="0.07 0.045 0.012" material="steel"/></body>
      <body name="w2" pos="0.25 -0.27 0.11"><joint name="j2" type="hinge" axis="0 1 0"/>
        <geom type="cylinder" size="0.11 0.04" quat="0.7071 0.7071 0 0" material="rubber"/>
        <geom type="box" size="0.07 0.045 0.012" material="steel"/></body>
      <body name="w3" pos="-0.25 -0.27 0.11"><joint name="j3" type="hinge" axis="0 1 0"/>
        <geom type="cylinder" size="0.11 0.04" quat="0.7071 0.7071 0 0" material="rubber"/>
        <geom type="box" size="0.07 0.045 0.012" material="steel"/></body>
    </body>
  </worldbody>
</mujoco>
"""


class Field:
    """Plants, disease patches and the geom ids to recolour them."""

    def __init__(self, model):
        import mujoco
        self.pos = np.array(plant_positions())
        self.n = len(self.pos)
        self.leaf_geoms = []     # per plant: (main mesh, spot-leaf mesh)
        for i in range(self.n):
            self.leaf_geoms.append([mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_GEOM, f"p{i}{part}")
                                    for part in "ab"])
        self.sick = np.zeros(self.n, bool)
        self.patch_of = np.full(self.n, -1)
        self.patches = []   # list of lists of plant indices

    def new_season(self, model, seed, patches_per_row=(1, 3), length=(4, 8)):
        rnd = random.Random(seed)
        self.sick[:] = False
        self.patch_of[:] = -1
        self.patches = []
        for r in range(ROWS):
            for _ in range(rnd.randint(*patches_per_row)):
                ln = rnd.randint(*length)
                start = rnd.randint(1, PLANTS_PER_ROW - ln - 1)
                idx = [r * PLANTS_PER_ROW + k for k in range(start, start + ln)]
                if any(self.sick[i] for i in idx):
                    continue
                pid = len(self.patches)
                self.patches.append(idx)
                for i in idx:
                    self.sick[i] = True
                    self.patch_of[i] = pid
        for i in range(self.n):
            rnd2 = random.Random(seed * 100003 + i)
            for k, g in enumerate(self.leaf_geoms[i]):
                if self.sick[i]:
                    c = SICK_SPOT if k == 1 else SICK
                    j = rnd2.uniform(-0.04, 0.04)
                    model.geom_rgba[g] = (c[0] + j, c[1] + j, c[2], 1)
                else:
                    c = HEALTHY[rnd2.randrange(len(HEALTHY))]
                    model.geom_rgba[g] = (*c, 1)


def _chaikin(pts, n):
    for _ in range(n):
        out = []
        m = len(pts)
        for i in range(m):
            p, q = pts[i], pts[(i + 1) % m]
            out.append((0.75 * p[0] + 0.25 * q[0], 0.75 * p[1] + 0.25 * q[1]))
            out.append((0.25 * p[0] + 0.75 * q[0], 0.25 * p[1] + 0.75 * q[1]))
        pts = out
    return pts


class Path:
    """A closed loop over the field: up one lane, down the next, back to the start."""

    def __init__(self):
        a, b = X0 - 0.9, X1 + 0.9
        wp = []
        lanes = [r * ROW_GAP + ROW_GAP / 2 for r in range(0, ROWS, 2)]
        for i, y in enumerate(lanes):
            if i % 2 == 0:
                wp += [(a, y), (b, y)]
            else:
                wp += [(b, y), (a, y)]
        # straight lanes must stay straight: add points along them before smoothing
        dense = []
        for i in range(len(wp)):
            p, q = wp[i], wp[(i + 1) % len(wp)]
            seg = math.dist(p, q)
            k = max(1, int(seg / 0.5))
            for t in range(k):
                dense.append((p[0] + (q[0] - p[0]) * t / k, p[1] + (q[1] - p[1]) * t / k))
        pts = np.array(_chaikin(dense, 4))
        seg = np.linalg.norm(np.diff(np.vstack([pts, pts[:1]]), axis=0), axis=1)
        self.pts = pts
        self.s = np.concatenate([[0], np.cumsum(seg)])
        self.length = self.s[-1]

    def at(self, s):
        s = s % self.length
        i = int(np.searchsorted(self.s, s, side="right") - 1)
        i = min(i, len(self.pts) - 1)
        p, q = self.pts[i], self.pts[(i + 1) % len(self.pts)]
        t = (s - self.s[i]) / max(self.s[i + 1] - self.s[i], 1e-9)
        x, y = p + (q - p) * t
        # heading from a point a little ahead, so turns look smooth
        j = (i + 2) % len(self.pts)
        k = (i - 1) % len(self.pts)
        d = self.pts[j] - self.pts[k]
        return float(x), float(y), math.atan2(d[1], d[0])


def visible(field, x, y, yaw, cam):
    """Plants in a side camera's view: cam 0 looks left of the heading, cam 1 right."""
    dx = field.pos[:, 0] - x
    dy = field.pos[:, 1] - y
    c, s = math.cos(yaw), math.sin(yaw)
    fwd = dx * c + dy * s
    lat = -dx * s + dy * c
    if cam == 1:
        lat = -lat
    m = (lat > 0.25) & (lat < 0.85) & (np.abs(fwd) < 0.5)
    return np.nonzero(m)[0]
