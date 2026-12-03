"""Run every act, one after another, and keep what each one showed.

    python3 run_all.py --quicx ./quicxd                  # watch: each act in its window
    python3 run_all.py --quicx ./quicxd --record runs     # record: dashboards, state logs, numbers, films
    python3 run_all.py --quicx ./quicxd --record runs --compare   # also the other overflow modes, numbers only

With --record, each act writes runs/<act>/: dashboard.mp4 (the window, in real
time), states.npz (the MuJoCo state, 30 times a second), summary.json (every
number on its screen), and film-*.mp4 (the same run replayed through cinematic
cameras by film.py). The video in ../../video reads these files.
"""
import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

ACTS = [
    # name, script, seconds, key presses, film shots
    ("rover", "run_demo.py", 120, "47:s,54:s", ["close", "wide"]),
    ("line", "line.py", 120, "", ["wide", "close"]),
    ("drone", "drone.py", 120, "", ["close", "wide"]),
    ("burst", "burst_demo.py", 110, "4:b", []),
]


def run(cmd):
    print("$", " ".join(cmd), flush=True)
    t = time.time()
    r = subprocess.run(cmd)
    print(f"  {time.time() - t:.0f} s, exit {r.returncode}", flush=True)
    return r.returncode


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quicx", required=True)
    ap.add_argument("--record", help="folder for the recordings")
    ap.add_argument("--compare", action="store_true", help="also run reject-publish and admission = refuse")
    ap.add_argument("--only", help="comma-separated acts to run")
    ap.add_argument("--seconds", type=float, help="override every act's length")
    args = ap.parse_args()
    py = sys.executable
    if sys.platform == "darwin":     # the runs are real time: keep the Mac awake until they are done
        subprocess.Popen(["caffeinate", "-dims", "-w", str(os.getpid())])
    only = set(args.only.split(",")) if args.only else None
    quicx = os.path.abspath(args.quicx)
    for name, script, secs, keys, shots in ACTS:
        if only and name not in only:
            continue
        secs = args.seconds or secs
        cmd = [py, os.path.join(HERE, script), "--quicx", quicx, "--seconds", str(secs)]
        if keys:
            cmd += ["--script", keys]
        if args.record:
            out = os.path.join(os.path.abspath(args.record), name)
            run(cmd + ["--headless", "--record", out, "--screenshot", os.path.join(out, "last.png")])
            for shot in shots:
                run([py, os.path.join(HERE, "film.py"), out, "--shot", shot])
            if args.compare and name != "burst":
                for extra, tag in ((["--overflow", "reject-publish"], "reject-publish"),
                                   (["--against", "refuse"], "refuse")):
                    o2 = os.path.join(os.path.abspath(args.record), f"{name}-{tag}")
                    os.makedirs(o2, exist_ok=True)
                    with open(os.path.join(o2, "summary.json"), "w") as f:
                        print("$", " ".join(cmd + extra), flush=True)
                        r = subprocess.run(cmd + extra + ["--headless"], stdout=subprocess.PIPE, text=True)
                        f.write(r.stdout)
        else:
            run(cmd)


if __name__ == "__main__":
    main()
