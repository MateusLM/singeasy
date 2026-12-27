import copy
from dataclasses import dataclass, field

from homr.transformer.vocabulary import EncodedSymbol

import handwriting as hw


def sym(rhythm: str, pitch: str = "_", x: float = 0, lift: str = "_") -> EncodedSymbol:
    s = EncodedSymbol(rhythm, pitch, lift, "_", "_", "upper")
    s.image_coordinates = (x, 0.0)
    return s


def staff(*notes: str, clef: str = "G2", key: int = 0) -> list[EncodedSymbol]:
    """Notes like "C4/4" (pitch / length), "|" for a barline, all 10 apart."""
    out = [sym(f"clef_{clef}"), sym(f"keySignature_{key}")]
    for i, n in enumerate(notes, 1):
        if n == "|":
            out.append(sym("barline", x=10 * i))
        else:
            pitch, length = n.split("/")
            out.append(sym(f"note_{length}", pitch, 10 * i))
    return out


def pitches(symbols: list) -> list[str]:
    return [s.pitch for s in symbols if s.rhythm.startswith("note")]


def lengths(symbols: list) -> list[str]:
    return [s.rhythm[5:] for s in symbols if s.rhythm.startswith("note")]


@dataclass
class Box:
    size: tuple[float, float]


class Note:
    def __init__(self, w: float, h: float):
        self.box = Box((w, h))


@dataclass
class Staff:
    symbols: list = field(default_factory=list)


def test_a_pen_makes_round_heads():
    assert hw.is_handwritten([Staff([Note(0.62, 0.69)] * 40)])
    assert not hw.is_handwritten([Staff([Note(1.2, 0.92)] * 40)])
    assert not hw.is_handwritten([Staff([Note(0.55, 0.41)] * 40)])  # small print
    assert not hw.is_handwritten([Staff([Note(0.62, 0.69)] * 5)])  # too few to tell


def test_the_same_places_in_another_clef():
    assert pitches(hw.in_clef(staff("G2/4", "A3/4", clef="F4"), "G2")) == ["E4", "F5"]


def test_the_key_holds_until_the_barline():
    s = staff("F4/4", "F4/4", "|", "F4/4", "C5/4", "G4/4")
    s[2].lift = "N"
    lifts = [x.lift for x in hw.in_key(s, 3) if x.rhythm.startswith("note")]
    assert lifts == ["N", "N", "#", "#", "#"]


def test_a_clef_that_is_drawn_holds_for_the_other_lines():
    drawn = [staff("E4/4", "G4/4", key=1)] * 5
    # Nothing is drawn on the second line: a bass clef is made up.
    invented = [staff("G2/4", "B2/4", clef="F4")] * 5
    assert hw.find_clefs([[drawn, drawn], [invented, invented]], 5) == [["G2", "G2"], ["G2", "G2"]]


def test_only_the_lower_half_of_the_time_was_read():
    s = staff("C4/4", "C4/4", "|", "C4/2", "|", "C4/4", "C4/4", "|", "C4/2", "|", "C4/4")
    s.insert(2, sym("timeSignature/4"))
    assert hw.find_time([s]) == "timeSignature2/4"


def test_notes_without_a_pitch_go_with_their_chord():
    s = [sym("note_4", "C4"), sym("chord"), sym("note_4"), sym("note_8G", "D4"), sym("note_4"), sym("chord"), sym("note_4", "E4")]
    out = [(x.rhythm, x.pitch) for x in hw.plain(s)]
    assert out == [("note_4", "C4"), ("note_8", "D4"), ("note_4", "E4")]
    two = [sym("note_4", "C4"), sym("chord"), sym("note_4", "E4")]
    assert [x.rhythm for x in hw.plain(two)] == ["note_4", "chord", "note_4"]


def test_a_bar_is_filled_the_way_the_others_sing_it():
    from reader import _write

    right = staff("C4/2", "D4/4", "|", "E4/2.", "|")
    wrong = staff("C4/4", "D4/4", "|", "E4/2.", "|")
    _write([copy.deepcopy(wrong)], [])
    out = hw.in_step([right, wrong], 3.0, 5, False, False)
    assert lengths(out[1]) == ["2", "4", "2."]
    # and that is what is written, not the length from before
    durations = [n.findtext("type") for n in _write([out[1]], []).iter("note")]
    assert durations == ["half", "quarter", "half"]


def test_four_treble_staves_by_hand_are_a_choir():
    import xml.etree.ElementTree as ET

    from reader import Page, Stave, to_musicxml

    line = [Stave(staff("A4/1", "|"), False, 100 * i, 100 * i + 40, 0, (0, 100.0 * i, 500, 100.0 * i + 40)) for i in range(4)]
    x = ET.fromstring(to_musicxml([Page([line], [], "", handwritten=True, unit=10)]))
    assert [p.findtext("part-name") for p in x.iter("score-part")] == ["Soprano", "Alto", "Tenor", "Bass"]
    assert [p.find(".//octave").text for p in x.iter("part")] == ["4", "4", "3", "3"]
