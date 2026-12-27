import numpy as np
import pytest
import soundfile as sf

import soloists as s


def voice(midi: float, seconds: float, bright: float = 0.3, drift: float = 0.0) -> np.ndarray:
    """Something like a singer: overtones, vibrato and, if wanted, a pitch that sinks."""
    t = np.arange(int(seconds * s.RATE)) / s.RATE
    semitones = midi + drift * t / seconds + 0.3 * np.sin(2 * np.pi * 5.5 * t)
    phase = 2 * np.pi * np.cumsum(440 * 2 ** ((semitones - 69) / 12)) / s.RATE
    return sum(bright**h * np.sin((h + 1) * phase) for h in range(12)).astype("float32") * 0.2


def level(x: np.ndarray) -> float:
    return 20 * np.log10(s.rms(s.heard(x)))


def test_bend_brings_a_note_to_its_pitch():
    m = s.pitch(s.bend(voice(60.4, 2, drift=-0.5), 60, np.random.default_rng(1)))[30:-30]
    assert np.nanmean(m) == pytest.approx(60, abs=0.03)
    assert np.nanmean(m[:80]) == pytest.approx(np.nanmean(m[-80:]), abs=0.1)
    assert 100 * np.nanstd(m) == pytest.approx(s.VIBRATO, abs=6)


def test_a_held_note_goes_round_without_a_seam():
    x = s.bend(voice(60, 1.2), 60, np.random.default_rng(1))
    sound, loop, worst = s.hold(x, np.random.default_rng(2), 5)
    assert len(sound) >= 4.5 * s.RATE and worst > 0.9
    start, end, wide = round(loop.start * s.RATE), round(loop.end * s.RATE), s.RATE // 10
    assert end - start > s.RATE
    np.testing.assert_allclose(sound[start - wide : start + wide], sound[end - wide : end + wide], atol=1e-6)


def test_loud_and_soft_singing_sound_alike_afterwards():
    notes = {60: voice(60, 3, 0.2), 62: voice(62, 3, 0.75) * 2, 64: voice(64, 3, 0.2) * 0.5}
    out = s.match(notes)
    levels = [level(x[s.RATE :]) for x in out.values()]
    assert max(levels) - min(levels) < 0.5
    before, after = ([s.edge(x) for x in d.values()] for d in (notes, out))
    assert max(after) - min(after) < 0.6 * (max(before) - min(before))


def test_match_keeps_left_and_right_apart():
    x = voice(60, 3)
    out = s.match({60: np.stack([x, 0.5 * x], 1), 62: np.stack([x, 0.5 * x], 1)})[60]
    assert out.shape == (len(x), 2)
    assert s.rms(out[:, 0]) == pytest.approx(2 * s.rms(out[:, 1]), rel=0.01)


def test_takes_finds_the_held_notes(tmp_path):
    silence = np.zeros(s.RATE // 2, "float32")
    path = tmp_path / "scale.wav"
    sf.write(path, np.concatenate([silence, voice(60, 1), silence, voice(64, 1), silence]), s.RATE)
    assert [round(t.midi) for t in s.takes(path)] == [60, 64]


def test_a_singer_is_not_taken_for_another(tmp_path):
    for singer in ("male2", "female2"):
        (tmp_path / singer).mkdir()
        (tmp_path / singer / f"{singer}_long_forte_a.wav").touch()
    assert [p.parent.name for p in s.recordings(tmp_path, "male2")] == ["male2"]


def test_other_rates_are_refused(tmp_path):
    sf.write(tmp_path / "x.wav", np.zeros(100), 48000)
    with pytest.raises(ValueError, match="48000"):
        s.load(tmp_path / "x.wav")
