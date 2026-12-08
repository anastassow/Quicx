"""render.py: film a run of the board demo.

    ../../.venv/bin/python render.py runs/value            -> runs/value/rover.mp4

It replays the rover's recorded path in the run's own scene, follows it with
a camera, draws where its two cameras look, and turns a sick plant red once
a detector has found it. The panel beside it shows the two Quicx daemons
from the run's stats.csv. Nothing is simulated again: every number on
screen comes from the run's files.
"""
import argparse
import csv
import json
import math
import os
import subprocess
import sys

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import mujoco          # noqa: E402
import numpy as np     # noqa: E402
import pygame          # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mujoco"))
import theme as T      # noqa: E402

W, H = 1920, 1080
VIEW_W = 1280          # the 3D view; the panel takes the rest
FPS = 30

CAM_W, CAM_H, HFOV, VFOV, PITCH = 32, 12, 64.0, 28.0, 38.0   # as in rover.c


def font(name, size):
    return pygame.font.Font(os.path.join(T.FONTS, name), size)


def read_csv(path):
    with open(path) as f:
        rows = list(csv.DictReader(f))
    return {k: np.array([float(r[k]) for r in rows]) for k in rows[0]}


def at(series, t, key):
    """the last value of series[key] recorded at or before t"""
    i = int(np.searchsorted(series["t"], t, side="right")) - 1
    return series[key][max(i, 0)]


def pixel_dir(side, i, j, R):
    az = math.radians((90.0 if side else -90.0) + (i / (CAM_W - 1) - 0.5) * HFOV)
    el = math.radians(-PITCH + (0.5 - j / (CAM_H - 1)) * VFOV)
    return R @ np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])


def add_line(scn, a, b, rgba, width=2.0):
    """a GL line (width in pixels): it casts no shadow on the field"""
    if scn.ngeom >= scn.maxgeom:
        return
    g = scn.geoms[scn.ngeom]
    mujoco.mjv_initGeom(g, mujoco.mjtGeom.mjGEOM_LINE, np.zeros(3), np.zeros(3), np.zeros(9),
                        np.array(rgba, dtype=np.float32))
    mujoco.mjv_connector(g, mujoco.mjtGeom.mjGEOM_LINE, width, np.array(a, float), np.array(b, float))
    scn.ngeom += 1


def bar(surf, x, y, w, h, frac, colour):
    pygame.draw.rect(surf, T.WELL, (x, y, w, h), border_radius=4)
    fw = int(w * max(0.0, min(1.0, frac)))
    if fw > 0:
        pygame.draw.rect(surf, colour, (x, y, fw, h), border_radius=4)
    pygame.draw.rect(surf, T.LINE_STRONG, (x, y, w, h), width=1, border_radius=4)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run", help="a run directory written by ./rover")
    ap.add_argument("--out", help="the video file (default RUN/rover.mp4)")
    ap.add_argument("--speed", type=float, default=1.0, help="replay speed")
    ap.add_argument("--still", type=float, help="write one PNG at this time instead of a video")
    a = ap.parse_args()

    run = a.run
    summary = json.load(open(os.path.join(run, "summary.json")))
    traj = read_csv(os.path.join(run, "trajectory.csv"))
    stats = read_csv(os.path.join(run, "stats.csv"))
    found_at = {int(k): v for k, v in summary["found_at"].items()}
    sick = summary["sick"]

    m = mujoco.MjModel.from_xml_path(os.path.join(run, "scene.xml"))
    d = mujoco.MjData(m)
    renderer = mujoco.Renderer(m, height=H, width=VIEW_W)
    rover = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "rover")
    ql = m.jnt_qposadr[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, "wheel_l")]
    qr = m.jnt_qposadr[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, "wheel_r")]

    leaf_of = {i: mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, f"leaf{i}") for i in sick}
    spots_of = {i: [g for g in range(m.ngeom) if (mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_GEOM, g) or "").startswith(f"spot{i}_")]
                for i in sick}
    groups = np.array([1, 1, 0, 0, 0, 0], dtype=np.uint8)

    cam = mujoco.MjvCamera()
    cam.type = mujoco.mjtCamera.mjCAMERA_FREE
    cam.distance = 4.6
    cam.elevation = -34

    pygame.init()
    surf = pygame.Surface((W, H))
    f_title = font("Archivo-Display.ttf", 46)
    f_label = font("Archivo-Label.ttf", 20)
    f_text = font("Archivo-Regular.ttf", 24)
    f_num = font("JetBrainsMono-Medium.ttf", 30)
    f_big = font("Archivo-Display.ttf", 96)
    f_small = font("Archivo-Regular.ttf", 20)

    t_end = traj["t"][-1]
    cam_budget = summary["memory"]["camera_budget"]
    ctl_budget = summary["memory"]["control_budget"]
    lat = summary["commands"]["latency_ms"]
    crash_at = summary["detector_crash"]["at"]
    crash_ok = summary["detector_crash"]["given_again"]
    n_sick = summary["sick_plants"]

    out = a.out or os.path.join(run, "rover.mp4")
    enc = None
    if a.still is None:
        enc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                                "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium",
                                "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out],
                               stdin=subprocess.PIPE)

    times = [a.still] if a.still is not None else np.arange(0, t_end, a.speed / FPS)
    smooth_yaw = None
    for t in times:
        k = int(np.searchsorted(traj["t"], t))
        k = min(max(k, 0), len(traj["t"]) - 1)
        d.qpos[0:7] = [traj[c][k] for c in ("x", "y", "z", "qw", "qx", "qy", "qz")]
        d.qpos[ql] = traj["wheel_l"][k]
        d.qpos[qr] = traj["wheel_r"][k]
        mujoco.mj_forward(m, d)

        # found sick plants turn red
        for i in sick:
            hit = i in found_at and found_at[i] <= t
            for g in spots_of[i]:
                m.geom_rgba[g] = (1.0, 0.12, 0.08, 1) if hit else (0.78, 0.52, 0.12, 1)
            m.geom_rgba[leaf_of[i]] = (0.62, 0.55, 0.22, 1) if hit else (0.22, 0.56, 0.23, 1)

        # a chase camera behind and to the left, turning with the rover
        q = d.qpos[3:7]
        yaw = math.degrees(math.atan2(2 * (q[0] * q[3] + q[1] * q[2]), 1 - 2 * (q[2] ** 2 + q[3] ** 2)))
        if smooth_yaw is None:
            smooth_yaw = yaw
        dy = (yaw - smooth_yaw + 180) % 360 - 180
        smooth_yaw += dy * 0.06
        cam.lookat[:] = d.xpos[rover] + np.array([0, 0, 0.25])
        cam.azimuth = smooth_yaw + 180 - 40

        renderer.update_scene(d, cam)
        scn = renderer.scene
        R = d.xmat[rover].reshape(3, 3)
        for side in (1, 0):
            origin = d.xpos[rover] + R @ np.array([0, 0.15 if side else -0.15, 0.62])
            for (i, j) in ((0, 0), (CAM_W - 1, 0), (0, CAM_H - 1), (CAM_W - 1, CAM_H - 1)):
                v = pixel_dir(side, i, j, R)
                gid = np.array([-1], dtype=np.int32)
                dist = mujoco.mj_ray(m, d, origin, v, groups, 1, -1, gid, None)
                if dist < 0 or dist > 5:
                    dist = 2.0
                add_line(scn, origin, origin + v * dist, (1.0, 0.34, 0.0, 0.8))
        img = renderer.render()

        surf.fill(T.BG)
        surf.blit(pygame.surfarray.make_surface(img.swapaxes(0, 1)), (0, 0))

        # the panel
        x0, y = VIEW_W + 48, 56
        surf.blit(f_title.render("Quicx on a board", True, T.TEXT), (x0, y))
        y += 62
        surf.blit(f_small.render("the rover's software in C on libquicx; MuJoCo is its hardware", True, T.MUTED), (x0, y))
        y += 56

        def section(title):
            nonlocal y
            surf.blit(f_label.render(title.upper(), True, T.MUTED), (x0, y))
            y += 34

        def row(label, value, colour=T.TEXT):
            nonlocal y
            surf.blit(f_text.render(label, True, T.BODY), (x0, y))
            v = f_num.render(value, True, colour)
            surf.blit(v, (W - 48 - v.get_width(), y - 4))
            y += 40

        orange = (255, 87, 0)
        section("Camera Quicx, 2 cameras to 2 detectors")
        used = at(stats, t, "cam_used")
        bar(surf, x0, y, W - 96 - VIEW_W, 18, used / cam_budget, orange)
        y += 30
        row("memory", f"{used / 1024:.0f} / {cam_budget / 1024:.0f} KiB")
        row("frames waiting", f"{at(stats, t, 'cam_waiting'):.0f}")
        row("frames analysed", f"{at(stats, t, 'cam_done'):.0f}")
        row("evicted, least valuable", f"{at(stats, t, 'cam_evicted'):.0f}")
        y += 18

        section("Control Quicx, planner to motors")
        cu = at(stats, t, "ctl_used")
        bar(surf, x0, y, W - 96 - VIEW_W, 18, cu / ctl_budget, T.MUTED)
        y += 30
        row("memory", f"{cu / 1024:.0f} / {ctl_budget / 1024:.0f} KiB")
        row("drive command delay", f"{lat['p50']:.2f} ms")
        row("slowest of the run", f"{lat['max']:.2f} ms")
        y += 18

        section("Sick plants found")
        found = sum(1 for v in found_at.values() if v <= t)
        big = f_big.render(f"{found}", True, orange if found else T.TEXT)
        surf.blit(big, (x0, y - 8))
        surf.blit(f_num.render(f"of {n_sick}", True, T.MUTED), (x0 + big.get_width() + 16, y + 50))
        y += 120

        # events
        notes = []
        if crash_at and crash_at <= t < crash_at + 7:
            notes.append("Detector 1 crashed holding a frame.")
            if crash_ok:
                notes.append("Quicx gave that frame to detector 0.")
        notes.append("A weak radio sends telemetry a byte")
        notes.append("every 40 ms; the motors' commands")
        notes.append("do not wait for it.")
        yy = H - 56 - 32 * len(notes)
        for n in notes:
            colour = orange if n.startswith(("Detector", "Quicx gave")) else T.MUTED
            surf.blit(f_text.render(n, True, colour), (x0, yy))
            yy += 32

        tl = f_small.render(f"{t:5.1f} s", True, T.MUTED)
        surf.blit(tl, (24, H - 40))

        if a.still is not None:
            png = a.out or os.path.join(run, f"still-{a.still:.0f}.png")
            pygame.image.save(surf, png)
            print(png)
            return
        enc.stdin.write(pygame.image.tobytes(surf, "RGB"))

    enc.stdin.close()
    enc.wait()
    print(out)


if __name__ == "__main__":
    main()
