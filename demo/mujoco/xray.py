"""Inside the simulations: MuJoCo's own views of what the demo's machines do.

    python3 xray.py OUT_DIR

Writes, at 1920 x 1080, 30 frames a second:

  line-contacts.mp4    the Panda pushing corroded parts off the belt, with every contact
                       point and contact force MuJoCo computes (collision shapes see-through)
  drone-thrust.mp4     the X2 in flight: the thrust of each of its four rotors as an
                       arrow, its centre of mass, and the path it follows
  thermal-pipeline.mp4 how a thermal frame is made: the camera's view, MuJoCo's
                       segmentation (which geom each pixel shows), temperature per geom
                       plus noise, and the pixels the detector counts as hot
  panda-joints.mp4     the Panda's seven joints and their axes, moving through their range
  x2-anatomy.mp4       the X2's collision shapes, rotor sites, mass and inertia

These are live simulations of the same scenes and controllers, without the
queues: here the arm pushes every corroded part (ground truth), so the push is
always in the shot.
"""
import math
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

W, H, FPS = 1920, 1080, 30


def encoder(path):
    return subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "fast",
                             "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", path],
                            stdin=subprocess.PIPE)


def arrow(mj, scn, a, b, width, rgba):
    if scn.ngeom >= scn.maxgeom:
        return
    g = scn.geoms[scn.ngeom]
    mj.mjv_initGeom(g, mj.mjtGeom.mjGEOM_ARROW, np.zeros(3), np.zeros(3), np.eye(3).flatten(),
                    np.asarray(rgba, np.float32))
    mj.mjv_connector(g, mj.mjtGeom.mjGEOM_ARROW, width, np.asarray(a, float), np.asarray(b, float))
    g.emission = 0.5
    scn.ngeom += 1


def sphere(mj, scn, p, r, rgba):
    if scn.ngeom >= scn.maxgeom:
        return
    g = scn.geoms[scn.ngeom]
    mj.mjv_initGeom(g, mj.mjtGeom.mjGEOM_SPHERE, np.array([r, 0, 0]), np.asarray(p, float), np.eye(3).flatten(),
                    np.asarray(rgba, np.float32))
    g.emission = 0.5
    scn.ngeom += 1


# ---------------------------------------------------------------- the push, with contacts
def line_contacts(out, seconds=18.0):
    import mujoco
    import line_scene as L
    L.RUST_P = 0.55
    m = L.build()
    d = mujoco.MjData(m)
    arms = [L.Arm(m, d, k) for k in range(2)]
    for a in arms:
        a.reset(d)
    line = L.Line(m, d, 21)
    for _ in range(600):
        for a in arms:
            a.target = a.ready
            a.ik(d)
        mujoco.mj_step(m, d)
    m.vis.map.force = 0.6
    m.vis.scale.contactwidth = 0.06
    m.vis.scale.contactheight = 0.012
    m.vis.scale.forcewidth = 0.035
    opt = mujoco.MjvOption()
    opt.flags[mujoco.mjtVisFlag.mjVIS_CONTACTPOINT] = 1
    opt.flags[mujoco.mjtVisFlag.mjVIS_CONTACTFORCE] = 1
    opt.geomgroup[3] = 1                      # the Panda's collision shapes
    opt.flags[mujoco.mjtVisFlag.mjVIS_TRANSPARENT] = 1
    r = mujoco.Renderer(m, H, W)
    cam = mujoco.MjvCamera()
    ff = encoder(out)
    arm = arms[0]
    decided = set()
    sim_t = 0.0
    warm = 9.0                                # belt time before filming: parts reach the arm
    steps = int(round(1 / FPS / m.opt.timestep))
    n_frames = int((warm + seconds) * FPS)
    for f in range(n_frames):
        for _ in range(steps):
            line.drive(m.opt.timestep)
            sim_t += m.opt.timestep
            for a in arms:
                if a.job:
                    i, ts = a.job
                    a.target = a.plan(line.pos(a.k, i)[0], sim_t - ts)
                    if sim_t - ts > a.PHASES[-1]:
                        a.job = None
                else:
                    a.target = a.ready
                a.ik(d)
            mujoco.mj_step(m, d)
        line.tick(sim_t)
        for i in np.nonzero(line.active)[0]:
            s = int(line.serial[i])
            if s in decided or line.state[0, i]:
                continue
            if line.pos(0, i)[0] >= L.COMMIT_X:
                decided.add(s)
                if line.rust[i] and (arm.job is None or sim_t - arm.job[1] > arm.PHASES[2]):
                    arm.job = (int(i), sim_t)
        if f < warm * FPS:
            continue
        u = (f - warm * FPS) / (seconds * FPS)
        cam.lookat[:] = [L.PUSH_X + 0.02, 0.04, L.BELT_Z]
        cam.distance, cam.azimuth, cam.elevation = 0.95, 238 + 40 * u, -24
        r.update_scene(d, cam, scene_option=opt)
        ff.stdin.write(np.ascontiguousarray(r.render()).tobytes())
    ff.stdin.close()
    ff.wait()


# ---------------------------------------------------------------- the drone, with its thrust
def drone_thrust(out, seconds=16.0):
    import mujoco
    import drone_scene as D
    m, hot = D.build(5)
    d = mujoco.MjData(m)
    fl = D.Flight(m, d)
    path = D.Path()
    s = 0.0
    p0, d0, _ = path.at(s)
    yaw = math.atan2(d0[1], d0[0])
    fl.place([p0[0], p0[1], D.ALT], yaw)
    mujoco.mj_forward(m, d)
    m.vis.map.znear = 0.002                   # relative to the farm's extent: about 12 cm
    m.vis.map.zfar = 4.0
    opt = mujoco.MjvOption()
    r = mujoco.Renderer(m, H, W)
    cam = mujoco.MjvCamera()
    ff = encoder(out)
    steps = int(round(1 / FPS / m.opt.timestep))
    sites = [m.actuator_trnid[a, 0] for a in fl.acts]
    look = None
    az = None
    skip = int(30 * FPS)                      # start in the first turn
    for f in range(skip + int(seconds * FPS)):
        for _ in range(steps):
            p, dv, v = path.at(s)
            yd = math.atan2(dv[1], dv[0])
            dy = (yd - yaw + math.pi) % (2 * math.pi) - math.pi
            yaw += max(-1.2 * m.opt.timestep, min(1.2 * m.opt.timestep, dy))
            fl.control(np.array([p[0], p[1], D.ALT]), np.array([dv[0] * v, dv[1] * v, 0.0]), np.zeros(3), yaw)
            mujoco.mj_step(m, d)
            s += v * m.opt.timestep
        if f < skip:
            continue
        q = fl.pos().copy()
        look = q if look is None else look + (q - look) * 0.25
        target_az = math.degrees(yaw) + 150
        az = target_az if az is None else az + ((target_az - az + 180) % 360 - 180) * 0.05
        cam.lookat[:] = look
        cam.distance, cam.elevation, cam.azimuth = 2.6, -16, az
        r.update_scene(d, cam, scene_option=opt)
        scn = r.scene
        for a, site in zip(fl.acts, sites):
            pos = d.site_xpos[site]
            z = d.site_xmat[site].reshape(3, 3)[:, 2]
            length = 0.05 + 0.7 * d.ctrl[a] / fl.fmax
            arrow(mujoco, scn, pos, pos + z * length, 0.018, (1.0, 0.34, 0.0, 1.0))
        for k in range(1, 30):                # the path ahead
            pa, _, _ = path.at(s + k * 1.2)
            sphere(mujoco, scn, [pa[0], pa[1], D.ALT], 0.05, (1, 1, 1, 0.5))
        ff.stdin.write(np.ascontiguousarray(r.render()).tobytes())
    ff.stdin.close()
    ff.wait()


# ---------------------------------------------------------------- the thermal frame, step by step
def thermal_pipeline(out, seconds=14.0):
    import mujoco
    import pygame
    import drone_scene as D
    import theme as T
    import worker
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.display.init()
    pygame.font.init()
    m, hot = D.build(5)
    d = mujoco.MjData(m)
    fl = D.Flight(m, d)
    path = D.Path()
    therm = D.Thermal(m, hot, 5)
    gid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "gimbal")
    mocap = m.body_mocapid[gid]
    rgb_r = mujoco.Renderer(m, 120 * 3, 160 * 3)
    seg_r = mujoco.Renderer(m, D.TH_H, D.TH_W)
    seg_r.enable_segmentation_rendering()
    opt = mujoco.MjvOption()
    opt.geomgroup[:] = 0
    opt.geomgroup[0] = opt.geomgroup[4] = 1
    rgb_opt = mujoco.MjvOption()
    rng = np.random.default_rng(3)
    hue = rng.random(m.ngeom + 1)
    palette = np.stack([90 + 120 * hue, 110 + 90 * ((hue * 7) % 1), 140 + 80 * ((hue * 13) % 1)], -1).astype(np.uint8)
    palette[-1] = (10, 23, 29)
    s = 0.0
    p0, d0, _ = path.at(s)
    yaw = math.atan2(d0[1], d0[0])
    fl.place([p0[0], p0[1], D.ALT], yaw)
    steps = int(round(1 / FPS / m.opt.timestep))
    ff = encoder(out)
    screen = pygame.Surface((W, H))
    # start where the camera passes a hotspot: fly until one is in view, then back up 3 s
    skip = 0
    probe = 0.0
    while True:
        pp, _, _ = path.at(probe)
        if any(math.hypot(pp[0] - x, pp[1] - y) < 2.0 for x, y, *_ in hot):
            break
        probe += 0.5
    s_start = max(0.0, probe - 3 * D.SPEED)
    while s < s_start:                        # fly there
        for _ in range(steps):
            p, dv, v = path.at(s)
            yd = math.atan2(dv[1], dv[0])
            dy = (yd - yaw + math.pi) % (2 * math.pi) - math.pi
            yaw += max(-1.2 * m.opt.timestep, min(1.2 * m.opt.timestep, dy))
            fl.control(np.array([p[0], p[1], D.ALT]), np.array([dv[0] * v, dv[1] * v, 0.0]), np.zeros(3), yaw)
            mujoco.mj_step(m, d)
            s += v * m.opt.timestep
        skip += 1
    hot_px = []                               # per frame, for the video's counter
    for f in range(int(seconds * FPS)):
        for _ in range(steps):
            p, dv, v = path.at(s)
            yd = math.atan2(dv[1], dv[0])
            dy = (yd - yaw + math.pi) % (2 * math.pi) - math.pi
            yaw += max(-1.2 * m.opt.timestep, min(1.2 * m.opt.timestep, dy))
            fl.control(np.array([p[0], p[1], D.ALT]), np.array([dv[0] * v, dv[1] * v, 0.0]), np.zeros(3), yaw)
            mujoco.mj_step(m, d)
            s += v * m.opt.timestep
        q = fl.pos()
        d.mocap_pos[mocap] = q - [0, 0, 0.15]
        d.mocap_quat[mocap] = [math.cos(yaw / 2), 0, 0, math.sin(yaw / 2)]
        mujoco.mj_forward(m, d)
        rgb_r.update_scene(d, "thermal", scene_option=rgb_opt)
        rgb = rgb_r.render()
        seg_r.update_scene(d, "thermal", scene_option=opt)
        seg = seg_r.render()[..., 0]
        ids = np.where(seg < 0, m.ngeom, seg)
        img, _ = therm.frame(d)
        temp_rgb = D.thermal_rgb(img)
        mask = worker.hot_mask(img)
        det = (temp_rgb * 0.35).astype(np.uint8)
        det[mask] = (255, 87, 0)
        panels = [rgb, palette[ids], temp_rgb, det]
        screen.fill(T.BG)
        for k, img_k in enumerate(panels):    # 2 x 2, each 4:3, 560 x 420, room beside each for the video's words
            x = (96, 980)[k % 2]
            y = (150, 610)[k // 2]
            surf = pygame.image.frombuffer(np.ascontiguousarray(img_k).tobytes(), (img_k.shape[1], img_k.shape[0]), "RGB")
            screen.blit(pygame.transform.scale(surf, (560, 420)), (x, y))
        n = int(mask.sum())
        hot_px.append(n)
        ff.stdin.write(pygame.image.tobytes(screen, "RGB"))
    ff.stdin.close()
    ff.wait()
    import json
    with open(out.replace(".mp4", ".json"), "w") as f:
        json.dump({"hot_px": hot_px, "hot_min": worker.HOT_MIN, "hot_max": worker.HOT_MAX}, f)


# ---------------------------------------------------------------- the robots themselves
def panda_joints(out, seconds=10.0):
    import mujoco
    import line_scene as L
    spec = mujoco.MjSpec.from_string(f'''<mujoco><visual><global offwidth="1920" offheight="1088"/>
      <headlight ambient="0.35 0.35 0.35" diffuse="0.6 0.6 0.6"/></visual>
      <asset><texture name="sky" type="skybox" builtin="flat" rgb1="0.04 0.09 0.11" rgb2="0.04 0.09 0.11" width="8" height="8"/>
      <texture name="g" type="2d" builtin="checker" rgb1="0.09 0.16 0.19" rgb2="0.08 0.15 0.18" width="256" height="256"/>
      <material name="g" texture="g" texrepeat="8 8"/></asset>
      <worldbody><light directional="true" dir="-0.3 0.3 -1" diffuse="0.6 0.6 0.6" castshadow="true"/>
      <geom type="plane" size="3 3 0.1" material="g"/></worldbody></mujoco>''')
    arm = mujoco.MjSpec.from_file(L.PANDA)
    spec.worldbody.add_frame().attach_body(arm.body("link0"), "p/", "")
    m = spec.compile()
    d = mujoco.MjData(m)
    jn = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, f"p/joint{i}") for i in range(1, 8)]
    adr = [m.jnt_qposadr[j] for j in jn]
    lo, hi = m.jnt_range[jn, 0], m.jnt_range[jn, 1]
    home = np.array([0.0, -0.785, 0.0, -2.356, 0.0, 1.571, 0.785])
    m.vis.scale.jointlength = 0.9
    m.vis.scale.jointwidth = 0.07
    opt = mujoco.MjvOption()
    opt.flags[mujoco.mjtVisFlag.mjVIS_JOINT] = 1
    r = mujoco.Renderer(m, H, W)
    cam = mujoco.MjvCamera()
    ff = encoder(out)
    for f in range(int(seconds * FPS)):
        t = f / FPS
        q = home + 0.35 * np.sin(2 * math.pi * t / 5 + np.arange(7) * 0.9)
        d.qpos[adr] = np.clip(q, lo, hi)
        mujoco.mj_forward(m, d)
        cam.lookat[:] = [0.2, 0, 0.42]
        cam.distance, cam.elevation, cam.azimuth = 1.45, -14, 125 + 24 * t
        r.update_scene(d, cam, scene_option=opt)
        ff.stdin.write(np.ascontiguousarray(r.render()).tobytes())
    ff.stdin.close()
    ff.wait()


def x2_anatomy(out, seconds=10.0):
    import mujoco
    import drone_scene as D
    spec = mujoco.MjSpec.from_string('''<mujoco><option gravity="0 0 0"/><visual><global offwidth="1920" offheight="1088"/>
      <headlight ambient="0.4 0.4 0.4" diffuse="0.6 0.6 0.6"/></visual>
      <asset><texture name="sky" type="skybox" builtin="flat" rgb1="0.04 0.09 0.11" rgb2="0.04 0.09 0.11" width="8" height="8"/></asset>
      <worldbody><light directional="true" dir="-0.3 0.3 -1" diffuse="0.6 0.6 0.6"/></worldbody></mujoco>''')
    x2 = mujoco.MjSpec.from_file(D.X2)
    x2.option.timestep = spec.option.timestep
    spec.worldbody.add_frame().attach_body(x2.body("x2"), "x2/", "")
    m = spec.compile()
    d = mujoco.MjData(m)
    opt = mujoco.MjvOption()
    opt.sitegroup[5] = 1
    r = mujoco.Renderer(m, H, W)
    fl = D.Flight(m, d)
    sites = [m.actuator_trnid[a, 0] for a in fl.acts]
    hover = fl.mass * 9.81 / 4
    cam = mujoco.MjvCamera()
    ff = encoder(out)
    for f in range(int(seconds * FPS)):
        t = f / FPS
        d.qpos[:3] = [0, 0, 0.1]
        d.qpos[3:7] = [1, 0, 0, 0]
        mujoco.mj_forward(m, d)
        cam.lookat[:] = [0, 0, 0.2]
        cam.distance, cam.elevation, cam.azimuth = 1.15, -20 + 8 * math.sin(t / 3), 30 + 36 * t
        r.update_scene(d, cam, scene_option=opt)
        for site in sites:                    # each rotor's thrust at hover: a quarter of the weight
            pos = d.site_xpos[site]
            arrow(mujoco, r.scene, pos, pos + np.array([0, 0, 0.06 + 0.5 * hover / fl.fmax]), 0.012,
                  (1.0, 0.34, 0.0, 1.0))
        ff.stdin.write(np.ascontiguousarray(r.render()).tobytes())
    ff.stdin.close()
    ff.wait()


SHOTS = {"line-contacts": line_contacts, "drone-thrust": drone_thrust, "thermal-pipeline": thermal_pipeline,
         "panda-joints": panda_joints, "x2-anatomy": x2_anatomy}


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "runs", "mujoco")
    only = sys.argv[2:] or list(SHOTS)
    os.makedirs(out, exist_ok=True)
    for name in only:
        SHOTS[name](os.path.join(out, f"{name}.mp4"))
        print("wrote", os.path.join(out, f"{name}.mp4"), flush=True)


if __name__ == "__main__":
    main()
