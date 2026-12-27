import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fractions import Fraction

from reread import bars_of, choose, faults


def note(pitch: str, length: int, voice: int = 1, chord: bool = False) -> str:
    return (
        f"<note>{'<chord/>' if chord else ''}<pitch><step>{pitch[0]}</step><octave>{pitch[1]}</octave></pitch>"
        f"<duration>{length}</duration><voice>{voice}</voice></note>"
    )


def bar(*parts: str) -> ET.Element:
    return ET.fromstring(f"<measure>{''.join(parts)}</measure>")


BACK = "<backup><duration>4</duration></backup>"


def test_what_is_impossible_in_a_bar():
    four = Fraction(4)
    assert faults(bar(note("C4", 2), note("D4", 2)), four, 1) == 0
    assert faults(bar(note("C4", 3), note("D4", 2)), four, 1) == 1
    # both singers on one note is a unison; half of it held on by nobody is not
    assert faults(bar(note("F3", 4), BACK, note("F3", 4, 2)), four, 1) == 0
    assert faults(bar(note("C4", 2), note("F3", 1), note("C4", 1, 1, True), note("C4", 1), BACK, note("F3", 4, 2)), four, 1) > 0


@dataclass
class Symbol:
    rhythm: str


def test_the_bar_that_makes_sense_wins():
    def symbols(*lengths: str) -> list[Symbol]:
        return [Symbol(x) for x in " barline ".join(lengths).split()] + [Symbol("barline")]

    def write(staves, _):
        out, measures = ET.Element("s"), bars_of(staves[0])
        part = ET.SubElement(out, "part")
        for i, m in enumerate(measures):
            signs = "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"
            part.append(bar("" if i else signs, *(note("C4", int(s.rhythm[-1])) for s in m if s.rhythm.startswith("note"))))
        return out

    wrong_second, right, wrong_first = (
        symbols("note_4", "note_2 note_4"),
        symbols("note_4", "note_2 note_2"),
        symbols("note_4 note_1", "note_2 note_2"),
    )
    chosen = choose([wrong_second, right, wrong_first], write)
    assert [s.rhythm for s in chosen] == [s.rhythm for s in right]
    # nothing better to be had: the first reading stays
    assert [s.rhythm for s in choose([wrong_second, wrong_second], write)] == [s.rhythm for s in wrong_second]
