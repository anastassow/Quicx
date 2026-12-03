"""Music for the videos, synthesised with numpy (after the code-video-showcase
skill's recipes: sine-sweep kick, noise snare and hats, FM electric piano,
plucked arpeggio, sidechain ducking). No samples, no models, no licences.

120 BPM: a beat is 0.5 s and every scene in timeline.json lasts a whole number
of beats, so every cut lands on a beat. A minor: Am F C G, one chord a bar.
"""
import numpy as np

SR = 48000
BPM = 120
BEAT = 60 / BPM
BAR = 4 * BEAT
rng = np.random.default_rng(11)

CHORDS = [  # (bass root Hz, chord tones Hz)
    (55.00, [220.00, 261.63, 329.63]),    # Am
    (43.65, [174.61, 220.00, 261.63]),    # F
    (65.41, [261.63, 329.63, 392.00]),    # C
    (49.00, [196.00, 246.94, 293.66]),    # G
]


def _t(sec):
    return np.arange(int(sec * SR)) / SR


def kick():
    t = _t(0.45)
    f = 48 + 140 * np.exp(-t * 32)
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 7.5)


def clap():
    t = _t(0.3)
    out = np.zeros(len(t))
    for d in (0.0, 0.011, 0.022):
        i = int(d * SR)
        n = rng.standard_normal(len(t) - i) * np.exp(-t[: len(t) - i] * 38)
        out[i:] += n
    return _hp(out, 900) * 0.5


def hat(open_=False):
    t = _t(0.25 if open_ else 0.06)
    return _hp(rng.standard_normal(len(t)), 7000) * np.exp(-t * (14 if open_ else 70))


def boom():
    t = _t(1.4)
    return np.sin(2 * np.pi * 44 * t) * np.exp(-t * 2.6)


def crash():
    t = _t(1.8)
    return _hp(rng.standard_normal(len(t)), 4000) * np.exp(-t * 2.4) * 0.6


def riser(dur=1.0):
    t = _t(dur)
    u = t / dur
    n = rng.standard_normal(len(t))
    return _bp_sweep(n, 400 + 5000 * u ** 2) * u ** 2


def epiano(f, dur):
    t = _t(dur)
    idx = 1.6 * np.exp(-t * 3)
    return np.sin(2 * np.pi * f * t + idx * np.sin(2 * np.pi * 2 * f * t)) * np.exp(-t * 1.4) * np.minimum(1, t / 0.01)


def pluck(f, dur=0.35):
    t = _t(dur)
    s = sum((1 / n) * np.sin(2 * np.pi * f * n * t) * np.exp(-t * (6 + 3 * n)) for n in range(1, 7))
    return s * np.minimum(1, t / 0.003)


def bass(f, dur):
    t = _t(dur)
    saw = sum(np.sin(2 * np.pi * f * n * t) / n for n in range(1, 9))
    env = np.minimum(1, t / 0.01) * np.exp(-t * 1.1)
    return _lp(saw, 420) * env


def bell(f, dur=3.0):
    t = _t(dur)
    return np.sin(2 * np.pi * f * t + 2.2 * np.exp(-t * 1.5) * np.sin(2 * np.pi * f * 2.76 * t)) * np.exp(-t * 0.9)


def _fft_filter(x, H):
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return np.fft.irfft(X * H(f), len(x))


def _lp(x, fc):
    return _fft_filter(x, lambda f: 1 / np.sqrt(1 + (f / fc) ** 4))


def _hp(x, fc):
    return _fft_filter(x, lambda f: 1 / np.sqrt(1 + (fc / np.maximum(f, 1)) ** 4))


def _bp_sweep(x, centre):
    """a band-pass that moves: filter short blocks at their own centre"""
    out = np.zeros_like(x)
    blk = 2048
    for i in range(0, len(x), blk):
        c = float(np.mean(centre[i:i + blk]))
        seg = x[i:i + blk]
        out[i:i + blk] = _fft_filter(seg, lambda f: np.exp(-((f - c) / (0.6 * c)) ** 2))
    return out


class Bus:
    def __init__(self, seconds):
        self.x = np.zeros(int(seconds * SR) + SR)

    def add(self, at, s, gain=1.0):
        i = int(round(at * SR))
        if i < 0 or i >= len(self.x):
            return
        s = s[: len(self.x) - i]
        self.x[i:i + len(s)] += gain * s


def reverb(x, seconds=1.6, wet=0.18):
    t = _t(seconds)
    ir = rng.standard_normal(len(t)) * np.exp(-t * 4.0)
    ir /= np.sqrt((ir ** 2).sum())
    n = 1 << int(np.ceil(np.log2(len(x) + len(ir))))
    y = np.fft.irfft(np.fft.rfft(x, n) * np.fft.rfft(ir, n), n)[: len(x)]
    return x + wet * y


def envelope(x, attack=0.005, release=0.12):
    a, r = np.exp(-1 / (attack * SR)), np.exp(-1 / (release * SR))
    out = np.zeros_like(x)
    lvl = 0.0
    ax = np.abs(x)
    # decimate for speed: follow at 1 kHz, then repeat
    step = SR // 1000
    for i in range(0, len(x), step):
        v = ax[i:i + step].max()
        k = a if v > lvl else r
        lvl = k ** step * lvl + (1 - k ** step) * v
        out[i:i + step] = lvl
    return out


def arrange(seconds, sections, hits=(), drops=(), risers=()):
    """sections: [(t0, t1, set of parts)] with parts from
    {"pad", "hats", "kick", "clap", "bass", "arp", "build"}.
    hits: times of a boom + crash; drops: (t, beats) where the music dips;
    risers: times a riser should end on. Returns the music, stereo."""
    drums, music = Bus(seconds), Bus(seconds)
    nb = int(seconds / BEAT) + 1
    for b in range(nb):
        t = b * BEAT
        sec = [p for t0, t1, p in sections if t0 <= t < t1]
        if not sec:
            continue
        parts = sec[0]
        bar = int(t // BAR)
        root, tones = CHORDS[bar % 4]
        beat_in_bar = b % 4
        if "kick" in parts:
            drums.add(t, kick(), 0.9)
        if "build" in parts:
            drums.add(t, kick(), 0.5 + 0.4 * (beat_in_bar / 3))
        if "clap" in parts and beat_in_bar in (1, 3):
            drums.add(t, clap(), 0.55)
        if "hats" in parts:
            drums.add(t + BEAT / 2, hat(), 0.22)
            drums.add(t, hat(), 0.12)
        if beat_in_bar == 0:
            if "pad" in parts:
                for f in tones:
                    music.add(t, epiano(f, BAR + 0.6), 0.10)
            if "bass" in parts:
                music.add(t, bass(root, BAR), 0.30)
        if "arp" in parts:
            for k in range(4):        # sixteenths, up the chord an octave
                f = tones[(b * 4 + k) % 3] * 2
                music.add(t + k * BEAT / 4, pluck(f), 0.05 + 0.02 * (k == 0))
    for t in hits:
        drums.add(t, boom(), 0.7)
        drums.add(t, crash(), 0.25)
    for t in risers:
        r = riser(1.0)
        music.add(t - 1.0, r, 0.18)
    m = reverb(music.x, wet=0.22)
    duck = 1 - 0.5 * envelope(drums.x) / max(1e-9, np.abs(drums.x).max())
    m = m * duck
    mix = m + reverb(drums.x, 0.6, 0.06)
    for t, beats in drops:
        i0, i1 = int(t * SR), int((t + beats * BEAT) * SR)
        ramp = np.ones(len(mix))
        ramp[i0:i1] = 0.3
        mix = mix * ramp
    # slight stereo: the music wider than the drums
    left = mix + 0.15 * np.roll(m, 240)
    right = mix + 0.15 * np.roll(m, -240)
    return np.stack([left, right], 1)
