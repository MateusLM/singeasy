"""Makes web/public/sounds from the recordings of the Sonatina Symphonic Orchestra.

    python tools/sounds.py <folder with the recordings> web/public/sounds

Needs numpy, soundfile, pedalboard and scipy. Every sound becomes one file: a note every few semitones,
evened out in loudness, long enough to be held for ever by blending its middle into itself (the player does that).
"""

import base64
import io
import json
import re
import sys
from pathlib import Path

import numpy as np
import pedalboard
import soundfile as sf
from scipy.ndimage import uniform_filter1d
from scipy.signal import resample

RATE = 44100
STEPS = {"c": 0, "c#": 1, "d": 2, "d#": 3, "e": 4, "f": 5, "f#": 6, "g": 7, "g#": 8, "a": 9, "a#": 10, "b": 11}


def load(path: Path) -> np.ndarray:
    x, rate = sf.read(path, always_2d=True, dtype="float32")
    assert rate == RATE, path
    return np.repeat(x, 2, 1) if x.shape[1] == 1 else x


def named(folder: Path, pattern: str, shift: int = 0) -> dict[int, np.ndarray]:
    """The recordings by the note they sound."""
    out = {}
    for f in sorted(folder.glob(pattern)):
        if m := re.search(r"-([a-g]#?)(\d)\.", f.name):
            out[STEPS[m[1]] + 12 * (int(m[2]) + 1) + shift] = load(f)
        elif m := re.match(r"(\d{3})-", f.name):
            out[int(m[1]) + shift] = load(f)
    return out


def loud(x: np.ndarray) -> float:
    return float(np.sqrt((x**2).mean()) + 1e-9)


def move(x: np.ndarray, semitones: float, voice: bool) -> np.ndarray:
    if not semitones:
        return x
    # Keeping the formants is what makes a low alto an alto, and not a slowed down soprano.
    y = pedalboard.time_stretch(x.T, RATE, pitch_shift_in_semitones=semitones, preserve_formants=voice, high_quality=True)
    return y.T.astype("float32")


def cents_off(x: np.ndarray, midi: float) -> float:
    """How far a held note is from its pitch, judged by all its harmonics together."""
    y = x[int(0.8 * RATE) : int(5.5 * RATE)].mean(1)
    size = 1 << 20
    spectrum = np.sqrt(np.abs(np.fft.rfft(y * np.hanning(len(y)), size)))
    # Many singers make a hill, not a peak: look at it a little blurred.
    spectrum = uniform_filter1d(spectrum, 25)
    offsets = np.arange(-70, 70.5, 1.0)
    f0 = 440 * 2 ** ((midi - 69 + offsets / 100) / 12)
    score = sum(spectrum[np.clip((h * f0 * size / RATE).round().astype(int), 0, len(spectrum) - 1)] / h**0.5 for h in range(1, 9))
    return float(offsets[np.argmax(score)])


def tune(x: np.ndarray, midi: float) -> np.ndarray:
    for _ in range(2):
        off = cents_off(x, midi)
        if abs(off) < 2:
            break
        x = resample(x, int(len(x) * 2 ** (off / 1200))).astype("float32")
    return x


def finish(x: np.ndarray, seconds: float, held: tuple[float, float] | None) -> np.ndarray:
    m = np.abs(x).max(1)
    x = x[max(0, int(np.argmax(m > 0.03 * m.max())) - int(0.004 * RATE)) :][: int(seconds * RATE)].copy()
    if held:
        # The same loudness all through the part that is repeated, or it would pulse.
        a = int(held[0] * 0.6 * RATE)
        slow = np.sqrt(uniform_filter1d((x**2).mean(1), int(0.5 * RATE), mode="nearest")) + 1e-6
        want = np.median(slow[a : int(held[1] * RATE)])
        gain = np.clip(want / slow, 0.4, 2.5)
        blend = np.clip((np.arange(len(x)) - a * 0.5) / (a * 0.5), 0, 1)
        x *= (1 + (gain - 1) * blend)[:, None].astype("float32")
        x *= 0.1 / loud(x[a : int(held[1] * RATE)])
    else:
        x *= 0.1 / loud(x[: RATE // 2])
    n = min(int(0.02 * RATE), len(x))
    x[-n:] *= np.linspace(1, 0, n)[:, None]
    return np.clip(x, -1, 1)


def write(out: Path, name: str, notes: dict[int, np.ndarray], seconds: float, held: tuple[float, float] | None) -> None:
    data, before, after = {}, [], []
    for midi, x in sorted(notes.items()):
        if held and name != "pedal":  # whose pipes sound an octave lower as well
            before.append(cents_off(x, midi))
            x = tune(x, midi)
            after.append(cents_off(x, midi))
        f = io.BytesIO()
        with sf.SoundFile(f, "w", RATE, 2, format="MP3", subtype="MPEG_LAYER_III", compression_level=0.62) as s:
            s.write(finish(x, seconds, held))
        data[midi] = base64.b64encode(f.getvalue()).decode()
    (out / f"{name}.json").write_text(json.dumps({"held": held, "notes": data}))
    if before:
        print(f"{name}: off by {np.round(before).astype(int).tolist()} cents, now {np.round(after).astype(int).tolist()}")
    print(f"{name}: {len(data)} notes {min(data)}-{max(data)}, {(out / f'{name}.json').stat().st_size / 1e6:.1f} MB")


def near(have: dict[int, np.ndarray], midi: int, voice: bool, spare: int = 0) -> np.ndarray:
    keys = sorted(have, key=lambda k: abs(k - midi))
    # Neighbouring notes shouldn't all come from one recording.
    k = keys[min(spare, len(keys) - 1)] if abs(keys[0] - midi) > 1 else keys[0]
    return move(have[k], midi - k, voice)


def together(*stops: tuple[dict[int, np.ndarray], int, float]) -> dict[int, np.ndarray]:
    """Organ stops pulled at the same time: recordings, how much higher they sound, how loud."""
    first = stops[0][0]
    out = {}
    for key in first:
        parts = []
        for have, up, level in stops:
            k = min(have, key=lambda k: abs(k - key))
            if abs(k - key) <= 2:
                parts.append((move(have[k], key - k, False), level))
        n = min(len(p) for p, _ in parts)
        out[key] = sum(p[:n] / loud(p[RATE : 3 * RATE]) * level for p, level in parts)
    return out


def main(source: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    held = (2.2, 5.9)
    women, men = named(source / "Chorus", "chorus-female-*"), named(source / "Chorus", "chorus-male-*")
    write(out, "women", {m: near(women, m, True, i % 3) for i, m in enumerate([53, 55, 57, 59, 61, 63, 65, *range(67, 85, 2), 84])}, 6.1, held)
    write(out, "men", {m: near(men, m, True, i % 3) for i, m in enumerate([39, 41, *range(43, 67, 2), 68, 70])}, 6.1, held)
    stop = lambda name: named(source / name, "*.flac")  # noqa: E731
    diapason, stopped, principal, fifteenth = map(
        stop, ("Organ_great-opendiapason8ft", "Organ_great-stoppeddiapason8ft", "Organ_great-principal4ft", "Organ_great-fifteenth2ft")
    )
    write(out, "organ", together((diapason, 0, 0.7), (stopped, 0, 0.8), (principal, 12, 0.4), (fifteenth, 24, 0.12)), 5.0, (1.6, 4.8))
    bourdon = {k: v for k, v in stop("Organ_pedal-bourdon16ft").items() if k < 58}
    write(out, "pedal", together((bourdon, -12, 0.8), (diapason, 0, 0.35), (stopped, 0, 0.5)), 5.0, (1.6, 4.8))
    violins, cellos = named(source / "1st_Violins", "*-sus-*"), named(source / "Celli", "*-sus-*")
    # One violin recording is named an octave lower than it sounds.
    violins = {k: v for k, v in violins.items() if k > 57}
    write(out, "strings", {**{k: v for k, v in cellos.items() if k < 58}, **violins}, 3.1, (1.0, 2.9))
    write(out, "flute", named(source / "Flutes", "flutes-sus-*", 12), 3.6, (1.0, 3.0))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
