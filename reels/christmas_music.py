#!/usr/bin/env python3
"""Original Christmas backing track for christmas_tree.py, synthesised in numpy.

    python3 christmas_music.py music.wav                 # 20 s seamless loop
    python3 christmas_music.py music.wav in.mp4 out.mp4  # and mux into a video

120 BPM, D major, ten 2-second bars starting at 0.2 s, so bar lines land on
the first bulbs (6.2 s) and the star (10.2 s). Everything is mixed on a
circular 20 s buffer: tails that run past the end wrap round to the start.
"""
import subprocess
import sys
import wave

import numpy as np

from christmas_tree import DUR, GIFTS, MESSAGE, ORNAMENTS

SR = 48000
N = int(SR * DUR)
BEAT, BAR, OFFSET = 0.5, 2.0, 0.2
rng = np.random.default_rng(24)
dry = np.zeros((2, N))
send = np.zeros((2, N))                    # reverb input


def hz(midi):
    return 440.0 * 2 ** ((midi - 69) / 12)


def add(sig, at, gain=1.0, pan=0.0, wet=0.3):
    idx = (int(round(at * SR)) + np.arange(len(sig))) % N
    a = (pan + 1) * np.pi / 4
    for ch, g in enumerate((np.cos(a), np.sin(a))):
        np.add.at(dry[ch], idx, sig * gain * g)
        np.add.at(send[ch], idx, sig * gain * g * wet)


def axis(sec):
    return np.arange(int(sec * SR)) / SR


def band(sig, lo, hi):
    """Zero-phase band filter with soft edges."""
    f = np.fft.rfftfreq(len(sig), 1 / SR) + 1e-9
    curve = 1 / (1 + (lo / f) ** 4) / (1 + (f / hi) ** 4)
    return np.fft.irfft(np.fft.rfft(sig) * curve, len(sig))


# ------------------------------------------------------------- instruments
def bell(m, sec=1.6, bright=1.0):
    """Celesta / glockenspiel."""
    t, f = axis(sec), hz(m)
    s = np.zeros_like(t)
    for ratio, amp, decay in [(1, 1, 3.2), (2, .32, 5), (3.01, .20 * bright, 8),
                              (5.42, .12 * bright, 14)]:
        if f * ratio < 16000:
            s += amp * np.sin(2 * np.pi * f * ratio * t) * np.exp(-decay * t)
    return s * np.minimum(t / 0.002, 1) * np.minimum((sec - t) / 0.05, 1)


def tubular(m, sec=4.0):
    t, f = axis(sec), hz(m)
    s = sum(a * np.sin(2 * np.pi * f * r * t) * np.exp(-d * t)
            for r, a, d in [(0.5, .35, .9), (1, 1, 1.1), (1.5, .3, 1.8),
                            (2, .5, 1.6), (2.75, .25, 3), (4.1, .15, 5)])
    return s * np.minimum(t / 0.003, 1) * np.minimum((sec - t) / 0.2, 1)


def pad(m, sec):
    t, f = axis(sec), hz(m)
    s = np.zeros_like(t)
    for cents in (-6, 0, 7):
        ff = f * 2 ** (cents / 1200)
        for k in range(1, 7):
            s += np.sin(2 * np.pi * ff * k * t + rng.uniform(0, 6.28)) / k ** 1.8
    env = np.minimum(t / 0.25, 1) * np.minimum((sec - t) / 0.35, 1)
    return s * env / 3


def bass(m, sec):
    t, f = axis(sec), hz(m)
    s = (np.sin(2 * np.pi * f * t) + .45 * np.sin(4 * np.pi * f * t)
         + .15 * np.sin(6 * np.pi * f * t))
    return s * np.exp(-2.2 * t) * np.minimum(t / .006, 1) * np.minimum((sec - t) / .04, 1)


def sleigh():
    t = axis(0.22)
    s = band(rng.normal(size=len(t)), 5500, 14000) * .8
    for f in (4310, 5570, 6730, 7990, 9280):
        s += .35 * np.sin(2 * np.pi * f * t + rng.uniform(0, 6.28))
    return s * np.exp(-19 * t) * np.minimum(t / .004, 1)


def kick():
    t = axis(0.3)
    return np.sin(2 * np.pi * (52 * t + 3.2 * (1 - np.exp(-28 * t)))) * np.exp(-13 * t)


def snap():
    t = axis(0.2)
    return band(rng.normal(size=len(t)), 900, 7000) * np.exp(-24 * t)


def whoosh(sec, lo, hi, rise=True):
    t = axis(sec)
    u = t / sec
    env = np.sin(np.pi * u ** (1.8 if rise else .6)) ** 2
    return band(rng.normal(size=len(t)), lo, hi) * env


def pop():
    t = axis(0.16)
    f = 260 + 520 * (t / .16)
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-22 * t) * np.minimum(t / .003, 1)


def key_click():
    t = axis(0.05)
    return (band(rng.normal(size=len(t)), 1800, 8000) * np.exp(-120 * t)
            + .3 * np.sin(2 * np.pi * 310 * t) * np.exp(-90 * t))


# ------------------------------------------------------------- score
D, Fsm, G, A, Bm, Em, Dfs = ((50, [62, 66, 69]), (54, [61, 66, 69]),
                             (43, [62, 67, 71]), (45, [61, 64, 69]),
                             (47, [62, 66, 71]), (52, [64, 67, 71]),
                             (54, [62, 66, 69]))
CHORDS = [(D, D), (G, D), (Em, A),                 # snow, trunk, tree grows
          (D, Fsm), (G, A),                        # bulbs
          (D, Fsm), (G, A), (Bm, Dfs), (Em, A),    # star, gifts, message
          (D, D)]
# (beat within the section, midi, length in beats)
TUNE_BULBS = [(0, 78, 1), (1, 76, .5), (1.5, 74, .5), (2, 73, 1), (3, 69, 1),
              (4, 71, .5), (4.5, 74, .5), (5, 79, 1), (6, 76, .5), (6.5, 73, .5),
              (7, 76, 1)]
TUNE_MAIN = [(0, 81, 1.5), (1.5, 78, .5), (2, 81, .5), (2.5, 85, .5), (3, 81, 1),
             (4, 83, 1), (5, 79, .5), (5.5, 83, .5), (6, 81, 1), (7, 76, 1),
             (8, 78, .5), (8.5, 74, .5), (9, 83, 1), (10, 81, .5), (10.5, 78, .5),
             (11, 74, 1), (12, 79, .5), (12.5, 78, .5), (13, 76, 1), (14, 73, .5),
             (14.5, 76, .5), (15, 81, 1), (16, 86, 2)]


def at_beat(bar, beat):
    return OFFSET + bar * BAR + beat * BEAT


def compose():
    for bar, pair in enumerate(CHORDS):
        full = 5 <= bar <= 8
        mid = bar in (3, 4)
        for half, (root, notes) in enumerate(pair):
            t0 = at_beat(bar, half * 2)
            for j, m in enumerate(notes):
                add(pad(m, 1.3), t0, .075 if full else .06, (j - 1) * .5, .5)
            if full or mid:
                add(bass(root, .48), t0, .30 if full else .20, 0, .05)
                add(bass(root + (12 if root < 48 else 0), .4), t0 + .5,
                    .20 if full else .12, 0, .05)
        for e in range(8):                                    # sleigh bells
            level = (.30 if full else .18 if mid else .06)
            if bar == 9 and e > 3:
                continue
            add(sleigh(), at_beat(bar, e / 2), level * (1 if e % 2 == 0 else .55),
                .25, .15)
        if full:
            for b in (0, 2):
                add(kick(), at_beat(bar, b), .42, 0, .03)
            for b in (1, 3):
                add(snap(), at_beat(bar, b), .20, -.1, .25)
            for e in range(8):                                # broken chords
                notes = pair[e // 4][1]
                add(bell(notes[(e * 2) % 3] + 12, .9, .5), at_beat(bar, e / 2),
                    .055, -.55, .4)

    for m, at in [(74, 0), (81, 1), (78, 2), (69, 3)]:        # sparse intro
        add(bell(m, 2.2), at_beat(0, at), .13, .2, .6)
    for b, m, n in TUNE_BULBS:
        add(bell(m, .9 + n * .5), at_beat(3, b), .20, .1, .4)
    for b, m, n in TUNE_MAIN:
        add(bell(m, .9 + n * .5), at_beat(5, b), .24, .1, .4)
        add(bell(m - 12, .9 + n * .5, .3), at_beat(5, b), .13, -.1, .3)


def effects():
    add(whoosh(.8, 200, 1400), .5, .25, 0, .4)                 # trunk
    scale = [62, 64, 66, 69, 71]
    for i in range(38):                                        # tree letters
        u = i / 37
        m = scale[i % 5] + 12 * (i // 13)
        add(bell(m + 12, .5, .6), 1.2 + 4.75 * u, .035 + .045 * u,
            .7 * np.sin(i * 1.9), .5)
    add(whoosh(1.0, 1500, 9000), 5.2, .10, 0, .5)              # into the bulbs
    for i in range(22):                                        # bulbs
        add(bell(98 + [0, 2, 5, 9][i % 4], .25), 6.0 + 3.8 * i / 22, .020,
            .8 * np.sin(i * 1.1), .5)
    for i, orn in enumerate(ORNAMENTS):                        # ornaments
        add(pop(), orn[3], .045, .6 * np.sin(i * 2.4), .3)
    add(whoosh(1.1, 1200, 10000), 9.15, .16, 0, .5)            # star
    for i, m in enumerate([74, 78, 81, 86, 90, 93, 98]):
        add(bell(m, 1.8), 10.2 + i * .035, .11, -.6 + .2 * i, .7)
    add(tubular(62), 10.2, .22, 0, .6)
    for i, gift in enumerate(GIFTS):                           # gifts
        add(pop(), gift[6] + .1, .36, [-.4, .4, .2, -.2][i], .3)
        add(bell([86, 88, 90, 93][i], .7), gift[6] + .12, .15, 0, .5)
    for i, ch in enumerate(MESSAGE):                           # typing
        if ch != " ":
            add(key_click(), 12.6 + 3.0 * i / len(MESSAGE), .42,
                .4 * (i / len(MESSAGE) - .5), .08)
    add(tubular(74, 3), 15.7, .10, 0, .6)                      # message done
    for i, m in enumerate([93, 90, 86, 81, 78, 74, 69]):       # dissolve
        add(bell(m, .9), 19.38 + i * .06, .07, .5 - .16 * i, .7)
    add(whoosh(.8, 500, 5000, False), 19.35, .10, 0, .5)


def reverb():
    t = axis(2.4)
    out = np.zeros((2, N))
    for ch in range(2):
        ir = band(rng.normal(size=len(t)), 250, 6500) * np.exp(-2.9 * t)
        ir *= np.minimum(t / .012, 1) / np.sqrt(np.sum(ir ** 2))
        out[ch] = np.fft.irfft(np.fft.rfft(send[ch]) * np.fft.rfft(ir, N), N)
    return out


def loudness(path):
    log = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af",
                          "ebur128=peak=true", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    tail = log[log.rindex("Summary:"):]
    return (float(tail.split("I:")[1].split()[0]),
            float(tail.split("Peak:")[1].split()[0]))


def save(path, mix):
    data = (np.clip(mix, -1, 1).T * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data.tobytes())


def main():
    out = sys.argv[1]
    compose()
    effects()
    mix = dry + reverb()
    mix *= .5 / np.abs(mix).max()
    gain = 1.0
    for _ in range(4):                     # settle at -14 LUFS, soft ceiling
        save(out, .84 * np.tanh(mix * gain / .84))
        gain *= 10 ** ((-14.0 - loudness(out)[0]) / 20)
    save(out, .84 * np.tanh(mix * gain / .84))
    print("LUFS / true peak dB:", loudness(out))
    if len(sys.argv) > 3:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", sys.argv[2],
                        "-i", out, "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "256k", "-t", str(DUR),
                        "-movflags", "+faststart", sys.argv[3]], check=True)
        print("saved", sys.argv[3])


if __name__ == "__main__":
    main()
