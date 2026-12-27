import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

import pytest

from join import compose, divide, lines_of, read_label, starts_piece


@dataclass
class Text:
    text: str
    left: float
    top: float
    right: float
    bottom: float


@dataclass
class Stave:
    symbols: str  # here simply the finished part
    pair: bool
    top: float
    bottom: float
    left: float = 100


class Finished(str):
    """A part that is already written, for the tests about joining: it has no symbols to look at."""

    def __getitem__(self, _):
        return []


@dataclass
class Page:
    systems: list
    texts: list = field(default_factory=list)


def note(pitch: str, voice: int = 1, staff: int = 1, duration: int = 3) -> str:
    p = "<rest/>" if pitch == "r" else f"<pitch><step>{pitch[0]}</step><octave>{pitch[1]}</octave></pitch>"
    return f"<note>{p}<duration>{duration}</duration><voice>{voice}</voice><staff>{staff}</staff></note>"


BACK = "<backup><duration>3</duration></backup>"


def stave(top: float, clef: str, *bars: str, pair: bool = False) -> Stave:
    sign, _, low = clef.partition("-")
    low = "<clef-octave-change>-1</clef-octave-change>" if low else ""
    signs = (
        f"<attributes><divisions>1</divisions><time><beats>3</beats><beat-type>4</beat-type></time>"
        f'<clef number="1"><sign>{sign}</sign>{low}</clef></attributes>'
    )
    xml = "".join(f"<measure>{'' if i else signs}{b}</measure>" for i, b in enumerate(bars))
    return Stave(Finished(xml), pair, top, top + (120 if pair else 40))


def score(*pages: Page) -> dict[str, list[list[tuple[str, str | None]]]]:
    def write(staves, _):
        return ET.fromstring(f"<s>{''.join(f'<part>{s}</part>' for s in staves)}</s>")

    root = compose(list(pages), write, lambda r: [None])
    names = [p.findtext("part-name") or "" for p in root.iter("score-part")]
    names = [f"{n} {i}" if names.count(n) > 1 else n for i, n in enumerate(names, 1)]
    out = {}
    for name, part in zip(names, root.findall("part"), strict=True):
        out[name] = [
            [
                ((n.findtext("pitch/step") or "") + (n.findtext("pitch/octave") or "") or "r", n.get("time-only"))
                for n in m.findall("note")
            ]
            for m in part.findall("measure")
        ]
    return out


FOUR = [stave(0, "G", note("C5")), stave(100, "G", note("A4")), stave(200, "G-1", note("E4")), stave(300, "F", note("C3"))]
KEYS = note("C4") + BACK + note("C2", 5, 2)


def test_the_staves_of_a_carol_change_from_line_to_line():
    s = score(
        Page([[stave(0, "G", KEYS, pair=True)]]),
        Page([[*FOUR, stave(400, "G", KEYS, pair=True), stave(600, "F", note("C2"))]]),
        Page([[stave(0, "G", note("G4") + BACK + note("E4", 2)), stave(100, "F", note("B3") + BACK + note("G2", 2))]]),
    )
    assert list(s) == ["Soprano", "Alto", "Tenor", "Bass", "Piano", "Pedal"]
    tune = {k: [bar[0][0] for bar in v] for k, v in s.items()}
    assert tune == {
        "Soprano": ["r", "C5", "G4"], "Alto": ["r", "A4", "E4"], "Tenor": ["r", "E4", "B3"], "Bass": ["r", "C3", "G2"],
        "Piano": ["C4", "C4", "r"], "Pedal": ["r", "C2", "r"],
    }  # fmt: skip


def test_verses_go_to_the_singers_named_above_them():
    verse = [stave(100, "G-1", note("F3"))]
    texts = [Text("VERSE 1: SOPRANOS & ALTOS", 110, 40, 300, 55), Text("VERSE 2: TENORS & BASSES", 110, 60, 300, 75)]
    s = score(Page([verse], texts), Page([verse]), Page([FOUR]))
    # women as written, men an octave lower; the next line goes on in the same way
    for name, first in {"Soprano": ("F4", "1"), "Alto": ("F4", "1"), "Tenor": ("F3", "2"), "Bass": ("F3", "2")}.items():
        assert s[name][:2] == [[first], [first]]
        assert s[name][2][0][1] is None


def test_a_line_for_one_voice_is_silent_for_the_others():
    s = score(Page([[stave(100, "G", note("D5"))]], [Text("S", 60, 110, 80, 130)]), Page([FOUR]))
    assert [s[x][0][0][0] for x in ("Soprano", "Alto", "Tenor", "Bass")] == ["D5", "r", "r", "r"]


def test_a_short_score_stays_on_two_staves():
    pair = note("G4") + note("B3", 1, 2).replace("<note>", "<backup><duration>3</duration></backup><note>")
    s = score(Page([[stave(0, "G", pair, pair=True)]]))
    assert {k: v[0][0][0] for k, v in s.items()} == {"Voice 1": "G4", "Voice 2": "B3"}


def test_bars_stay_aligned_when_a_staff_has_one_too_many():
    lower = stave(100, "F", note("C3"), note("D3"), note("E3"))
    s = score(
        Page([[stave(0, "G", note("C5"), note("D5")), lower]]), Page([[stave(0, "G", note("E5")), stave(100, "F", note("F3"))]])
    )
    assert [len(x) for x in s.values()] == [3, 3]
    assert [x[2][0][0] for x in s.values()] == ["E5", "F3"]


def test_dividing_a_staff():
    chord = note("E4") + note("G4").replace("<note>", "<note><chord/>")
    part = ET.fromstring(f"<part><measure>{chord}</measure><measure>{note('F4')}</measure></part>")
    steps = [
        [[n.findtext("pitch/step") for n in m.iter("note")] for m in divide(part, up).iter("measure")] for up in (True, False)
    ]
    assert steps == [[["G"], ["F"]], [["E"], ["F"]]]


@pytest.mark.parametrize(
    ("text", "singers"),
    [
        ("VERSE 1: SOPRANOS & ALTOS", {0, 1}), ("T.", {2}), ("s.", {0}), ("Bajo", {3}), ("Unisono", {0, 1, 2, 3}),
        ("a", None), ("a,", None), ("sing", None), ("bass drum", None), ("Christmas Lullaby", None),
    ],
)  # fmt: skip
def test_labels(text, singers):
    found = read_label(text)
    assert (found.singers if found else None) == singers


def test_where_a_piece_begins():
    @dataclass
    class Symbol:
        rhythm: str

    def page(symbols, *texts):
        return Page([[Stave([Symbol(x) for x in symbols], False, 300, 340)]], list(texts))

    title, number = Text("Veni Emanuel", 300, 20, 600, 65), Text("26(62)", 100, 270, 140, 285)
    assert starts_piece(page(["clef_G2", "keySignature_0", "timeSignature/4"]))
    assert starts_piece(page(["clef_G2", "note_4"], title))
    assert not starts_piece(page(["clef_G2", "note_4"], title, number))
    assert not starts_piece(page(["clef_G2", "note_4"]))


def test_early_music_shows_old_clefs_before_the_first_line():
    @dataclass
    class Symbol:
        rhythm: str

    def stave(top, text):
        return Stave([Symbol(x) for x in text.split()], False, top, top + 40)

    preview = "clef_C3 keySignature_-1 timeSignature2/2 note_1. barline note_4 chord note_4 clef_G2 rest_2 note_4 barline note_1"
    lone = [[stave(100 * i, preview)] for i in range(4)]
    line = [stave(600 + 100 * i, "clef_G2_8vb keySignature_-2 note_1 barline note_1") for i in range(4)]
    names = [Text(x, 20, 100 * i + 10, 80, 100 * i + 30) for i, x in enumerate(("Cantus", "Altus", "Tenor", "Bassus"))]
    first, second = lines_of(Page([*lone, line], names))
    assert len(first) == len(second) == 4
    # the music itself, with the signs of the line below
    assert [x.rhythm for x in first[0].symbols] == [
        "clef_G2_8vb", "keySignature_-2", "timeSignature2/2", "rest_2", "note_4", "barline", "note_1",
    ]  # fmt: skip
    # an upbeat followed by a chord is ordinary music
    upbeat = "clef_G2 timeSignature4/4 note_4 barline note_4 chord note_4 note_4 note_2 barline"
    plain = [stave(100 * i, upbeat) for i in range(4)]
    assert lines_of(Page([plain, line]))[0] == plain
