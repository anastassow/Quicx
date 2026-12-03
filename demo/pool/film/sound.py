"""The film's sound: a quiet bed and a few effects, each on something visible.

    python3 sound.py        (from demo/pool/film)

Bed: the 120 BPM A-minor bed of the Quicx films (demo/video/music.py), numpy,
no samples. Every scene lasts a whole number of beats, so cuts land on beats.
Effects: the HyperFrames bundled set (Pixabay licence), peaks brought to -3 dBFS;
each is placed so its peak lands one frame after the picture it belongs to.
Writes assets/audio/*.wav and the <audio> tags between the sound markers in index.html.
"""
import os
import re
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "video"))
import music  # noqa: E402

A = os.path.join(HERE, "assets", "audio")
SFX = os.path.expanduser("~/.claude/skills/media-use/audio/assets/sfx")     # the HyperFrames bundled effects
SR = 48000
TOTAL = 167.0
FRAME = 1 / 30

CUTS_X = [20, 36, 44, 53.5, 66.5, 76, 90, 98.5, 105.5, 121, 130, 143, 151.5]   # cut-the-curve seams (LEFT; UP into the result)
CUTS_Z = [7.0, 27.5]                                        # pushes into the rack
CUT_END = 161.5                                             # pull back to the mark
TYPING = 20.6                                               # run: the command is typed from 0.6 s
ENTER = 22.25
POPS = [36 + (5.18 + 0.6 - 5.0) / 0.5, 90 + 2.4,            # 4,088 turns orange; 912 / 912 lands
        105.5 + 2 + 111.38 / 10, 143 + 4.2]                  # the rover's 13th patch; 1.92x lands
import json as _json
N_TERM = len(_json.load(open(os.path.join(HERE, "..", "runs", "terminal.json"))))
PAYOFF = 98.5 + 0.0 + (N_TERM - 1 - 6) * 0.05 + 0.5        # "8 of 8 passed" (result.html: 6 lines shown at the cut)


def decode(name):
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", os.path.join(SFX, name), "-f", "f32le", "-ac", "2", "-ar",
                          str(SR), "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2).copy()


def write(name, x):
    x = np.clip(x, -1, 1)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "f32le", "-ac", "2", "-ar", str(SR), "-i", "-",
                    "-c:a", "pcm_s16le", os.path.join(A, name)], input=x.astype(np.float32).tobytes(), check=True)


def peak_at(x):
    env = np.convolve(np.abs(x).max(1), np.ones(480) / 480, "same")
    return env.argmax() / SR


def norm(x, db=-3.0):
    return x * (10 ** (db / 20) / max(1e-9, np.abs(x).max()))


# ---- the effects, normalised; a second whoosh take a little lower and slower
fx = {}
fx["whoosh-a"] = norm(decode("whoosh.mp3"))
w = decode("whoosh.mp3")
idx = np.arange(0, len(w) - 1, 0.88)
fx["whoosh-b"] = norm(np.stack([np.interp(idx, np.arange(len(w)), w[:, c]) for c in range(2)], 1), -4.0)
fx["swell"] = norm(decode("whoosh-cinematic.mp3")[int(1.5 * SR):])
fx["typing"] = norm(decode("typing.mp3"), -6.0)
fx["key"] = norm(decode("key-press.mp3"), -6.0)
fx["pop"] = norm(decode("pop.mp3"), -5.0)
fx["riser"] = norm(decode("riser.mp3"), -4.0)
fx["impact"] = norm(decode("impact-bass-1.mp3"), -2.0)
for k, x in fx.items():
    write(f"{k}.wav", x)

peaks = {k: peak_at(x) for k, x in fx.items()}
peaks["impact"] = 0.0          # the hit is at its onset; its loudest sample is a late click


def place(kind, at, volume, duration=None, media_start=0.0):
    """the clip starts so that its peak lands one frame after `at`"""
    start = round(at + FRAME - (peaks[kind] - media_start), 3)
    return dict(kind=kind, start=start, volume=volume, duration=duration, media_start=media_start)


clips = []
for i, c in enumerate(CUTS_X):
    clips.append(place("whoosh-a" if i % 2 == 0 else "whoosh-b", c, 0.75))
for c in CUTS_Z:
    clips.append(place("swell", c, 0.7, duration=1.6))
clips.append(place("whoosh-b", CUT_END, 0.65))
clips.append(dict(kind="typing", start=TYPING, volume=0.65, duration=1.45, media_start=0.0))
clips.append(place("key", ENTER, 0.7))
for p in POPS:
    clips.append(place("pop", p, 0.7))
riser_start = round(PAYOFF + FRAME - peaks["riser"], 3)
clips.append(dict(kind="riser", start=riser_start, volume=0.6, duration=round(peaks["riser"] + 0.25, 3), media_start=0.0))
clips.append(dict(kind="impact", start=round(PAYOFF + FRAME, 3), volume=0.85, duration=None, media_start=0.0))
clips.sort(key=lambda c: c["start"])

# ---- the bed
B = 0.5
sections = [(0, 7, {"pad"}), (7, 20, {"pad", "bass"}), (20, 27.5, {"pad", "hats"}),
            (27.5, 90, {"pad", "hats", "bass", "arp"}), (90, 98.5, {"pad", "bass"}),
            (98.5, 105.5, {"pad", "hats", "bass", "kick"}), (105.5, 161.5, {"pad", "hats", "bass", "arp"}),
            (161.5, TOTAL + 1, {"pad"})]
bed = music.arrange(TOTAL + 1, sections)[: int(TOTAL * SR)]
# duck the bed under every effect, as a mixer's sidechain would
key = np.zeros(len(bed))
for c in clips:
    x = fx[c["kind"]]
    i0 = int(c["start"] * SR)
    seg = np.abs(x[int(c["media_start"] * SR):]).max(1) * c["volume"]
    if c["duration"]:
        seg = seg[: int(c["duration"] * SR)]
    seg = seg[: max(0, len(key) - i0)]
    key[i0:i0 + len(seg)] = np.maximum(key[i0:i0 + len(seg)], seg)
env = music.envelope(key, attack=0.004, release=0.25)
duck = 1 - 0.45 * np.clip(env / 0.5, 0, 1)
bed = bed * duck[:, None]
fade = np.ones(len(bed))
n = int(2.5 * SR)
fade[-n:] = np.linspace(1, 0, n) ** 2
fade[: int(0.3 * SR)] = np.linspace(0, 1, int(0.3 * SR))
bed = norm(bed * fade[:, None], -4.0)
write("bed.wav", bed)

# ---- the tags (one lane for the bed, one for effects, a second where two overlap)
lanes = []
tags = [f'      <audio id="bed" class="clip" data-start="0" data-duration="{TOTAL:g}" data-track-index="10" data-volume="0.8" src="assets/audio/bed.wav"></audio>']
for n, c in enumerate(clips):
    length = c["duration"] or (len(fx[c["kind"]]) / SR - c["media_start"])
    lane = next((i for i, end in enumerate(lanes) if end <= c["start"]), len(lanes))
    if lane == len(lanes):
        lanes.append(0)
    lanes[lane] = c["start"] + length
    extra = f' data-duration="{round(length, 3)}"'
    extra += f' data-media-start="{c["media_start"]}"' if c["media_start"] else ""
    tags.append(f'      <audio id="sfx-{n:02d}-{c["kind"]}" class="clip" data-start="{c["start"]}"{extra} '
                f'data-track-index="{11 + lane}" data-volume="{c["volume"]}" src="assets/audio/{c["kind"]}.wav"></audio>')
block = "      <!-- <sound:auto> generated by sound.py -->\n" + "\n".join(tags) + "\n      <!-- </sound:auto> -->"
p = os.path.join(HERE, "index.html")
s = open(p).read()
if "<sound:auto>" in s:
    s = re.sub(r"      <!-- <sound:auto>.*?<!-- </sound:auto> -->", lambda _: block, s, flags=re.S)
else:
    s = s.replace("      <!-- sound: placed by sound.py -->", block)
open(p, "w").write(s)
print(f"{len(clips)} effects on {len(lanes)} lanes; payoff at {PAYOFF:.2f} s")
