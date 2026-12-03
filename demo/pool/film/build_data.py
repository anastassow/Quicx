"""assets/data.js: every number the film shows, from the recorded runs and the rack footage.

    python3 build_data.py        (from demo/pool/film; needs ../runs and ../footage)

window.QX.runs[test]     title, checks, seconds, the `quicx status` captures, how many stats samples the rack matched
window.QX.footage[name]  per 30 fps frame of the footage: counts and page states, and where the parts named on screen are
window.QX.terminal       the runner's own output, with the second each line appeared
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import pool_model  # noqa: E402

RUNS = os.path.join(HERE, "..", "runs")
FOOT = os.path.join(HERE, "..", "footage")

# the parts each footage names on screen
ANCHORS = {
    "capacity-hero": [],
    "capacity-explain": ["page0", "page9", "page20", "page27"],
    "capacity": ["page0", "page9", "page27"],
    "isolation_camera": ["evicted"],
    "isolation_commands": [],
    "size_classes": ["page0", "page3", "page5"],
    "value_eviction": ["page0", "page1", "evicted"],
    "never_up": ["refused"],
    "must_fit": ["refused"],
    "pages_move": [],
    "order": ["page0", "board"],
    "memory_back": ["page0", "page24", "page27"],
}

out = {"runs": {}, "footage": {}}
total_ok = total = 0
for name in ["size_classes", "capacity", "value_eviction", "never_up", "must_fit", "pages_move", "order", "memory_back"]:
    rec = json.load(open(os.path.join(RUNS, f"{name}.json")))
    agree, n, final_ok, _, m, _ = pool_model.check(rec)
    total_ok += agree
    total += n
    out["runs"][name] = dict(
        title=rec["title"], ok=rec["ok"], seconds=rec["seconds"], checks=[[c[0], c[2], c[3]] for c in rec["checks"]],
        statuses=[[s[0], s[1], s[2]] for s in rec["statuses"]], samples=[agree, n], final_same=final_ok,
        mem=[[round(s[0], 3), s[7]] for s in rec["timeline"]], memory=rec.get("memory"),
        reshapes=m.reshapes, purges=m.purges, warm=rec["warm"], task_pages=rec["task_pages"])
out["samples"] = [total_ok, total]

for name, keys in ANCHORS.items():
    f = json.load(open(os.path.join(FOOT, f"{name}.json")))
    fr = f["frames_data"]
    d = dict(fps=f["fps"], dataFps=f["data_fps"], lead=f["lead"], frames=f["frames"],
             duration=round(f["frames"] / f["fps"], 3), phases=f["phases"],
             acc=[x["client"]["accepted"] for x in fr], ref=[x["client"]["refused"] for x in fr],
             evi=[x["client"]["evicted"] for x in fr], done=[x["client"]["done"] for x in fr],
             owned=[x["pages"]["owned"] for x in fr], warm=[x["pages"]["warm"] for x in fr],
             cold=[x["pages"]["cold"] for x in fr],
             p112=[x["sizes"].get("112", 0) for x in fr], p976=[x["sizes"].get("976", 0) for x in fr],
             live=[sum(c[2] for c in x["stats"]["classes"]) if x["stats"] else 0 for x in fr],
             mem=[x["stats"]["mem_kb"] if x["stats"] else None for x in fr],
             anchors={k: f["anchors"][k] for k in keys})
    out["footage"][name] = d

out["terminal"] = json.load(open(os.path.join(RUNS, "terminal.json")))

# the two daemons of the isolation test, as measured
out["isolation"] = json.load(open(os.path.join(RUNS, "isolation.json")))

# the robots of the earlier MuJoCo films (demo/mujoco/runs, via demo/video's runs.json)
R = json.load(open(os.path.join(HERE, "..", "..", "video", "src", "data", "runs.json")))
out["field"] = dict(
    rabbit=R["rabbit_version"], machine=R["machine"], seconds=R["rover"]["seconds"],
    patches=R["rover"]["patches_seen"], finds_q=R["events"]["rover"]["quicx"], finds_r=R["events"]["rover"]["other"],
    median_q=round(R["rover"]["quicx"]["median_find"], 1), median_r=round(R["rover"]["other"]["median_find"], 1),
    rule_r=R["rover"]["other"]["rule"],
    line=dict(defective=R["line"]["defective"], shipped_q=R["line"]["quicx"]["shipped_bad"], shipped_r=R["line"]["other"]["shipped_bad"]),
    drone=dict(out_of_range=R["drone"]["seen_beyond_range"], found_q=R["drone"]["quicx"]["found_down"], found_r=R["drone"]["other"]["found_down"]))

# a core per daemon: the numbers as the README gives them
import re
readme = open(os.path.join(HERE, "..", "..", "..", "README.md")).read()
rows = re.findall(r"^\| (\d) \| ([\d,]+) tasks/s \| ([\d,]+) tasks/s \|", readme, re.M)
ratio = re.search(r"Two daemons do ([\d.]+) times the work of one", readme).group(1)
num = lambda x: int(x.replace(",", ""))  # noqa: E731
out["cores"] = dict(one=num(rows[0][2]), per_two=num(rows[1][1]), two=num(rows[1][2]), ratio=ratio,
                    where="Intel i3-2100 (2 cores, Linux), one daemon pinned per core, median of 3")

js = "window.QX = " + json.dumps(out, separators=(",", ":")) + ";\n"
with open(os.path.join(HERE, "assets", "data.js"), "w") as fh:
    fh.write(js)
print(f"assets/data.js {len(js) // 1024} KiB, samples {total_ok}/{total}")
