"""The inspection line: two identical conveyor lines, a Franka Emika Panda beside
each, an inspection camera over each belt, parts with corrosion or with a harmless
brown label, a reject bin and a shipping crate.

Line 0 acts on Quicx's verdicts, line 1 on the other queue's. Both lines get the
same parts at the same times, so everything upstream of the arms is the same.

The Panda is MuJoCo Menagerie's model, unchanged, attached twice with MjSpec. It
moves through its own joint position servos; the targets come from damped
least-squares inverse kinematics on a site between the fingertips. The belt drive
is modelled: a part on a belt is carried at belt speed along it. Everything else
(the push, the fall into the bin or the crate) is MuJoCo contact physics.
"""
import math
import os
import random

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PANDA = os.path.join(HERE, "menagerie", "franka_emika_panda", "panda.xml")

LINES_Y = (0.0, 1.7)          # belt centre lines
BELT_Z = 0.75                 # belt top
BELT_X0, BELT_X1 = -1.7, 1.45
BELT_HW = 0.13                # half width
SPEED = 0.30                  # m/s
CAM_X = -0.80                 # inspection station: three cameras, top and both sides
CAM_H = 0.18                  # each camera's distance to the part's centre line
CAM_W, CAM_HH = 192, 128      # pixels
CAM_FOVY = 25.0               # degrees: 0.12 m of belt in view, so one part at a time
CAMS = ("top", "near side", "far side")
PUSH_X = 0.52                 # the arm sweeps parts off here
COMMIT_X = PUSH_X - 0.16      # a verdict must be in before a part reaches this point
ARM_Y = -0.42                 # Panda base, relative to its belt
BIN_Y = 0.36                  # reject bin centre, relative to its belt
PART = (0.032, 0.032, 0.022)  # half sizes
POOL = 22                     # part bodies per line, recycled
MIN_GAP, MEAN_GAP = 0.34, 0.48  # m between parts on the belt
RUST_P, LABEL_P = 0.20, 0.24  # share of parts with corrosion (on the top or on one side), with a label

METAL = (0.40, 0.41, 0.42)
RUST = (0.30, 0.105, 0.03)
LABEL = (0.30, 0.25, 0.19)


def view_half_x():
    """half the belt length an inspection camera sees, in metres"""
    return CAM_H * math.tan(math.radians(CAM_FOVY) / 2) * CAM_W / CAM_HH


def _world_xml():
    belts = []
    for k, y in enumerate(LINES_Y):
        L = (BELT_X1 - BELT_X0) / 2
        cx = (BELT_X1 + BELT_X0) / 2
        legs = "".join(
            f'<geom type="box" size="0.025 0.025 {BELT_Z / 2 - 0.02}" pos="{x} {y + s * (BELT_HW - 0.03)} {BELT_Z / 2 - 0.02}" material="frame"/>'
            for x in (BELT_X0 + 0.1, cx, BELT_X1 - 0.1) for s in (-1, 1))
        hood_x = CAM_X
        belts.append(f'''
    <body name="line{k}" pos="0 0 0">
      <geom name="belt{k}" type="box" size="{L} {BELT_HW} 0.02" pos="{cx} {y} {BELT_Z - 0.02}" material="belt" friction="0.7 0.005 0.0001"/>
      <geom type="box" size="{L} 0.012 0.035" pos="{cx} {y - BELT_HW - 0.012} {BELT_Z - 0.045}" material="alu"/>
      <geom type="box" size="{L} 0.012 0.035" pos="{cx} {y + BELT_HW + 0.012} {BELT_Z - 0.045}" material="alu"/>
      <geom type="cylinder" size="0.04 {BELT_HW}" pos="{BELT_X0} {y} {BELT_Z - 0.04}" quat="0.7071 0.7071 0 0" material="alu"/>
      <geom type="cylinder" size="0.04 {BELT_HW}" pos="{BELT_X1} {y} {BELT_Z - 0.04}" quat="0.7071 0.7071 0 0" material="alu"/>
      {legs}
      <geom type="box" size="0.012 0.012 {(CAM_H + 0.08) / 2}" pos="{hood_x - 0.24} {y - BELT_HW - 0.12} {BELT_Z + (CAM_H + 0.08) / 2}" material="alu" contype="0" conaffinity="0"/>
      <geom type="box" size="0.012 0.012 {(CAM_H + 0.08) / 2}" pos="{hood_x - 0.24} {y + BELT_HW + 0.12} {BELT_Z + (CAM_H + 0.08) / 2}" material="alu" contype="0" conaffinity="0"/>
      <geom type="box" size="0.025 {BELT_HW + 0.14} 0.012" pos="{hood_x - 0.24} {y} {BELT_Z + CAM_H + 0.08}" material="hood" contype="0" conaffinity="0"/>
      <geom type="box" size="0.12 0.012 0.008" pos="{hood_x - 0.12} {y} {BELT_Z + CAM_H + 0.07}" material="hood" contype="0" conaffinity="0"/>
      <geom type="box" size="0.02 0.02 0.02" pos="{hood_x} {y} {BELT_Z + PART[2] + CAM_H + 0.02}" material="camera" contype="0" conaffinity="0"/>
      <geom type="box" size="0.11 0.11 {(BELT_Z - 0.05) / 2}" pos="{PUSH_X} {y + ARM_Y} {(BELT_Z - 0.05) / 2}" material="frame"/>
      <camera name="inspect{k}_0" pos="{CAM_X} {y} {BELT_Z + PART[2] + CAM_H}" xyaxes="1 0 0 0 1 0" fovy="{CAM_FOVY}"/>
      <camera name="inspect{k}_1" pos="{CAM_X} {y - CAM_H} {BELT_Z + PART[2]}" xyaxes="1 0 0 0 0 1" fovy="{CAM_FOVY}"/>
      <camera name="inspect{k}_2" pos="{CAM_X} {y + CAM_H} {BELT_Z + PART[2]}" xyaxes="-1 0 0 0 0 1" fovy="{CAM_FOVY}"/>
      <geom type="box" size="0.02 0.02 0.02" pos="{CAM_X} {y - CAM_H - 0.02} {BELT_Z + PART[2]}" material="camera" contype="0" conaffinity="0"/>
      <geom type="box" size="0.02 0.02 0.02" pos="{CAM_X} {y + CAM_H + 0.02} {BELT_Z + PART[2]}" material="camera" contype="0" conaffinity="0"/>
      <geom type="box" size="0.24 0.13 0.008" pos="{PUSH_X} {y + BIN_Y} 0.40" material="bin"/>
      <geom type="box" size="0.24 0.008 0.10" pos="{PUSH_X} {y + BIN_Y - 0.13} 0.50" material="bin"/>
      <geom type="box" size="0.24 0.008 0.10" pos="{PUSH_X} {y + BIN_Y + 0.13} 0.50" material="bin"/>
      <geom type="box" size="0.008 0.13 0.10" pos="{PUSH_X - 0.24} {y + BIN_Y} 0.50" material="bin"/>
      <geom type="box" size="0.008 0.13 0.10" pos="{PUSH_X + 0.24} {y + BIN_Y} 0.50" material="bin"/>
      <geom type="box" size="0.24 0.13 0.20" pos="{PUSH_X} {y + BIN_Y} 0.192" material="frame"/>
      <geom type="box" size="0.20 0.22 0.008" pos="{BELT_X1 + 0.30} {y} 0.30" material="crate"/>
      <geom type="box" size="0.20 0.008 0.08" pos="{BELT_X1 + 0.30} {y - 0.22} 0.38" material="crate"/>
      <geom type="box" size="0.20 0.008 0.08" pos="{BELT_X1 + 0.30} {y + 0.22} 0.38" material="crate"/>
      <geom type="box" size="0.008 0.22 0.08" pos="{BELT_X1 + 0.10} {y} 0.38" material="crate"/>
      <geom type="box" size="0.008 0.22 0.08" pos="{BELT_X1 + 0.50} {y} 0.38" material="crate"/>
      <geom type="box" size="0.20 0.22 0.146" pos="{BELT_X1 + 0.30} {y} 0.146" material="frame"/>
    </body>''')
    parts = []
    for k, y in enumerate(LINES_Y):
        for i in range(POOL):
            px, py = park(k, i)
            parts.append(f'''
    <body name="part{k}_{i}" pos="{px} {py} {PART[2]}">
      <freejoint name="pj{k}_{i}"/>
      <geom name="pg{k}_{i}" type="box" size="{PART[0]} {PART[1]} {PART[2]}" material="metal" mass="0.12" friction="0.7 0.005 0.0001"/>
      <geom name="rust{k}_{i}" type="box" size="0.012 0.009 0.0008" pos="0 0 {PART[2]}" rgba="{RUST[0]} {RUST[1]} {RUST[2]} 0" contype="0" conaffinity="0" mass="0"/>
      <geom name="label{k}_{i}" type="box" size="0.017 0.011 0.0008" pos="0 0 {PART[2]}" rgba="{LABEL[0]} {LABEL[1]} {LABEL[2]} 0" contype="0" conaffinity="0" mass="0"/>
    </body>''')
    return f'''<mujoco model="inspection line">
  <compiler autolimits="true"/>
  <option timestep="0.002" integrator="implicitfast"/>
  <visual>
    <global offwidth="1920" offheight="1088"/>
    <quality shadowsize="4096"/>
    <headlight ambient="0.32 0.32 0.32" diffuse="0.5 0.5 0.5" specular="0.05 0.05 0.05"/>
    <map znear="0.01" zfar="60"/>
  </visual>
  <asset>
    <texture name="sky" type="skybox" builtin="flat" rgb1="0.04 0.09 0.11" rgb2="0.04 0.09 0.11" width="32" height="32"/>
    <texture name="floor" type="2d" builtin="checker" rgb1="0.19 0.21 0.22" rgb2="0.185 0.205 0.215" width="512" height="512"/>
    <material name="floor" texture="floor" texrepeat="12 12" reflectance="0.05"/>
    <material name="belt" rgba="0.11 0.12 0.13 1"/>
    <material name="alu" rgba="0.62 0.65 0.68 1" specular="0.5" shininess="0.6"/>
    <material name="frame" rgba="0.24 0.27 0.29 1"/>
    <material name="hood" rgba="0.18 0.20 0.22 1"/>
    <material name="camera" rgba="0.08 0.08 0.09 1"/>
    <material name="bin" rgba="0.62 0.22 0.03 1"/>
    <material name="crate" rgba="0.42 0.46 0.48 1"/>
    <material name="metal" rgba="{METAL[0]} {METAL[1]} {METAL[2]} 1" specular="0.4" shininess="0.5"/>
  </asset>
  <worldbody>
    <light directional="true" pos="0 0 5" dir="-0.25 0.35 -1" diffuse="0.62 0.62 0.62" specular="0.15 0.15 0.15" castshadow="true"/>
    <light directional="true" pos="0 0 5" dir="0.6 -0.5 -0.6" diffuse="0.22 0.22 0.22" specular="0 0 0" castshadow="false"/>
    <geom name="floor" type="plane" size="12 12 0.1" material="floor"/>
    {"".join(belts)}
    {"".join(parts)}
  </worldbody>
</mujoco>'''


def park(line, i):
    """where an unused part waits, out of view"""
    return -4.5 - 0.12 * (i % 11), LINES_Y[line] + 0.12 * (i // 11) - 0.06


def build():
    """the whole scene: world plus two Pandas, as an MjModel"""
    import mujoco
    spec = mujoco.MjSpec.from_string(_world_xml())
    for k, y in enumerate(LINES_Y):
        arm = mujoco.MjSpec.from_file(PANDA)
        hand = arm.body("hand")
        hand.add_site(name="tip", pos=[0, 0, 0.1034], size=[0.006, 0, 0])
        frame = spec.worldbody.add_frame(pos=[PUSH_X, y + ARM_Y, BELT_Z - 0.05], quat=[0.7071068, 0, 0, 0.7071068])
        frame.attach_body(arm.body("link0"), f"a{k}_", "")
    return spec.compile()


class Arm:
    """one Panda: inverse kinematics to a site between the fingertips, and the push"""

    HOME = np.array([0.0, -0.3, 0.0, -2.2, 0.0, 1.95, 0.785])

    def __init__(self, model, data, k):
        import mujoco
        self.mj, self.m, self.k = mujoco, model, k
        self.y = LINES_Y[k]
        name = lambda n: f"a{k}_{n}"   # noqa: E731
        self.jnt = [mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, name(f"joint{i}")) for i in range(1, 8)]
        self.qadr = np.array([model.jnt_qposadr[j] for j in self.jnt])
        self.dadr = np.array([model.jnt_dofadr[j] for j in self.jnt])
        self.act = [mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, name(f"actuator{i}")) for i in range(1, 9)]
        self.site = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_SITE, name("tip"))
        fj = [mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, name(f"finger_joint{i}")) for i in (1, 2)]
        self.fadr = [model.jnt_qposadr[j] for j in fj]
        # tool pointing down, fingers across the belt
        self.R = np.array([[1, 0, 0], [0, -1, 0], [0, 0, -1]], float)
        self.ready = np.array([PUSH_X - 0.08, self.y - 0.13, BELT_Z + 0.20])
        self.target = self.ready.copy()
        self.job = None              # (part index, start time)
        self.queue = []
        self.jacp = np.zeros((3, model.nv))
        self.jacr = np.zeros((3, model.nv))
        self.pushes = 0

    def reset(self, data):
        data.qpos[self.qadr] = self.HOME
        data.ctrl[self.act[:7]] = self.HOME
        data.ctrl[self.act[7]] = 0                # gripper closed: a pusher
        for a in self.fadr:
            data.qpos[a] = 0.0

    def ik(self, data):
        mj = self.mj
        mj.mj_jacSite(self.m, data, self.jacp, self.jacr, self.site)
        J = np.vstack([self.jacp[:, self.dadr], self.jacr[:, self.dadr]])
        p = data.site_xpos[self.site]
        Rc = data.site_xmat[self.site].reshape(3, 3)
        e_p = self.target - p
        Re = self.R @ Rc.T
        e_r = 0.5 * np.array([Re[2, 1] - Re[1, 2], Re[0, 2] - Re[2, 0], Re[1, 0] - Re[0, 1]])
        e = np.concatenate([np.clip(e_p, -0.08, 0.08), np.clip(e_r, -0.3, 0.3)])
        lam = 0.05
        dq = J.T @ np.linalg.solve(J @ J.T + lam ** 2 * np.eye(6), e)
        q = data.qpos[self.qadr]
        null = (np.eye(7) - np.linalg.pinv(J) @ J) @ (self.HOME - q) * 0.05
        data.ctrl[self.act[:7]] = q + 1.6 * dq + null

    # ------------------------------------------------------------ the push
    PHASES = (0.30, 0.68, 0.92, 1.25)   # descend, sweep, lift, return (cumulative s)

    def plan(self, part_x, t):
        """the tip target for a push whose sweep started at t (s); part_x: the part's x now"""
        d, s, l, r = self.PHASES
        y_in, y_out = self.y - 0.085, self.y + 0.205
        z_lo, z_hi = BELT_Z + 0.028, BELT_Z + 0.20
        x = min(part_x, PUSH_X + 0.22)
        if t < d:
            u = _ease(t / d)
            return np.array([x, y_in, z_hi + (z_lo - z_hi) * u])
        if t < s:
            u = _ease((t - d) / (s - d))
            return np.array([x, y_in + (y_out - y_in) * u, z_lo])
        if t < l:
            u = _ease((t - s) / (l - s))
            return np.array([x, y_out, z_lo + (z_hi - z_lo) * u])
        u = _ease(min(1.0, (t - l) / (r - l)))
        return np.array([x + (self.ready[0] - x) * u, y_out + (self.ready[1] - y_out) * u, z_hi])

    @property
    def busy(self):
        return self.job is not None


def _ease(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


class Line:
    """the parts of both lines: spawning, the belt drive, where each part ended"""

    def __init__(self, model, data, seed):
        import mujoco
        self.mj, self.m, self.d = mujoco, model, data
        self.rnd = random.Random(seed)
        self.body = [[mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, f"part{k}_{i}") for i in range(POOL)]
                     for k in range(2)]
        jid = [[mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, f"pj{k}_{i}") for i in range(POOL)] for k in range(2)]
        self.qadr = [[model.jnt_qposadr[j] for j in row] for row in jid]
        self.vadr = [[model.jnt_dofadr[j] for j in row] for row in jid]
        self.rust_g = [[mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_GEOM, f"rust{k}_{i}") for i in range(POOL)] for k in range(2)]
        self.label_g = [[mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_GEOM, f"label{k}_{i}") for i in range(POOL)] for k in range(2)]
        self.part_g = [[mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_GEOM, f"pg{k}_{i}") for i in range(POOL)] for k in range(2)]
        # per pool slot, the same on both lines
        self.active = np.zeros(POOL, bool)
        self.serial = np.full(POOL, -1)          # part number, counted from 1
        self.rust = np.zeros(POOL, bool)
        self.face = np.zeros(POOL, np.int8)     # where the corrosion is: 0 top, 1 near side, 2 far side
        self.label = np.zeros(POOL, bool)
        self.marks = np.zeros((POOL, 4))         # rust x, y, label x, y on the top face
        self.yaw = np.zeros(POOL)
        self.state = np.zeros((2, POOL), np.uint8)   # per line: 0 on belt, 1 in the reject bin, 2 shipped
        self.since = np.zeros((2, POOL))             # when it got there
        self.next_gap = 0.0
        self.travel = 0.0                            # belt travel since the last part
        self.count = 0
        for k in range(2):
            for i in range(POOL):
                self._park(k, i)

    def _park(self, k, i):
        px, py = park(k, i)
        for g in (self.part_g[k][i], self.rust_g[k][i], self.label_g[k][i]):
            self.m.geom_rgba[g, 3] = 0.0          # out of sight
        a = self.qadr[k][i]
        self.d.qpos[a:a + 7] = [px, py, PART[2], 1, 0, 0, 0]
        self.d.qvel[self.vadr[k][i]:self.vadr[k][i] + 6] = 0

    def free_slot(self):
        idle = np.nonzero(~self.active)[0]
        if len(idle):
            return int(idle[0])
        # the oldest part that already ended in a bin or a crate on both lines
        done = [(max(self.since[0, i], self.since[1, i]), i) for i in range(POOL)
                if self.state[0, i] and self.state[1, i]]
        return min(done)[1] if done else None

    def spawn(self, now):
        i = self.free_slot()
        if i is None:
            return None
        r = self.rnd
        self.count += 1
        self.active[i] = True
        self.serial[i] = self.count
        self.rust[i] = r.random() < RUST_P
        self.face[i] = r.randrange(3)
        self.label[i] = r.random() < LABEL_P
        self.marks[i] = [r.uniform(-0.014, 0.014), r.uniform(-0.016, 0.016),
                         r.uniform(-0.010, 0.010), r.uniform(-0.014, 0.014)]
        if self.rust[i] and self.label[i] and self.face[i] == 0:       # keep them apart
            self.marks[i, 0], self.marks[i, 2] = -0.012, 0.010
        self.yaw[i] = r.uniform(-0.15, 0.15)
        for k in range(2):
            self.state[k, i] = 0
            self.since[k, i] = now
            self.apply_marks(k, i)
            a = self.qadr[k][i]
            c, s = math.cos(self.yaw[i] / 2), math.sin(self.yaw[i] / 2)
            self.d.qpos[a:a + 7] = [BELT_X0 + 0.06, LINES_Y[k], BELT_Z + PART[2] + 0.0005, c, 0, 0, s]
            self.d.qvel[self.vadr[k][i]:self.vadr[k][i] + 6] = [SPEED, 0, 0, 0, 0, 0]
        return i

    def apply_marks(self, k, i):
        m = self.m
        rg, lg = self.rust_g[k][i], self.label_g[k][i]
        m.geom_rgba[self.part_g[k][i], 3] = 1.0
        m.geom_rgba[rg, 3] = 1.0 if self.rust[i] else 0.0
        m.geom_rgba[lg, 3] = 1.0 if self.label[i] else 0.0
        f = self.face[i]
        if f == 0:
            m.geom_pos[rg] = [self.marks[i, 0], self.marks[i, 1], PART[2]]
            m.geom_size[rg] = [0.012, 0.009, 0.0008]
        else:
            side = -1 if f == 1 else 1
            m.geom_pos[rg] = [self.marks[i, 0], side * PART[1], self.marks[i, 1] * 0.5]
            m.geom_size[rg] = [0.012, 0.0008, 0.008]
        m.geom_pos[lg, :2] = self.marks[i, 2:]

    def pos(self, k, i):
        a = self.qadr[k][i]
        return self.d.qpos[a:a + 3]

    def drive(self, dt):
        """the belt carries what lies on it; called every physics step"""
        d = self.d
        for k in range(2):
            y = LINES_Y[k]
            for i in np.nonzero(self.active)[0]:
                a = self.qadr[k][i]
                x, py, z = d.qpos[a:a + 3]
                if BELT_X0 - 0.05 < x < BELT_X1 + 0.03 and abs(py - y) < BELT_HW + 0.01 and \
                        abs(z - (BELT_Z + PART[2])) < 0.012:
                    v = self.vadr[k][i]
                    d.qvel[v] = SPEED
        self.travel += SPEED * dt

    def tick(self, now):
        """spawn by belt travel, and note where parts ended; returns [(line, slot, 'bin' | 'crate')]"""
        if self.travel >= self.next_gap:
            if self.spawn(now) is not None:
                self.travel = 0.0
                self.next_gap = MIN_GAP + self.rnd.expovariate(1 / (MEAN_GAP - MIN_GAP))
        ended = []
        for k in range(2):
            y = LINES_Y[k]
            for i in np.nonzero(self.active)[0]:
                if self.state[k, i]:
                    continue
                x, py, z = self.pos(k, i)
                if z < BELT_Z - 0.12:
                    where = 1 if py > y + 0.18 else 2
                    self.state[k, i] = where
                    self.since[k, i] = now
                    ended.append((k, int(i), "bin" if where == 1 else "crate"))
        return ended

    def in_view(self):
        """the slot whose part the inspection camera sees now (line 0 = line 1 there), or None"""
        hx = view_half_x()
        best = None
        for i in np.nonzero(self.active)[0]:
            if self.state[0, i]:
                continue
            x = self.pos(0, i)[0]
            if abs(x - CAM_X) < hx + PART[0] * 0.6:
                if best is None or abs(x - CAM_X) < abs(self.pos(0, best)[0] - CAM_X):
                    best = int(i)
        return best

    def rust_in_view(self, i, cam):
        """is the corrosion patch of part i inside camera cam's view now"""
        if i is None or not self.rust[i] or self.face[i] != cam:
            return False
        x = self.pos(0, i)[0] + self.marks[i, 0]
        return abs(x - CAM_X) < view_half_x() - 0.004


def mark_mask(img):
    """the producer's cheap check: warm-coloured marks on a part, corrosion and
    labels alike (it cannot tell them apart; the model can)"""
    f = img.astype(np.float32) / 255.0
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    mx = f.max(-1)
    return (r > b * 1.3) & (r > g * 1.05) & (mx > 0.15) & (mx < 0.92)


def part_mask(img):
    """bright, neutral pixels: the top of a part"""
    f = img.astype(np.float32) / 255.0
    mx, mn = f.max(-1), f.min(-1)
    return (mn > 0.45) & ((mx - mn) < 0.12)


def cheap_level(img, present):
    """the frame's value level from the cheap check: 1 when the light barrier at
    the station sees no part, 3 a part without marks, 9 to 14 a part with warm
    marks (bigger marks, higher)"""
    if not present:
        return 1, 0
    marks = int(mark_mask(img[::2, ::2]).sum()) * 4      # a quarter of the pixels: cheap
    if marks < 60:
        return 3, marks
    return min(14, 9 + marks // 500), marks
