"""Makes the singers for web/public/sounds, one by one and as a choir, from VocalSet (Wilkins, Seetharaman, Wahl and Pardo, 2018, CC BY 4.0).

    python tools/soloists.py <folder of VocalSet, with its FULL> web/public/sounds [soprano alto tenor bass women men]

Needs numpy, soundfile, pedalboard, scipy and pyworld (only to hear the pitch: the sound itself is the recording).
A singer holds a few notes for two seconds and sings the others in slow scales. Every note is brought to its exact pitch
and made longer by going back to an earlier moment where the wave is the same, so that it never sounds like two people.
"""

import base64
import io
import json
import re
import sys
import zlib
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pedalboard
import pyworld
import soundfile as sf
from scipy.ndimage import gaussian_filter1d, uniform_filter1d
from scipy.signal import fftconvolve, resample_poly

RATE = 44100
STEP = 0.005  # seconds between two looks at the pitch
LONG = 5.0  # seconds of every note, from where it goes round
VIBRATO = 24  # cents, as deviation: what singers do when they sing together, and not an opera alone
# Who sings what alone, and the notes of the file: a soprano, a mezzo, a tenor and a bass
VOICES = {
    "soprano": ("female2", range(58, 83, 2)), "alto": ("female8", range(52, 79, 2)),
    "tenor": ("male3", range(46, 73, 2)), "bass": ("male8", range(38, 65, 2)),
}  # fmt: skip
CHOIR = {
    "women": (["female2", "female8", "female6", "female5", "female1", "female3"], range(53, 85, 2)),
    "men": (["male3", "male8", "male2", "male1", "male7", "male4"], range(39, 71, 2)),
}
HELD = (2.2, 5.9)  # the seconds of a choir's note that the player blends into themselves


@dataclass
class Take:
    file: Path
    midi: float
    start: float
    length: float
    vibrato: float
    way: str


def pitch(x: np.ndarray) -> np.ndarray:
    """Semitones every STEP seconds, nan where nobody sings."""
    y = x.astype("float64")
    f0, t = pyworld.dio(y, RATE, f0_floor=60, f0_ceil=1200, frame_period=STEP * 1000)
    f0 = pyworld.stonemask(y, f0, t, RATE)
    return np.where(f0 > 0, 69 + 12 * np.log2(np.maximum(f0, 1) / 440), np.nan)


def load(path: Path) -> np.ndarray:
    x, rate = sf.read(path, always_2d=True, dtype="float32")
    assert rate == RATE, path
    return x.mean(1)


def takes(path: Path) -> list[Take]:
    """The notes that are held in a recording."""
    m = pitch(load(path))
    half = 18  # about half a wave of vibrato
    ok = np.isfinite(m)
    centre = np.full(len(m), np.nan)
    for i in range(len(m)):
        a, b = max(0, i - half), i + half
        if ok[a:b].mean() > 0.8:
            centre[i] = np.nanmedian(m[a:b])
    out, i = [], 0
    while i < len(m):
        j = i + 1
        while np.isfinite(centre[i]) and j < len(m) and np.isfinite(centre[j]) and abs(centre[j] - np.median(centre[i:j])) < 0.45:
            j += 1
        if (j - i) * STEP > 0.45:
            way = "long" if "long_tones" in str(path) else "scale"
            out.append(Take(path, float(np.nanmedian(m[i:j])), i * STEP, (j - i) * STEP, float(np.nanstd(m[i:j]) * 100), way))
        i = j
    return out


def choose(all_takes: list[Take], midi: int) -> list[Take]:
    """The best recordings for a note first: near it, long, and neither stiff nor wobbling."""
    def cost(t: Take) -> float:
        far = abs(t.midi - midi)
        soft = 1.5 if re.search(r"_pp_|piano", t.file.name) else 0
        return far * (1 if far < 3 else 1.6) + 2.2 * max(0, 1.8 - t.length) + max(0, 25 - t.vibrato) / 12 + max(0, t.vibrato - 90) / 25 + soft

    return sorted(all_takes, key=cost)


def bend(x: np.ndarray, midi: float, dice: np.random.Generator, vibrato: float = VIBRATO) -> np.ndarray:
    """At the exact pitch, without drifting, and with so much vibrato: less where there was more, and some where the note
    was held straight, or a melody would change singers at every step."""
    m = pitch(x)
    good = np.isfinite(m)
    good[good] = np.abs(m[good] - np.median(m[good])) < 2.5
    at = np.arange(len(m))
    m = gaussian_filter1d(np.interp(at, at[good], m[good]), 1.2)
    centre = gaussian_filter1d(uniform_filter1d(m, 37, mode="nearest"), 8)
    swing = m - centre
    depth = np.sqrt(np.maximum(0, uniform_filter1d(swing**2, 60, mode="nearest"))) * 100 + 1
    keep = np.minimum(1, vibrato / depth)
    turns = np.cumsum(5.3 + gaussian_filter1d(dice.normal(0, 1, len(m)), 40) * 3) * STEP * 2 * np.pi
    more = np.sqrt(np.maximum(0, vibrato**2 - (depth * keep) ** 2)) * np.sqrt(2) / 100 * np.sin(turns + dice.uniform(0, 6))
    speed = 2 ** ((midi + swing * keep + more - m) / 12)
    # Read the recording a little faster or slower at every moment.
    fine = resample_poly(x, 4, 1)
    rate = np.interp(np.arange(int(len(x) * 1.2)) / RATE / STEP, at, speed)
    place = np.concatenate([[0], np.cumsum(rate)])
    place = place[place < len(x) - 2] * 4
    return np.interp(place, np.arange(len(fine)), fine).astype("float32")


def even(x: np.ndarray, seconds: float = 0.35) -> np.ndarray:
    slow = np.sqrt(uniform_filter1d(x.astype("float64") ** 2, int(seconds * RATE), mode="nearest")) + 1e-6
    return (x * np.clip(np.median(slow) / slow, 0.35, 3)).astype("float32")


def alike(x: np.ndarray, at: int, a: int, b: int, wide: int) -> tuple[np.ndarray, np.ndarray]:
    """The places between a and b where the wave goes on as it does at `at`, and how alike they are."""
    want = x[at - wide : at + wide]
    where = x[a - wide : b + wide]
    dots = fftconvolve(where, want[::-1], "valid")
    power = np.concatenate([[0], np.cumsum(where.astype("float64") ** 2)])
    norm = np.sqrt((power[2 * wide :] - power[: -2 * wide]) * (want.astype("float64") ** 2).sum()) + 1e-9
    score = dots[: len(norm)] / norm
    order = []
    left = score.copy()
    for _ in range(6):
        k = int(np.argmax(left))
        order.append(k)
        left[max(0, k - int(0.06 * RATE)) : k + int(0.06 * RATE)] = -1
    return np.array(order) + a, score[order]


def join(out: np.ndarray, x: np.ndarray, start: int, fade: int) -> np.ndarray:
    """x from `start` on, after the last of out, over a short moment in which both are the same wave."""
    ramp = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, 2 * fade))
    return np.concatenate([out[:-2 * fade], out[-2 * fade :] * (1 - ramp) + x[start - fade : start + fade] * ramp, x[start + fade :]])


def hold(x: np.ndarray, dice: np.random.Generator, long: float) -> tuple[np.ndarray, tuple[float, float], float]:
    """The note for as long as wanted, the seconds between which it goes round, and the worst join in it."""
    wide, fade = int(0.05 * RATE), int(0.02 * RATE)
    first, last = int(0.12 * RATE), len(x) - wide - int(0.04 * RATE)
    out, worst = x[: last + fade], 1.0
    while len(out) < long * RATE:
        # Leave from different places, or the ear learns the round.
        best = None
        for _ in range(5):
            leave = int(dice.integers(int(first + 0.62 * (last - first)), last))
            enter = max(first + wide, 0), max(first + wide + 1, leave - int(0.17 * RATE))
            places, scores = alike(x, leave, *enter, wide)
            for p, s in zip(places, scores):
                gain = s + 0.05 * min(1, (leave - p) / RATE) + dice.uniform(0, 0.02)
                if best is None or gain > best[0]:
                    best = gain, s, leave, int(p)
        _, s, leave, p = best
        worst = min(worst, s)
        # `out` ends with x up to `last`: take it back to where we leave.
        out = join(out[: len(out) - (last - leave)], x[: last + fade], p, fade)
    end = len(out) - int(0.5 * RATE)
    places, scores = alike(out, end, int(0.7 * RATE), int(2.6 * RATE), wide)
    k = int(np.argmax(scores))
    worst = min(worst, scores[k])
    p, tail = int(places[k]), int(0.45 * RATE)
    out = join(out[: end + fade], out[: p + tail], p, fade)
    # Well inside the part that is the same twice: files shift by a few milliseconds when they are made small.
    return out, ((p + tail // 2) / RATE, (end + tail // 2) / RATE), worst


def note(options: list[Take], midi: int, seed: str, long: float = LONG, tries_left: int = 6) -> tuple[np.ndarray, tuple[float, float], str]:
    tries = []
    dice = np.random.default_rng(zlib.crc32(f"{seed}{midi}".encode()))
    for t in options:
        if len(tries) == tries_left:
            break
        x = load(t.file)[int((t.start + 0.02) * RATE) : int((t.start + t.length - 0.02) * RATE)]
        shift = midi - t.midi
        if abs(shift) > 0.7:
            # Keeping the shape of the mouth, or the singer becomes a child or a giant.
            x = pedalboard.time_stretch(x[None], RATE, pitch_shift_in_semitones=shift, preserve_formants=True, high_quality=True)[0]
        blocks = np.sqrt((x[: len(x) // 2205 * 2205].reshape(-1, 2205) ** 2).mean(1))
        if np.isfinite(pitch(x)).mean() < 0.8 or blocks.min() < 0.12 * np.median(blocks):
            continue  # a breath in it
        x, loop, worst = hold(even(bend(x, midi, dice)), dice, long)
        tries.append((worst - 0.01 * len(tries) - 0.02 * abs(shift), x, loop, f"{midi} from {t.midi:.1f} {t.length:.1f}s vib {t.vibrato:.0f} joins {worst:.2f} {t.file.name}"))
        if worst > 0.92 and abs(shift) < 3:
            break
    _, x, loop, story = max(tries, key=lambda t: t[0])
    x = x * (0.1 / np.sqrt((x[int(0.3 * RATE) :] ** 2).mean()))
    n = int(0.004 * RATE)
    x[:n] *= np.linspace(0, 1, n)
    x[-n:] *= np.linspace(1, 0, n)
    return np.clip(x, -1, 1), loop, story


def recordings(source: Path, singer: str) -> list[Path]:
    wanted = r"(long_(straight|forte|pp|messa)|(scales|arpeggios)_.*(slow_forte|slow_piano|vibrato))_a\.wav$"
    return sorted(p for p in source.rglob("*.wav") if singer in p.parts and re.search(wanted, p.name))


def one(job: tuple[list[Take], int, str, float, int]) -> tuple[np.ndarray, tuple[float, float], str]:
    found, midi, singer, long, tries = job
    return note(choose(found, midi), midi, singer, long, tries)


def mix(parts: list[dict[int, np.ndarray]], keys: list[int]) -> dict[int, np.ndarray]:
    """All of them, from left to right and never quite together."""
    dice, length, out = np.random.default_rng(7), int((HELD[1] + 0.2) * RATE), {}
    for k in keys:
        if not any(k in own for own in parts):
            continue
        x = np.zeros((length, 2), "float32")
        for i, own in enumerate(parts):
            if k not in own:
                continue
            at = i * 5 % len(parts) / (len(parts) - 1)  # neighbours in the list don't stand together
            angle = (0.12 + 0.76 * at) * np.pi / 2
            late = int(dice.uniform(0, 0.035) * RATE)
            y = resample_poly(own[k], 1000, 1000 + int(dice.integers(-3, 4)))[: length - late]
            x[late : late + len(y)] += y[:, None] * np.array([np.cos(angle), np.sin(angle)]) * dice.uniform(0.75, 1)
        # Alone a singer cuts through; together they blend.
        x = pedalboard.HighShelfFilter(2400, -4.5, 0.6)(x.T, RATE).T
        x *= 0.1 / np.sqrt((x[RATE:] ** 2).mean())
        n = int(0.02 * RATE)
        x[-n:] *= np.linspace(1, 0, n)[:, None]
        out[k] = np.clip(x, -1, 1).astype("float32")
    return out


def write(out: Path, name: str, notes: dict[int, np.ndarray], loops: dict[int, tuple[float, float]] | None) -> None:
    data = {}
    for midi, x in notes.items():
        f = io.BytesIO()
        with sf.SoundFile(f, "w", RATE, 1 if x.ndim == 1 else 2, format="MP3", subtype="MPEG_LAYER_III", compression_level=0.6) as s:
            s.write(x)
        data[midi] = base64.b64encode(f.getvalue()).decode()
    rounds = {"loops": {k: [round(a, 6), round(b, 6)] for k, (a, b) in loops.items()}} if loops else {"held": HELD}
    (out / f"{name}.json").write_text(json.dumps({**rounds, "notes": data}))
    print(f"{name}: {len(data)} notes, {(out / f'{name}.json').stat().st_size / 1e6:.1f} MB")


def main(source: Path, out: Path, *names: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    names = names or (*VOICES, *CHOIR)
    parts = {n: ([VOICES[n][0]], VOICES[n][1]) if n in VOICES else CHOIR[n] for n in names}
    singers = sorted({s for who, _ in parts.values() for s in who})
    with ProcessPoolExecutor() as pool:
        files = [(s, f) for s in singers for f in recordings(source, s)]
        found: dict[str, list[Take]] = {s: [] for s in singers}
        for (s, _), held in zip(files, pool.map(takes, [f for _, f in files])):
            found[s] += held
        jobs = [
            # A choir doesn't ask its basses for the tenors' highest notes.
            (n, s, k) for n, (who, keys) in parts.items() for s in who for k in keys if n in VOICES or any(abs(t.midi - k) < 5 for t in found[s])
        ]  # fmt: skip
        made = pool.map(one, [(found[s], k, s, LONG, 6) if n in VOICES else (found[s], k, s, HELD[1] + 0.8, 2) for n, s, k in jobs])
        done = {job: result for job, result in zip(jobs, made)}
    for n, (who, keys) in parts.items():
        if n in VOICES:
            mine = {k: done[n, who[0], k] for k in keys}
            print("\n".join(story for _, _, story in mine.values()))
            write(out, n, {k: x for k, (x, _, _) in mine.items()}, {k: loop for k, (_, loop, _) in mine.items()})
        else:
            write(out, n, mix([{k: done[n, s, k][0] for k in keys if (n, s, k) in done} for s in who], list(keys)), None)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
