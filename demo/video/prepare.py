"""Read the recorded runs and give the video what it shows.

    ../../.venv/bin/python prepare.py            # from demo/video, after run_all.py --record

Writes src/data/runs.json (every number the video shows, from the runs'
summary.json files) and cuts public/clips/*.mp4 from the runs' films and
dashboard recordings. The windows are picked from the runs themselves: the
moments a Panda pushes a corroded part, the radio link going down, and so on.
"""
import json
import os
import platform
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(HERE, "..", "mujoco", "runs")
CLIPS = os.path.join(HERE, "public", "clips")
sys.path.insert(0, os.path.join(HERE, "..", "mujoco"))


def load(name):
    with open(os.path.join(RUNS, name, "summary.json")) as f:
        t = f.read()
    return json.loads(t[t.index("{"):])


CLIP_WINDOWS = {}


def cut(src, start, seconds, out):
    CLIP_WINDOWS[out.replace(".mp4", "")] = dict(start=round(max(0.0, start), 3), seconds=seconds)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{max(0.0, start):.2f}", "-i", src,
                    "-t", f"{seconds:.2f}", "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "19",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", os.path.join(CLIPS, out)], check=True)
    print(f"  {out}: {os.path.basename(os.path.dirname(src))}/{os.path.basename(src)} from {start:.1f} s, {seconds} s")


def pushes(run, k=0):
    """times (s) when line k's Panda pushed a part off the belt, from the state log"""
    import line_scene as L
    z = np.load(os.path.join(RUNS, run, "states.npz"))
    import mujoco
    m = L.build()
    jid = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, f"pj{k}_{i}") for i in range(L.POOL)]
    adr = [m.jnt_qposadr[j] for j in jid]
    q, t = z["qpos"], z["t"]
    out = []
    for a in adr:
        y = q[:, a + 1] - L.LINES_Y[k]
        zz = q[:, a + 2]
        off = (y > L.BELT_HW + 0.03) & (zz > L.BELT_Z - 0.2)
        idx = np.nonzero(off[1:] & ~off[:-1])[0]
        out += [float(t[i]) for i in idx]
    return sorted(out)


def main():
    os.makedirs(CLIPS, exist_ok=True)
    os.makedirs(os.path.join(HERE, "src", "data"), exist_ok=True)
    rover, line, drone, burst = load("rover"), load("line"), load("drone"), load("burst")
    cpu = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
    data = dict(
        machine=f"an {cpu}, macOS {platform.mac_ver()[0]}" if cpu else platform.platform(),
        rabbit_version=rover["sides"][1]["title"].split()[-1],
        rover=dict(seconds=rover["seconds"], frames=rover["frames"], cam_hz=rover["cam_hz"], model_ms=rover["model_ms"],
                   capacity=rover["capacity"], patches_seen=rover["patches_seen"],
                   quicx=rover["sides"][0], other=rover["sides"][1]),
        line=dict(seconds=line["seconds"], frames=line["frames"], parts=line["parts"],
                  defective=max(sd["shipped_bad"] + sd["binned_bad"] for sd in line["sides"]),
                  quicx=line["sides"][0], other=line["sides"][1]),
        drone=dict(seconds=drone["seconds"], frames=drone["frames"], seen=drone["seen"],
                   seen_beyond_range=drone["seen_beyond_range"], outages=drone["outages"],
                   quicx=drone["sides"][0], other=drone["sides"][1]),
        burst=dict(tasks=burst["burst"], workers=burst["workers"],
                   quicx=dict(idle=burst["sides"][0]["idle"], peak=burst["sides"][0]["peak"],
                              after=burst["sides"][0]["after"], drained_at=burst["sides"][0]["drained_at"],
                              samples=[[s[0], s[1]] for s in burst["sides"][0]["samples"]]),
                   other=dict(idle=burst["sides"][1]["idle"], peak=burst["sides"][1]["peak"],
                              after=burst["sides"][1]["after"], drained_at=burst["sides"][1]["drained_at"],
                              samples=[[s[0], s[1]] for s in burst["sides"][1]["samples"]])),
    )
    # the STOP: delivered to each queue's worker, or never
    ev = [e[1] for e in rover["events"]]
    def stop_ms(who):
        for e in ev:
            if e.startswith(f"{who} STOP delivered"):
                return int(e.split()[-2])
        return None
    data["rover"]["stop"] = dict(quicx_ms=stop_ms("Quicx"), other_ms=stop_ms(rover["sides"][1]["title"].split()[0]))
    import copy
    data = copy.deepcopy(data)          # trim a copy: the clip windows below read the runs' own lists
    for k in ("rover", "line", "drone"):
        for s in ("quicx", "other"):
            for heavy in ("finds", "latency", "series", "why_shipped", "stats"):
                data[k][s].pop(heavy, None)
    # ---------------------------------------------------------------- what happened, when (run time, s)
    def hist(run):
        # 2 samples a second: (t, [MB per side], [flagged % per side], [queued per side])
        return [h for k, h in enumerate(run["hist"]) if k % 2 == 0]
    ev = {}
    ev["rover"] = dict(quicx=[a for a, _ in rover["sides"][0]["finds"]], other=[a for a, _ in rover["sides"][1]["finds"]],
                       commands=rover["events"], hist=hist(rover))
    ev["line"] = dict(quicx=pushes("line", 0), other=pushes("line", 1),
                      shipped_quicx=[a for a, _ in line["sides"][0]["series"]],
                      shipped_other=[a for a, _ in line["sides"][1]["series"]], hist=hist(line))
    ev["drone"] = dict(quicx=[[a, dn] for a, _, dn in drone["sides"][0]["finds"]],
                       other=[[a, dn] for a, _, dn in drone["sides"][1]["finds"]],
                       outages=drone["outages"], held=drone["held"][::2], hist=hist(drone))
    data["events"] = ev
    data["clips"] = {}
    th = os.path.join(RUNS, "mujoco", "thermal-pipeline.json")
    if os.path.exists(th):
        data["thermal"] = json.load(open(th))

    def save():
        with open(os.path.join(HERE, "src", "data", "runs.json"), "w") as f:
            json.dump(data, f, indent=1)
    save()
    print("wrote src/data/runs.json")

    # ---------------------------------------------------------------- clips
    R = lambda *p: os.path.join(RUNS, *p)   # noqa: E731
    p = [t for t in pushes("line") if 8 < t < line["seconds"] - 8]
    print("line 0 pushes at", [round(t, 1) for t in p])
    cut(R("line", "film-close.mp4"), p[len(p) // 2] - 2.6, 5, "open.mp4")
    cut(R("line", "film-close.mp4"), p[-2 if len(p) > 1 else 0] - 2.4, 5, "line-close.mp4")
    cut(R("line", "film-wide.mp4"), 62, 5, "line-wide.mp4")
    cut(R("line", "dashboard.mp4"), line["seconds"] - 10, 7, "line-dash.mp4")
    cut(R("rover", "film-close.mp4"), 30, 6, "rover-film.mp4")
    cut(R("rover", "dashboard.mp4"), rover["seconds"] - 11, 8, "rover-dash.mp4")
    outs = [a for a, e in drone["outages"] if a > 20]
    w0 = outs[0] - 1.5 if outs else 40
    cut(R("drone", "film-wide.mp4"), w0, 5, "drone-wide.mp4")
    finds = [a for a, _, _ in drone["sides"][0]["finds"]]
    c0 = finds[len(finds) // 2] - 1.0 if finds else 60
    cut(R("drone", "film-close.mp4"), c0, 5, "drone-close.mp4")
    cut(R("drone", "dashboard.mp4"), drone["seconds"] - 10, 7, "drone-dash.mp4")
    cut(R("burst", "dashboard.mp4"), 3.0, 9, "pages.mp4")            # the budget filling and emptying
    cut(R("line", "film-wide.mp4"), 40, 9, "replay-film.mp4")       # the same seconds, twice
    cut(R("line", "dashboard.mp4"), 40, 9, "replay-dash.mp4")
    data["clips"] = CLIP_WINDOWS
    save()

    # ---------------------------------------------------------------- MuJoCo's own views, and the full runs
    mj = os.path.join(HERE, "public", "mujoco")
    os.makedirs(mj, exist_ok=True)
    for f in os.listdir(os.path.join(RUNS, "mujoco")):
        if f.endswith(".mp4"):
            link(os.path.join(RUNS, "mujoco", f), os.path.join(mj, f))
    # the full runs render with their own public folder (--public-dir), so a
    # render bundles only that run's files; hard links take no space
    for act in ("rover", "line", "drone", "burst"):
        pub = os.path.join(HERE, "public-full", act)
        os.makedirs(os.path.join(pub, "fonts"), exist_ok=True)
        for f in os.listdir(os.path.join(HERE, "public", "fonts")):
            link(os.path.join(HERE, "public", "fonts", f), os.path.join(pub, "fonts", f))
        link(os.path.join(HERE, "public", "quicx-logo.svg"), os.path.join(pub, "quicx-logo.svg"))
        for f in ("film-close.mp4", "film-wide.mp4", "dashboard.mp4"):
            if os.path.exists(R(act, f)):
                link(R(act, f), os.path.join(pub, f))
    print("linked public/mujoco and public-full/*")


def link(src, dst):
    if os.path.exists(dst):
        os.remove(dst)
    os.link(src, dst)


if __name__ == "__main__":
    main()
