# /// script
# requires-python = ">=3.11,<3.13"
# dependencies = ["numpy", "pedalboard", "pyworld", "scipy", "setuptools<81", "soundfile"]
# ///
"""Makes the singers for web/public/sounds, one by one and as a choir, from VocalSet.

    uv run tools/soloists.py <folder of VocalSet, with its FULL> web/public/sounds [soprano alto tenor bass women men]

VocalSet is by Wilkins, Seetharaman, Wahl and Pardo (2018, CC BY 4.0). A singer holds a few notes for two seconds and sings
the others in slow scales. Every note is brought to its exact pitch and made longer by going back to an earlier moment where
the wave is the same, so that it never sounds like two people. pyworld only hears the pitch: the sound is the recording.
"""

import argparse
import base64
import io
import json
import re
import zlib
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pedalboard
import pyworld
import soundfile as sf
from scipy.ndimage import gaussian_filter1d, uniform_filter1d
from scipy.signal import bilinear_zpk, fftconvolve, resample_poly, sosfilt, zpk2sos

RATE = 44100
STEP = 0.005  # seconds between two looks at the pitch
LONG = 5.0  # seconds of every note, from where it goes round
HELD = (2.2, 5.9)  # the seconds of a choir's note that the player blends into themselves
VIBRATO = 24  # cents, as deviation: what singers do when they sing together, and not an opera alone
BRIGHT = 2000  # Hz: how strongly one sings is heard above this
EDGE = -14  # dB above BRIGHT, and it has to be much the same on every note
EDGES = (1400, 2400, 4200)  # Hz, between the bands whose tone is matched
MIDDLES = (500, 1850, 3200, 6500)  # Hz, the middles of those bands
LOUD = 0.07  # how loud every note is to the ear
GOOD_JOIN = 0.92  # how alike two moments are, from 0 to 1, when nobody hears going from one to the other


@dataclass(frozen=True)
class Section:
    """Who sings, and which notes the file gets. One singer is a soloist."""

    singers: tuple[str, ...]
    keys: range

    @property
    def alone(self) -> bool:
        return len(self.singers) == 1


SECTIONS = {
    "soprano": Section(("female2",), range(58, 83, 2)),
    "alto": Section(("female8",), range(52, 79, 2)),  # a mezzo
    "tenor": Section(("male3",), range(46, 73, 2)),
    "bass": Section(("male8",), range(38, 65, 2)),
    "women": Section(("female2", "female8", "female6", "female5", "female1", "female3"), range(53, 85, 2)),
    "men": Section(("male3", "male8", "male2", "male1", "male7", "male4"), range(39, 71, 2)),
}


@dataclass(frozen=True)
class Take:
    """A note that is held in a recording. Times in seconds, vibrato in cents, edge in dB."""

    file: Path
    midi: float
    start: float
    length: float
    vibrato: float
    edge: float


class Loop(NamedTuple):
    """The seconds between which a note goes round."""

    start: float
    end: float


class Held(NamedTuple):
    sound: np.ndarray
    loop: Loop
    worst: float  # how alike the two sides of its worst join are


class Note(NamedTuple):
    sound: np.ndarray
    loop: Loop
    story: str  # where it comes from


class Job(NamedTuple):
    takes: list[Take]
    midi: int
    singer: str
    seconds: float
    tries: int


# ---- Hearing ---------------------------------------------------------------------------------------


def load(path: Path) -> np.ndarray:
    sound, rate = sf.read(path, always_2d=True, dtype="float32")
    if rate != RATE:
        raise ValueError(f"{path} has {rate} samples a second, not {RATE}")
    return sound.mean(1)


def rms(x: np.ndarray) -> float:
    return np.sqrt((x**2).mean())


def pitch(x: np.ndarray) -> np.ndarray:
    """Semitones every STEP seconds, nan where nobody sings."""
    y = x.astype("float64")
    rough, times = pyworld.dio(y, RATE, f0_floor=60, f0_ceil=1200, frame_period=STEP * 1000)
    hertz = pyworld.stonemask(y, rough, times, RATE)
    return np.where(hertz > 0, 69 + 12 * np.log2(np.maximum(hertz, 1) / 440), np.nan)


def edge(x: np.ndarray) -> float:
    power = np.abs(np.fft.rfft(x)) ** 2
    return float(10 * np.log10(power[int(BRIGHT * len(x) / RATE) :].sum() / power.sum() + 1e-9))


def heard(x: np.ndarray) -> np.ndarray:
    """The sound as ears weigh it: a strong singer is louder than a meter says (A-weighting)."""
    poles = -2 * np.pi * np.array([20.6, 20.6, 107.7, 737.9, 12194, 12194])
    return sosfilt(zpk2sos(*bilinear_zpk([0] * 4, poles, (2 * np.pi * 12194) ** 2 * 1.2589, RATE)), x)


def bands(x: np.ndarray) -> np.ndarray:
    """dB in wide bands; narrower ones would only see where the overtones happen to be."""
    held = x[RATE // 2 :]
    power = np.abs(np.fft.rfft(held)) ** 2
    at = (np.array([0, *EDGES, RATE / 2]) * len(held) / RATE).astype(int)
    return 10 * np.log10(np.array([power[a:b].sum() for a, b in pairwise(at)]) / power.sum() + 1e-7)


def takes(path: Path) -> list[Take]:
    """The notes that are held in a recording."""
    x = load(path)
    m = pitch(x)
    half = 18  # about half a wave of vibrato
    sung = np.isfinite(m)
    centre = np.full(len(m), np.nan)
    for i in range(len(m)):
        around = slice(max(0, i - half), i + half)
        if sung[around].mean() > 0.8:
            centre[i] = np.nanmedian(m[around])
    out, i = [], 0
    while i < len(m):
        j = i + 1
        # A comparison with nan is false, and ends the note.
        while j < len(m) and abs(centre[j] - np.median(centre[i:j])) < 0.45:
            j += 1
        if (j - i) * STEP > 0.45:
            own, part = m[i:j], x[int(i * STEP * RATE) : int(j * STEP * RATE)]
            vibrato = float(np.nanstd(own) * 100)
            out.append(Take(path, float(np.nanmedian(own)), i * STEP, (j - i) * STEP, vibrato, edge(part)))
        i = j
    return out


def choose(all_takes: list[Take], midi: int) -> list[Take]:
    """The best recordings for a note first: near it, long, neither stiff nor wobbling, neither soft nor at full strength."""

    def cost(t: Take) -> float:
        far = abs(t.midi - midi)
        return (
            far * (1 if far < 3 else 1.6)
            + 2.2 * max(0, 1.8 - t.length)
            + max(0, 25 - t.vibrato) / 12
            + max(0, t.vibrato - 90) / 25
            + max(0, abs(t.edge - EDGE) - 3) / 3
        )

    return sorted(all_takes, key=cost)


# ---- One note --------------------------------------------------------------------------------------


def bend(x: np.ndarray, midi: float, dice: np.random.Generator) -> np.ndarray:
    """At the exact pitch, without drifting, and with VIBRATO: less where there was more, and some where the note was held
    straight, or a melody would change singers at every step."""
    m = pitch(x)
    good = np.isfinite(m)
    good[good] = np.abs(m[good] - np.median(m[good])) < 2.5
    at = np.arange(len(m))
    m = gaussian_filter1d(np.interp(at, at[good], m[good]), 1.2)
    centre = gaussian_filter1d(uniform_filter1d(m, 37, mode="nearest"), 8)
    swing = m - centre
    depth = np.sqrt(np.maximum(0, uniform_filter1d(swing**2, 60, mode="nearest"))) * 100 + 1
    keep = np.minimum(1, VIBRATO / depth)
    turns = np.cumsum(5.3 + gaussian_filter1d(dice.normal(0, 1, len(m)), 40) * 3) * STEP * 2 * np.pi
    missing = np.sqrt(np.maximum(0, VIBRATO**2 - (depth * keep) ** 2))
    more = missing * np.sqrt(2) / 100 * np.sin(turns + dice.uniform(0, 6))
    speed = 2 ** ((midi + swing * keep + more - m) / 12)
    # Read the recording a little faster or slower at every moment.
    fine = resample_poly(x, 4, 1)
    rate = np.interp(np.arange(int(len(x) * 1.2)) / RATE / STEP, at, speed)
    place = np.concatenate([[0], np.cumsum(rate)])
    place = place[place < len(x) - 2] * 4
    return np.interp(place, np.arange(len(fine)), fine).astype("float32")


def even(x: np.ndarray, seconds: float = 0.35) -> np.ndarray:
    """Without growing or fading."""
    slow = np.sqrt(uniform_filter1d(x.astype("float64") ** 2, int(seconds * RATE), mode="nearest")) + 1e-6
    return (x * np.clip(np.median(slow) / slow, 0.35, 3)).astype("float32")


def alike(x: np.ndarray, at: int, first: int, last: int, wide: int) -> tuple[np.ndarray, np.ndarray]:
    """The six places between first and last where the wave goes on most as it does at `at`, and how alike they are."""
    want = x[at - wide : at + wide]
    where = x[first - wide : last + wide]
    dots = fftconvolve(where, want[::-1], "valid")
    power = np.concatenate([[0], np.cumsum(where.astype("float64") ** 2)])
    norm = np.sqrt((power[2 * wide :] - power[: -2 * wide]) * (want.astype("float64") ** 2).sum()) + 1e-9
    score = dots[: len(norm)] / norm
    left, apart, order = score.copy(), int(0.06 * RATE), []
    for _ in range(6):
        k = int(np.argmax(left))
        order.append(k)
        left[max(0, k - apart) : k + apart] = -1
    return np.array(order) + first, score[order]


def join(out: np.ndarray, x: np.ndarray, start: int, fade: int) -> np.ndarray:
    """x from `start` on, after the last of out, over a short moment in which both are the same wave."""
    ramp = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, 2 * fade))
    both = out[-2 * fade :] * (1 - ramp) + x[start - fade : start + fade] * ramp
    return np.concatenate([out[: -2 * fade], both, x[start + fade :]])


def way_back(x: np.ndarray, first: int, last: int, wide: int, dice: np.random.Generator) -> tuple[int, int, float]:
    """Where to leave the recording, where to enter it again, and how alike the two are.
    It leaves from different places, or the ear learns the round."""
    options = []
    for _ in range(5):
        leave = int(dice.integers(int(first + 0.62 * (last - first)), last))
        enter = first + wide
        places, scores = alike(x, leave, enter, max(enter + 1, leave - int(0.17 * RATE)), wide)
        for place, score in zip(places, scores, strict=True):
            worth = score + 0.05 * min(1, (leave - place) / RATE) + dice.uniform(0, 0.02)
            options.append((worth, leave, int(place), score))
    _, leave, place, score = max(options, key=lambda option: option[0])
    return leave, place, score


def hold(x: np.ndarray, dice: np.random.Generator, seconds: float) -> Held:
    """The note for as long as wanted."""
    wide, fade = int(0.05 * RATE), int(0.02 * RATE)
    first, last = int(0.12 * RATE), len(x) - wide - int(0.04 * RATE)
    source = x[: last + fade]
    out, worst = source, 1.0
    while len(out) < seconds * RATE:
        leave, enter, score = way_back(x, first, last, wide, dice)
        worst = min(worst, score)
        # `out` ends as the source does: take it back to where we leave.
        out = join(out[: len(out) - (last - leave)], source, enter, fade)
    end = len(out) - int(0.5 * RATE)
    places, scores = alike(out, end, int(0.7 * RATE), int(2.6 * RATE), wide)
    best = int(np.argmax(scores))
    start, tail = int(places[best]), int(0.45 * RATE)
    out = join(out[: end + fade], out[: start + tail], start, fade)
    # Well inside the part that is the same twice: files shift by a few milliseconds when they are made small.
    loop = Loop((start + tail // 2) / RATE, (end + tail // 2) / RATE)
    return Held(out, loop, min(worst, scores[best]))


def has_breath(x: np.ndarray) -> bool:
    """Whether the singer stops in the middle, or hardly sings."""
    block = RATE // 20
    blocks = np.sqrt((x[: len(x) // block * block].reshape(-1, block) ** 2).mean(1))
    return np.isfinite(pitch(x)).mean() < 0.8 or blocks.min() < 0.12 * np.median(blocks)


def note(job: Job) -> Note:
    """The note from the recording that gives the best one."""
    made: list[tuple[float, Note]] = []
    dice = np.random.default_rng(zlib.crc32(f"{job.singer}{job.midi}".encode()))
    for t in choose(job.takes, job.midi):
        if len(made) == job.tries:
            break
        x = load(t.file)[int((t.start + 0.02) * RATE) : int((t.start + t.length - 0.02) * RATE)]
        shift = job.midi - t.midi
        if abs(shift) > 0.7:
            # Keeping the shape of the mouth, or the singer becomes a child or a giant.
            x = pedalboard.time_stretch(x[None], RATE, pitch_shift_in_semitones=shift, preserve_formants=True, high_quality=True)[
                0
            ]
        if has_breath(x):
            continue
        sound, loop, worst = hold(even(bend(x, job.midi, dice)), dice, job.seconds)
        story = (
            f"{job.midi} from {t.midi:.1f} {t.length:.1f}s vib {t.vibrato:.0f} edge {t.edge:.0f} joins {worst:.2f} {t.file.name}"
        )
        made.append((worst - 0.01 * len(made) - 0.02 * abs(shift), Note(sound, loop, story)))
        if worst > GOOD_JOIN and abs(shift) < 3:
            break
    if not made:
        raise ValueError(f"{job.singer} has no recording for note {job.midi}")
    _, (sound, loop, story) = max(made, key=lambda one: one[0])
    sound = sound * (0.1 / rms(sound[int(0.3 * RATE) :]))
    n = int(0.004 * RATE)
    sound[:n] *= np.linspace(0, 1, n)
    sound[-n:] *= np.linspace(1, 0, n)
    return Note(np.clip(sound, -1, 1), loop, story)


# ---- All the notes of a voice ----------------------------------------------------------------------


def mix(singers: Sequence[dict[int, np.ndarray]], keys: Sequence[int]) -> dict[int, np.ndarray]:
    """All of them, from left to right and never quite together."""
    dice, length, out = np.random.default_rng(7), int((HELD[1] + 0.2) * RATE), {}
    for k in keys:
        if not any(k in own for own in singers):
            continue
        x = np.zeros((length, 2), "float32")
        for i, own in enumerate(singers):
            if k not in own:
                continue
            at = i * 5 % len(singers) / (len(singers) - 1)  # neighbours in the list don't stand together
            angle = (0.12 + 0.76 * at) * np.pi / 2
            late = int(dice.uniform(0, 0.035) * RATE)
            y = resample_poly(own[k], 1000, 1000 + int(dice.integers(-3, 4)))[: length - late]
            x[late : late + len(y)] += y[:, None] * np.array([np.cos(angle), np.sin(angle)]) * dice.uniform(0.75, 1)
        # Alone a singer cuts through; together they blend.
        x = pedalboard.HighShelfFilter(2400, -4.5, 0.6)(x.T, RATE).T
        x *= 0.1 / rms(x[RATE:])
        n = int(0.02 * RATE)
        x[-n:] *= np.linspace(1, 0, n)[:, None]
        out[k] = np.clip(x, -1, 1).astype("float32")
    return out


def filtered(change: np.ndarray, length: int) -> Callable[[np.ndarray], np.ndarray]:
    """Makes the bands of a sound louder or softer, by so many dB."""
    freq = np.fft.rfftfreq(2 * length, 1 / RATE)
    gain = 10 ** (np.interp(np.log(np.maximum(freq, 20)), np.log(MIDDLES), change) / 20)
    return lambda x: np.fft.irfft(np.fft.rfft(x, 2 * length) * gain)[:length]


def steady(x: np.ndarray) -> np.ndarray:
    """What makes a note LOUD to the ear, and its first half second as loud as the rest: most notes are over by then."""
    loud = np.sqrt(uniform_filter1d(heard(x) ** 2, int(0.25 * RATE), mode="nearest")) + 1e-6
    level = np.median(loud[RATE // 2 :])
    early = np.clip(1 - (np.arange(len(x)) / RATE - 0.6) / 0.4, 0, 1)
    return (1 + (np.clip(level / loud, 0.5, 2) - 1) * early) * LOUD / level


def match(notes: dict[int, np.ndarray]) -> dict[int, np.ndarray]:
    """One singer in one mood: the tone of every note goes most of the way to that of its neighbours, and all sound equally
    loud, from their beginning on."""
    keys = np.array(sorted(notes))
    whole = {k: x if x.ndim == 1 else x.sum(1) / np.sqrt(2) for k, x in notes.items()}  # what both ears get
    tone = np.array([bands(whole[k]) for k in keys])
    out = {}
    for own, k in zip(tone, keys.tolist(), strict=True):
        weight = np.exp(-(((keys - k) / 6.0) ** 2) / 2)
        change = np.clip((tone * weight[:, None]).sum(0) / weight.sum() - own, -14, 9)
        change[0] = 0
        tuned = filtered(change, len(whole[k]))
        gain = steady(tuned(whole[k]))
        sides = [tuned(side) * gain for side in np.atleast_2d(notes[k].T)]
        out[k] = np.clip(np.stack(sides, 1).squeeze(), -1, 1).astype("float32")
    return out


def write(path: Path, notes: dict[int, np.ndarray], loops: dict[int, Loop] | None) -> None:
    data = {}
    for midi, x in notes.items():
        file = io.BytesIO()
        with sf.SoundFile(file, "w", RATE, x.ndim, format="MP3", subtype="MPEG_LAYER_III", compression_level=0.6) as mp3:
            mp3.write(x)
        data[midi] = base64.b64encode(file.getvalue()).decode()
    rounds = {"loops": {k: [round(t, 6) for t in loop] for k, loop in loops.items()}} if loops else {"held": HELD}
    path.write_text(json.dumps({**rounds, "notes": data}), encoding="utf-8")
    print(f"{path.stem}: {len(data)} notes, {path.stat().st_size / 1e6:.1f} MB")


def recordings(source: Path, singer: str) -> list[Path]:
    wanted = re.compile(r"(long_(straight|forte|pp|messa)|(scales|arpeggios)_.*(slow_forte|slow_piano|vibrato))_a\.wav$")
    return sorted(p for p in source.rglob("*.wav") if singer in p.parts and wanted.search(p.name))


def listen(pool: ProcessPoolExecutor, source: Path, singers: set[str]) -> dict[str, list[Take]]:
    """What every singer has recorded."""
    files = [(singer, path) for singer in sorted(singers) for path in recordings(source, singer)]
    found: dict[str, list[Take]] = {singer: [] for singer in singers}
    for (singer, _), held in zip(files, pool.map(takes, [path for _, path in files]), strict=True):
        found[singer] += held
    if silent := sorted(singer for singer, own in found.items() if not own):
        raise FileNotFoundError(f"No recordings of {', '.join(silent)} in {source}")
    return found


def make(source: Path, out: Path, names: Sequence[str]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    sections = {name: SECTIONS[name] for name in names}
    with ProcessPoolExecutor() as pool:
        found = listen(pool, source, {singer for section in sections.values() for singer in section.singers})
        jobs: dict[tuple[str, str, int], Job] = {}
        for name, section in sections.items():
            seconds, tries = (LONG, 6) if section.alone else (HELD[1] + 0.8, 2)
            for singer in section.singers:
                for k in section.keys:
                    # A choir doesn't ask its basses for the tenors' highest notes.
                    if section.alone or any(abs(t.midi - k) < 5 for t in found[singer]):
                        jobs[name, singer, k] = Job(found[singer], k, singer, seconds, tries)
        notes = dict(zip(jobs, pool.map(note, jobs.values()), strict=True))
    for name, section in sections.items():
        singers = [{k: notes[name, s, k] for k in section.keys if (name, s, k) in notes} for s in section.singers]
        sounds = [{k: own.sound for k, own in singer.items()} for singer in singers]
        if section.alone:
            print("\n".join(own.story for own in singers[0].values()))
            write(out / f"{name}.json", match(sounds[0]), {k: own.loop for k, own in singers[0].items()})
        else:
            write(out / f"{name}.json", match(mix(sounds, section.keys)), None)


def main() -> None:
    parser = argparse.ArgumentParser(description="Makes the singers for web/public/sounds from VocalSet.")
    parser.add_argument("source", type=Path, help="the folder of VocalSet, with its FULL")
    parser.add_argument("out", type=Path, help="web/public/sounds")
    parser.add_argument("names", nargs="*", metavar="voice", help=f"which to make: {', '.join(SECTIONS)}; all without any")
    args = parser.parse_args()
    if unknown := set(args.names) - set(SECTIONS):
        parser.error(f"there is no {', '.join(sorted(unknown))}: choose from {', '.join(SECTIONS)}")
    if not args.source.is_dir():
        parser.error(f"{args.source} is not a folder")
    make(args.source, args.out, args.names or list(SECTIONS))


if __name__ == "__main__":
    main()
