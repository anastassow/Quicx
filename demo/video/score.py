"""The video's sound, made from the runs: every sound sits on an event.

    ../../.venv/bin/python score.py

Writes public/audio/main.wav, public/audio/mujoco.wav and
public-full/<act>/score.wav. Nothing is sampled or licensed: each sound is
synthesised here, and each is placed at the frame its event happens:

  a soft tick     a frame arrives, or a queue throws one away (Quicx left, RabbitMQ right)
  a chime         Quicx's model finds a patch or a hotspot, its arm rejects a part
  a low thud      RabbitMQ's line ships a corroded part
  a slow swell    the drone's radio link goes down (and a rise when it is back)
  a sweep         a scene change
  a bed           a quiet chord under everything, so silence never cuts in
"""
import json
import os
import wave

import numpy as np

import music

HERE = os.path.dirname(os.path.abspath(__file__))
SR = 48000
rng = np.random.default_rng(7)


# ---------------------------------------------------------------- sounds
def _t(sec):
    return np.arange(int(sec * SR)) / SR


def tick(level=0.10, tone=2600.0):
    t = _t(0.05)
    noise = rng.standard_normal(len(t)) * np.exp(-t / 0.004)
    s = 0.6 * noise + np.sin(2 * np.pi * tone * t) * np.exp(-t / 0.012)
    return level * s


def chime(f=880.0, level=0.16, decay=0.9):
    t = _t(decay * 2.5)
    a = np.minimum(1.0, t / 0.004)
    s = (np.sin(2 * np.pi * f * t) + 0.35 * np.sin(2 * np.pi * 2.01 * f * t) * np.exp(-t / (decay * 0.5))
         + 0.12 * np.sin(2 * np.pi * 3.02 * f * t) * np.exp(-t / (decay * 0.3)))
    return level * a * s * np.exp(-t / decay)


def thud(level=0.24):
    t = _t(0.6)
    f = 70 + 60 * np.exp(-t / 0.05)
    ph = 2 * np.pi * np.cumsum(f) / SR
    s = np.sin(ph) * np.exp(-t / 0.22) + 0.15 * rng.standard_normal(len(t)) * np.exp(-t / 0.03)
    return level * s


def _lowpass(x, cutoff):
    """low-pass: a fixed cutoff through the FFT, a moving one sample by sample"""
    if np.isscalar(cutoff):
        X = np.fft.rfft(x)
        f = np.fft.rfftfreq(len(x), 1 / SR)
        return np.fft.irfft(X / (1 + (f / cutoff) ** 2), len(x))
    a = np.exp(-2 * np.pi * np.asarray(cutoff) / SR) * np.ones(len(x))
    y = np.zeros_like(x)
    acc = 0.0
    for i in range(len(x)):
        acc = a[i] * acc + (1 - a[i]) * x[i]
        y[i] = acc
    return y


def sweep(dur=0.6, level=0.10):
    t = _t(dur)
    u = t / dur
    noise = rng.standard_normal(len(t))
    y = _lowpass(noise, 300 + 5000 * np.sin(np.pi * u) ** 2)
    return level * 3.0 * y * np.sin(np.pi * u) ** 1.5


def swell(f=82.0, dur=1.6, level=0.12, rising=False):
    t = _t(dur)
    u = t / dur
    f_t = f * (1 + (0.5 * u if rising else -0.15 * u))
    ph = 2 * np.pi * np.cumsum(f_t) / SR
    e = np.sin(np.pi * u) ** 2
    return level * e * (np.sin(ph) + 0.3 * np.sin(2 * ph))


def bed(dur, level=0.035):
    t = _t(dur)
    s = np.zeros(len(t))
    for f, w in ((110.0, 1.0), (164.81, 0.6), (220.0, 0.45), (329.63, 0.18)):
        s += w * np.sin(2 * np.pi * f * t + rng.random() * 6.28) * (0.8 + 0.2 * np.sin(2 * np.pi * t / (7 + f / 100)))
    air = _lowpass(rng.standard_normal(len(t)), 900) * 0.6
    fade = np.minimum(1.0, np.minimum(t / 2.0, (dur - t) / 2.5))
    return level * fade * (s / 2.2 + air)


def count(dur, n=10, level=0.06):
    """ticks that speed up as a number counts up to its value"""
    out = []
    for k in range(n):
        u = k / n
        out.append((dur * (1 - (1 - u) ** 2), tick(level, 1800 + 900 * u)))
    return out


# ---------------------------------------------------------------- mixing
class Mix:
    def __init__(self, seconds):
        self.buf = np.zeros((int(seconds * SR) + SR, 2))

    def add(self, at, sound, pan=0.0):
        i = int(at * SR)
        if i < 0 or i >= len(self.buf):
            return
        s = sound[: len(self.buf) - i]
        lft, rgt = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
        self.buf[i:i + len(s), 0] += s * lft * 1.41
        self.buf[i:i + len(s), 1] += s * rgt * 1.41

    def write(self, path, seconds):
        x = self.buf[: int(seconds * SR)]
        x = np.tanh(x * 1.2) / np.tanh(1.2)
        peak = np.abs(x).max() or 1
        x = x / peak * 0.89
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with wave.open(path, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes((x * 32767).astype("<i2").tobytes())
        print("wrote", os.path.relpath(path, HERE), f"{seconds:.1f} s")


L, R = -0.55, 0.55          # Quicx's side of the screen, the other queue's
LEAD = 2 / 30               # a sound starts 2 frames before its picture: early reads as in sync


def film_events(mx, act, ev, clip, at, dur):
    """the run's own events during a clip's window, at the frame they happen"""
    w0 = clip["start"] + LEAD

    def inside(t):
        return w0 <= t < w0 + dur

    if act == "rover":
        for t in ev["quicx"]:
            if inside(t):
                mx.add(at + t - w0, chime(988), L)
        for t in ev["other"]:
            if inside(t):
                mx.add(at + t - w0, chime(659, 0.10), R)
    elif act == "line":
        for t in ev["quicx"]:
            if inside(t):
                mx.add(at + t - w0, chime(880), L)
        for t in ev["shipped_other"]:
            if inside(t):
                mx.add(at + t - w0, thud(), R)
    elif act == "drone":
        for t, _ in ev["quicx"]:
            if inside(t):
                mx.add(at + t - w0, chime(1047), L)
        for a, e in ev["outages"]:
            if inside(a):
                mx.add(at + a - w0, swell(73.4))
            if e is not None and inside(e):
                mx.add(at + e - w0, swell(98.0, 1.0, rising=True))


def main_score(tl, data):
    fps = tl["fps"]
    starts, t = {}, 0.0
    for sc in tl["main"]:
        starts[sc["id"]] = t
        t += sc["s"]
    total = t
    mx = Mix(total)
    mx.add(0, bed(total))
    for sid in tl["wipes_after"]:                         # scene changes
        i = [s["id"] for s in tl["main"]].index(sid)
        mx.add(starts[tl["main"][i + 1]["id"]] - 0.3, sweep())
    # open: the part lands in the reject bin
    o = data["clips"]["open"]
    for tp in data["events"]["line"]["quicx"]:
        if o["start"] <= tp < o["start"] + 5:
            mx.add(starts["open"] + tp - o["start"], chime(880), L)
    mx.add(starts["title"] + 0.55, chime(440, 0.14, 1.6))
    mx.add(starts["title"] + 0.55, thud(0.12))
    # the queue fills: a tick every few frames, then the queue is full
    cap = data["rover"]["capacity"]
    fill = cap / (data["rover"]["cam_hz"] - 1000 / data["rover"]["model_ms"])
    t0 = starts["problem"] + 24 / fps          # Intro.tsx: the fill starts 24 frames in
    for i in range(0, cap, 3):
        mx.add(t0 + fill * i / cap, tick(0.05, 1500 + 1500 * i / cap))
    mx.add(t0 + fill, swell(110.0, 1.4, 0.10))
    # the two rules: an arrival, and what each queue throws away
    r = tl["rules_events"]
    for k in range(r["n"]):
        f = r["first"] + k * r["gap_first"] if k < 2 else r["rest"] + (k - 2) * r["gap"]
        at = starts["rules"] + f / fps - LEAD
        mx.add(at, tick(0.07, 2200))
        mx.add(at + 0.06, tick(0.06, 900), L)               # Quicx: the least valuable, quietly
        mx.add(at + 0.06, tick(0.10, 3400), R)              # drop-head: the most valuable
    # the machines: film windows react to the run's events; results count up
    for sc in tl["main"]:
        if "parts" not in sc:
            continue
        at = starts[sc["id"]]
        for kind, dur, *clip in sc["parts"]:
            if kind == "film":
                film_events(mx, sc["id"], data["events"][sc["id"]], data["clips"][clip[0]], at, dur)
            elif kind == "result":
                for row in range(2):
                    s0 = at + (20 + row * 22 + 6) / fps
                    for dt, snd in count(34 / fps):
                        mx.add(s0 + dt, snd, L)
                        mx.add(s0 + dt + 4 / fps, snd * 0.8, R)
                mx.add(at + (20 + 22 + 6 + 34) / fps, chime(660, 0.10, 0.8))
            at += dur
    # inside the simulations: one soft tone per view
    at = starts["inside"]
    for name, dur, _ in tl["inside"]:
        mx.add(at + 0.1, chime(523, 0.08, 0.7))
        at += dur
    # the result in short: each row rolls in, Quicx's number lands with a chime
    if "summary" in starts:
        for i in range(4):
            s0 = starts["summary"] + (14 + i * 14) / fps
            for dt, snd in count(26 / fps, 8):
                mx.add(s0 + 4 / fps + dt, snd, L)
            mx.add(s0 + 30 / fps, chime(784 + 110 * i, 0.12, 0.7), L)
    # how the pool works (Pool.tsx: pages appear at 6, close-up at 96, fill at 200, drain at 290 frames)
    if "pool" in starts:
        p0 = starts["pool"]
        for k in range(12):
            mx.add(p0 + (6 + k * 2.2) / fps, tick(0.04, 1200 + 60 * k))
        mx.add(p0 + 96 / fps - 0.2, sweep(0.5, 0.07))
        for k in range(16):
            mx.add(p0 + (200 + k * 2.5) / fps, tick(0.05, 1400 + 120 * k), L)
        for k in range(16):
            mx.add(p0 + (300 + k * 2.5) / fps, tick(0.04, 3200 - 120 * k), R)
        mx.add(p0 + 300 / fps, swell(98.0, 1.4, 0.08))
    # memory: the lines draw, then the numbers settle
    mx.add(starts["memory"] + 1.0, sweep(5.0, 0.05))
    mx.add(starts["memory"] + 190 / fps, chime(587, 0.10, 0.9))
    mx.add(starts["close"] + 0.3, chime(440, 0.14, 2.0))
    mx.add(starts["close"] + 0.3, chime(660, 0.08, 2.0))
    # music: a pad under the opening, a build while the queue fills, the groove from the rules on
    S = starts
    groove = {"pad", "hats", "kick", "clap", "bass", "arp"}
    sections = [(0, S["problem"], {"pad"}), (S["problem"], S["problem"] + 4, {"pad", "hats"}),
                (S["problem"] + 4, S["rules"], {"pad", "hats", "build"}), (S["rules"], S["pool"], groove),
                (S["pool"], S["memory"], {"pad", "hats", "bass", "arp"}),
                (S["memory"], S["inside"], {"pad", "hats", "kick", "bass"}), (S["inside"], S["close"], groove),
                (S["close"], total, {"pad"})]
    hits, drops = [S["title"] + 10 / fps, S["close"] + 4 / fps], []
    for sc in tl["main"]:
        at = S[sc["id"]]
        for kind, dur, *clip in sc.get("parts", []):
            if kind == "result":
                drops.append((at, 2))
                hits += [at + (16 + 26) / fps, at + (16 + 34 + 26) / fps]   # each Quicx bar crashing in
            at += dur
    hits += [S["summary"] + (12 + i * 30 + 22) / fps for i in range(4)]
    cuts = [S[tl["main"][[x["id"] for x in tl["main"]].index(w) + 1]["id"]] for w in tl["wipes_after"]]
    for c in cuts:
        mx.add(c, thud(0.10))
    mus = music.arrange(total + 1, sections, hits=hits, drops=drops, risers=cuts)
    n = min(len(mus), len(mx.buf))
    # the music steps back under every event sound, so the data stays in front
    ev = music.envelope(np.abs(mx.buf[:n]).max(1), attack=0.004, release=0.25)
    duck = 1 - 0.45 * np.clip(ev / max(1e-9, np.percentile(ev, 99.5)), 0, 1)
    mx.buf[:n] += mus[:n] * 0.55 * duck[:, None]
    mx.write(os.path.join(HERE, "public", "audio", "main.wav"), total)


def mujoco_score(tl, data):
    total = sum(s["s"] for s in tl["mujoco"])
    mx = Mix(total)
    mx.add(0, bed(total, 0.03))
    at = 0.0
    for sc in tl["mujoco"]:
        if at > 0:
            mx.add(at - 0.3, sweep(0.6, 0.07))
        if sc["id"] == "thermal" and "thermal" in data:
            hp = data["thermal"]["hot_px"]
            for i in range(1, len(hp)):
                if hp[i] >= data["thermal"]["hot_min"] and hp[i - 1] < data["thermal"]["hot_min"]:
                    t = at + (i - sc.get("at", 0) * 30) / 30
                    if at <= t < at + sc["s"]:
                        mx.add(t, chime(1047))
        at += sc["s"]
    calm_music(mx, total, 0.45)
    mx.write(os.path.join(HERE, "public", "audio", "mujoco.wav"), total)


def calm_music(mx, total, gain=0.4):
    """a quiet groove under a whole run: pad, bass, light hats; it steps back under every event"""
    sections = [(0, 4, {"pad"}), (4, total - 4, {"pad", "hats", "bass", "arp"}), (total - 4, total, {"pad"})]
    mus = music.arrange(total + 1, sections)
    n = min(len(mus), len(mx.buf))
    ev = music.envelope(np.abs(mx.buf[:n]).max(1), attack=0.004, release=0.3)
    duck = 1 - 0.5 * np.clip(ev / max(1e-9, np.percentile(ev, 99.5)), 0, 1)
    mx.buf[:n] += mus[:n] * gain * duck[:, None]


def full_scores(tl, data):
    for act in ("rover", "line", "drone"):
        total = tl["full"][act]
        mx = Mix(total)
        film_events(mx, act, data["events"][act], {"start": 0.0}, 0.0, total)
        calm_music(mx, total)
        mx.write(os.path.join(HERE, "public-full", act, "score.wav"), total)
    total = tl["full"]["burst"]
    mx = Mix(total)
    mx.add(4.0, swell(98.0, 2.0, 0.12, rising=True))      # the burst is sent at 4 s
    calm_music(mx, total)
    mx.write(os.path.join(HERE, "public-full", "burst", "score.wav"), total)


def teaser_score(data):
    """Teaser.tsx: hook 4 s, problem 4, rule 5, three proofs of 4, end 5"""
    fps, total = 30, 30.0
    st = dict(hook=0, problem=4, rule=8, p1=13, p2=17, p3=21, end=25)
    mx = Mix(total)
    film_events(mx, "line", data["events"]["line"], data["clips"]["line-wide"], 0.0, 4.0)
    for i in range(3):                                   # the problem, one line a beat
        mx.add(st["problem"] + i - LEAD, tick(0.09, 1600 + 400 * i))
    for k in range(18):                                  # the trays fill
        at = st["rule"] + (24 + 5 * k) / fps - LEAD
        mx.add(at, tick(0.05, 900), L)
        mx.add(at, tick(0.08, 3200), R)
    for p in ("p1", "p2", "p3"):
        mx.add(st[p] + 12 / fps - LEAD, thud(0.14), R)        # the other queue's number
        mx.add(st[p] + 45 / fps - LEAD, chime(880, 0.18), L)  # Quicx's, crashing in
    mx.add(st["end"] + 0.15, chime(440, 0.14, 2.0))
    mx.add(st["end"] + 0.15, chime(660, 0.08, 2.0))
    cuts = [st[k] for k in ("problem", "rule", "p1", "p2", "p3", "end")]
    for c in cuts:
        mx.add(c - 0.3, sweep(0.6, 0.08))
    groove = {"pad", "hats", "kick", "clap", "bass", "arp"}
    sections = [(0, 4, {"pad", "hats", "build"}), (4, 8, {"pad", "hats", "kick", "bass"}), (8, 25, groove),
                (25, 30, {"pad"})]
    hits = [st["problem"] + 2, st["p1"] + 1.5, st["p2"] + 1.5, st["p3"] + 1.5, st["end"] + 4 / fps]
    mus = music.arrange(total + 1, sections, hits=hits, drops=[(st[p], 1) for p in ("p1", "p2", "p3")], risers=cuts)
    n = min(len(mus), len(mx.buf))
    ev = music.envelope(np.abs(mx.buf[:n]).max(1), attack=0.004, release=0.25)
    duck = 1 - 0.45 * np.clip(ev / max(1e-9, np.percentile(ev, 99.5)), 0, 1)
    mx.buf[:n] += mus[:n] * 0.6 * duck[:, None]
    mx.write(os.path.join(HERE, "public", "audio", "teaser.wav"), total)


def main():
    import sys
    tl = json.load(open(os.path.join(HERE, "src", "data", "timeline.json")))
    data = json.load(open(os.path.join(HERE, "src", "data", "runs.json")))
    if "--full" in sys.argv:                 # only the full runs' sound
        full_scores(tl, data)
        return
    if "--mujoco" in sys.argv:               # only the MuJoCo video's sound
        mujoco_score(tl, data)
        return
    main_score(tl, data)
    teaser_score(data)
    mujoco_score(tl, data)
    full_scores(tl, data)


if __name__ == "__main__":
    main()
