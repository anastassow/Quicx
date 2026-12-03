"""Film a recorded run: replay its MuJoCo state through cinematic cameras.

Each act, run with --record DIR, logs its MuJoCo state 30 times a second. This
script sets that state again frame by frame (no physics is stepped: it is the
same run) and renders it at 1920 x 1080 with shadows, through a camera move
chosen for the act, into DIR/film-<shot>.mp4.

    python3 film.py runs/rover
    python3 film.py runs/line --shot close
"""
import argparse
import json
import math
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

W, H, FPS = 1920, 1080, 30
LINE_CLOSE = (1.0, 250, -30)        # distance, azimuth (it turns 24 degrees over the run), elevation
DRONE_CLOSE = (3.2, 11.0, -26)      # look this far below the drone, distance, elevation


def encoder(path):
    return subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "fast", "-crf", "21",
                             "-pix_fmt", "yuv420p", "-movflags", "+faststart", path], stdin=subprocess.PIPE)


def smooth(a, k=0.06):
    """a gentle low-pass for camera targets, so the camera never jerks"""
    out = np.array(a, float)
    for i in range(1, len(out)):
        out[i] = out[i - 1] + (out[i] - out[i - 1]) * k
    return out


def add(mj, scn, kind, size, pos, mat, rgba, emission=0.4):
    if scn.ngeom >= scn.maxgeom:
        return None
    g = scn.geoms[scn.ngeom]
    mj.mjv_initGeom(g, kind, np.asarray(size, float), np.asarray(pos, float), np.asarray(mat, float).flatten(),
                    np.asarray(rgba, np.float32))
    g.emission = emission
    scn.ngeom += 1
    return g


# ---------------------------------------------------------------- the rover
def rover(st, summ, shot):
    import mujoco
    import scene
    model = mujoco.MjModel.from_xml_string(scene.build_mjcf())
    data = mujoco.MjData(model)
    field = scene.Field(model)
    seed = summ["seed"]
    wheel_q = [model.jnt_qposadr[mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, f"j{i}")] for i in range(4)]
    season = -1
    pos = st["mocap_pos"]
    look = smooth(pos, 0.05)
    yaw = np.array([2 * math.atan2(q[3], q[0]) for q in st["mocap_quat"]])
    yaw_s = smooth(np.unwrap(yaw), 0.03)
    opt = mujoco.MjvOption()
    opt.geomgroup[:5] = 1
    cam = mujoco.MjvCamera()
    eye = np.eye(3)

    def frame(i, r):
        nonlocal season
        if st["season"][i] != season:
            season = int(st["season"][i])
            field.new_season(model, seed + season)
        data.mocap_pos[0] = pos[i]
        data.mocap_quat[0] = st["mocap_quat"][i]
        for a in wheel_q:
            data.qpos[a] = st["s"][i] / 0.11
        mujoco.mj_forward(model, data)
        t = i / FPS
        cam.lookat[:] = [look[i][0], look[i][1], 0.18]
        if shot == "wide":
            cam.distance, cam.elevation = 9.0, -32
            cam.azimuth = math.degrees(yaw_s[i]) + 150 + 20 * math.sin(t / 9)
        else:
            cam.distance, cam.elevation = 2.9, -14 - 4 * math.sin(t / 7)
            cam.azimuth = math.degrees(yaw_s[i]) + 125 + 35 * math.sin(t / 11)
        r.update_scene(data, cam, scene_option=opt)
        scn = r.scene
        x, y = pos[i][0], pos[i][1]
        c, s = math.cos(yaw[i]), math.sin(yaw[i])
        R = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], float)
        if not st["halted"][i]:
            for k in (0, 1):
                lv, probe = int(st["levels"][i][k]), bool(st["probes"][i][k])
                side = 1 if k == 0 else -1
                a = 0.95 if probe else 0.12 + 0.6 * lv / 15
                import theme as T
                col = (*[v / 255 for v in T.level_color(lv)], min(0.75, a))
                add(mujoco, scn, mujoco.mjtGeom.mjGEOM_BOX, [0.5, 0.3, 0.003],
                    [x + side * 0.55 * -s, y + side * 0.55 * c, 0.032], R, col, 0.5)
        for p in np.nonzero(st["found"][i])[0]:
            px, py = field.pos[p]
            add(mujoco, scn, mujoco.mjtGeom.mjGEOM_SPHERE, [0.026, 0, 0], [px, py, 0.36], eye, (1, 0.34, 0, 1), 0.7)
        for p in np.nonzero(st["missed"][i])[0]:
            px, py = field.pos[p]
            add(mujoco, scn, mujoco.mjtGeom.mjGEOM_SPHERE, [0.02, 0, 0], [px, py, 0.36], eye, (0.95, 0.42, 0.36, 1))
        return r.render()
    return model, frame


# ---------------------------------------------------------------- the line
def line(st, summ, shot):
    import mujoco
    import line_scene as L
    model = L.build()
    data = mujoco.MjData(model)
    ln = L.Line(model, data, 0)
    opt = mujoco.MjvOption()
    cam = mujoco.MjvCamera()
    eye = np.eye(3)
    n = len(st["t"])

    def frame(i, r):
        data.qpos[:] = st["qpos"][i]
        ln.active[:] = st["active"][i]
        ln.rust[:] = st["rust"][i]
        ln.label[:] = st["label"][i]
        ln.marks[:] = st["marks"][i]
        ln.face[:] = st["face"][i]
        for k in range(2):
            for j in range(L.POOL):
                if ln.active[j]:
                    ln.apply_marks(k, j)
                else:
                    for g in (ln.part_g[k][j], ln.rust_g[k][j], ln.label_g[k][j]):
                        model.geom_rgba[g, 3] = 0.0
        mujoco.mj_forward(model, data)
        u = i / max(1, n - 1)
        if shot == "wide":
            cam.lookat[:] = [0.1 - 0.3 * u, 0.6, 0.5]
            cam.distance, cam.azimuth, cam.elevation = 4.2 - 0.4 * u, 72 + 16 * u, -36
        else:
            # from between the two lines, so the other line's arm is behind the camera
            cam.lookat[:] = [L.PUSH_X - 0.02, 0.06, L.BELT_Z - 0.02]
            cam.distance, cam.azimuth, cam.elevation = LINE_CLOSE[0], LINE_CLOSE[1] + 24 * u, LINE_CLOSE[2]
        r.update_scene(data, cam, scene_option=opt)
        scn = r.scene
        for k in range(2):
            pins = st["pins"][i][k]
            for j in np.nonzero(pins)[0]:
                a = ln.qadr[k][j]
                x, y, z = data.qpos[a:a + 3]
                if z < L.BELT_Z - 0.05:
                    continue
                col = (1.0, 0.34, 0.0, 1.0) if pins[j] == 1 else (0.95, 0.42, 0.36, 1.0)
                add(mujoco, scn, mujoco.mjtGeom.mjGEOM_SPHERE, [0.018, 0, 0], [x, y, z + 0.12], eye, col, 0.6)
        return r.render()
    return model, frame


# ---------------------------------------------------------------- the drone
def drone(st, summ, shot):
    import mujoco
    import drone_scene as D
    model, hot = D.build(summ["seed"])
    data = mujoco.MjData(model)
    fl = D.Flight(model, data)
    opt = mujoco.MjvOption()
    cam = mujoco.MjvCamera()
    eye = np.eye(3)
    qa = fl.qa
    pos = st["qpos"][:, qa:qa + 3]
    look = smooth(pos, 0.06)
    yaw_s = smooth(np.unwrap(st["yaw"]), 0.02)
    n = len(st["t"])

    def frame(i, r):
        data.qpos[:] = st["qpos"][i]
        data.mocap_pos[:] = st["mocap_pos"][i]
        data.mocap_quat[:] = st["mocap_quat"][i]
        mujoco.mj_forward(model, data)
        u = i / max(1, n - 1)
        if shot == "wide":
            cam.lookat[:] = [16, 14, 2]
            cam.distance, cam.elevation = 62, -38
            cam.azimuth = 200 + 50 * u
        else:
            cam.lookat[:] = [look[i][0], look[i][1], look[i][2] - DRONE_CLOSE[0]]
            cam.distance, cam.elevation = DRONE_CLOSE[1], DRONE_CLOSE[2]
            cam.azimuth = math.degrees(yaw_s[i]) + 205
        r.update_scene(data, cam, scene_option=opt)
        scn = r.scene
        link = bool(st["link"][i])
        sx, sy = D.STATION
        col = (1.0, 0.34, 0.0, 0.55) if link else (0.95, 0.42, 0.36, 0.8)
        for k in range(120):
            a0, a1 = 2 * math.pi * k / 120, 2 * math.pi * (k + 0.6) / 120
            g = add(mujoco, scn, mujoco.mjtGeom.mjGEOM_CAPSULE, [0.08, 0, 0], [0, 0, 0], eye, col, 0.3)
            if g is not None:
                mujoco.mjv_connector(g, mujoco.mjtGeom.mjGEOM_CAPSULE, 0.1 if shot == "wide" else 0.08,
                                     np.array([sx + D.RANGE * math.cos(a0), sy + D.RANGE * math.sin(a0), 0.05]),
                                     np.array([sx + D.RANGE * math.cos(a1), sy + D.RANGE * math.sin(a1), 0.05]))
        q = pos[i]
        yaw = float(st["yaw"][i])
        half_h = D.ALT * math.tan(math.radians(D.TH_FOVY) / 2)
        c, s = math.cos(yaw), math.sin(yaw)
        R = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], float)
        add(mujoco, scn, mujoco.mjtGeom.mjGEOM_BOX, [half_h, half_h * D.TH_W / D.TH_H, 0.01], [q[0], q[1], 0.06], R,
            (1.0, 0.48, 0.2, 0.16), 0.2)
        for h, (x, y, z, rr, kk) in enumerate(hot):
            p = int(st["pins"][i][h])
            if p not in (1, 2):
                continue
            rgba = (1.0, 0.34, 0.0, 1.0) if p == 1 else (0.95, 0.42, 0.36, 1.0)
            add(mujoco, scn, mujoco.mjtGeom.mjGEOM_SPHERE, [0.32, 0, 0], [x, y, z + 2.2], eye, rgba, 0.6)
            g = add(mujoco, scn, mujoco.mjtGeom.mjGEOM_CAPSULE, [0.05, 0, 0], [0, 0, 0], eye, rgba, 0.6)
            if g is not None:
                mujoco.mjv_connector(g, mujoco.mjtGeom.mjGEOM_CAPSULE, 0.05, np.array([x, y, z + 0.1]),
                                     np.array([x, y, z + 2.0]))
        return r.render()
    return model, frame


ACTS = {"rover": rover, "line": line, "drone": drone}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", help="a folder written by an act's --record")
    ap.add_argument("--shot", default="close", choices=["close", "wide"])
    ap.add_argument("--start", type=float, default=0.0, help="s into the run")
    ap.add_argument("--seconds", type=float, default=0.0, help="how much to film (0: to the end)")
    ap.add_argument("--still", help="render one frame (at --start) to this PNG instead")
    args = ap.parse_args()
    import mujoco
    summ = json.load(open(os.path.join(args.run, "summary.json")))
    z = np.load(os.path.join(args.run, "states.npz"))
    st = {k: z[k] for k in z.files}
    model, frame = ACTS[summ["act"]](st, summ, args.shot)
    r = mujoco.Renderer(model, H, W)
    n = len(st["t"])
    i0 = int(args.start * FPS)
    i1 = n if not args.seconds else min(n, i0 + int(args.seconds * FPS))
    if args.still:
        import pygame
        img = np.ascontiguousarray(frame(i0, r))
        pygame.image.save(pygame.image.frombuffer(img.tobytes(), (W, H), "RGB"), args.still)
        print("wrote", args.still)
        return
    out = os.path.join(args.run, f"film-{args.shot}.mp4")
    ff = encoder(out)
    for i in range(i0, i1):
        img = frame(i, r)
        ff.stdin.write(np.ascontiguousarray(img).tobytes())
        if (i - i0) % 300 == 0:
            print(f"{summ['act']} {args.shot}: frame {i - i0}/{i1 - i0}", flush=True)
    ff.stdin.close()
    ff.wait()
    print("wrote", out)


if __name__ == "__main__":
    main()
