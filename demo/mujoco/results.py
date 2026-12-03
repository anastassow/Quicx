"""Print the README's results tables from the recorded runs.

    python3 results.py runs              # print them
    python3 results.py runs --readme     # write them into README.md

Reads runs/<act>/summary.json and runs/<act>-reject-publish, runs/<act>-refuse
(written by run_all.py --record runs --compare) and prints one Markdown table
per act, so the README's numbers come straight from the runs.
"""
import json
import os
import sys


def load(folder, name):
    path = os.path.join(folder, name, "summary.json")
    if not os.path.exists(path):
        return None
    t = open(path).read()
    return json.loads(t[t.index("{"):])


def pct(v):
    return f"{v:.1f}%"


def secs(v):
    return "–" if v is None else f"{v:.2f} s"


def mb(v):
    return f"{v:.1f} MB" if v < 100 else f"{v:.0f} MB"


def label(s, d):
    if s["title"] == "Quicx":
        return "Quicx, `admission = value`"
    if s["title"].startswith("RabbitMQ"):
        return f"RabbitMQ, {d['overflow']}"
    return "Quicx, `admission = refuse`"


def runs(folder, act):
    out = []
    for suffix in ("", "-reject-publish", "-refuse"):
        d = load(folder, act + suffix)
        if d:
            out.append(d)
    return out


def rover(folder):
    print("| | sick frames analysed | sick, within 1 s | patches found | median time to find | memory |")
    print("|---|---|---|---|---|---|")
    for d in runs(folder, "rover"):
        for s in d["sides"]:
            print(f"| {label(s, d)} | {pct(s['sick_pct'])} | {pct(s['sick_fast_pct'])} | "
                  f"{s['patches_found']}/{d['patches_seen']} | {secs(s['median_find'])} | {mb(s['mem_mb'])} |")
    d = load(folder, "rover")
    if d and "events" in d:
        print("\nSTOP and GO in the recorded run:", "; ".join(e[1] for e in d["events"]))


def line(folder):
    print("| | corroded parts shipped | rejected | frames showing corrosion analysed | camera to verdict, median | memory |")
    print("|---|---|---|---|---|---|")
    for d in runs(folder, "line"):
        n = d["defective_at_arm"]
        for s in d["sides"]:
            print(f"| {label(s, d)} | {s['shipped_bad']} of {n} | {s['binned_bad']} | {pct(s['flag_pct'])} | "
                  f"{secs(s['median'])} | {mb(s['mem_mb'])} |")


def drone(folder):
    print("| | hotspots found | seen beyond radio range, found | frames with a hotspot analysed | median time to find | memory |")
    print("|---|---|---|---|---|---|")
    for d in runs(folder, "drone"):
        for s in d["sides"]:
            print(f"| {label(s, d)} | {s['found']}/{d['seen']} | {s['found_down']}/{d['seen_beyond_range']} | "
                  f"{pct(s['flag_pct'])} | {secs(s['median'])} | {mb(s['mem_mb'])} |")


def burst(folder):
    d = load(folder, "burst")
    if not d:
        return
    print(f"{d['burst']:,} tasks, {d['workers']} workers each, {d['memory']}:\n")
    print("| | idle | peak | 5 s after the queue is empty |")
    print("|---|---|---|---|")
    for s in d["sides"]:
        print(f"| {s['name']} | {mb(s['idle'])} | {mb(s['peak'])} | {mb(s['after'])} |")


def table(fn, folder):
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(folder)
    return buf.getvalue().strip()


def readme(path, folder):
    """replace each block between <!-- results:NAME --> and <!-- /results --> with its table"""
    import re
    text = open(path).read()
    for name, fn in (("rover", rover), ("line", line), ("drone", drone), ("burst", burst)):
        text = re.sub(rf"(<!-- results:{name} -->\n).*?(<!-- /results -->)",
                      lambda m: m.group(1) + table(fn, folder) + "\n" + m.group(2), text, flags=re.S)
    open(path, "w").write(text)
    print("updated", path)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    folder = args[0] if args else os.path.join(os.path.dirname(os.path.abspath(__file__)), "runs")
    if "--readme" in sys.argv:
        readme(os.path.join(os.path.dirname(os.path.abspath(__file__)), "README.md"), folder)
        return
    for name, fn in (("rover", rover), ("line", line), ("drone", drone), ("burst", burst)):
        print(f"\n### {name}\n")
        fn(folder)
    for act in ("rover", "line", "drone"):
        for d in runs(folder, act):
            print(f"\n{act} {d.get('overflow')}/{d.get('against')}: {d['frames']} frames, fps {d.get('fps')}, "
                  f"frames caught up {d.get('frames_late')}, {d.get('seconds')} s")


if __name__ == "__main__":
    main()
