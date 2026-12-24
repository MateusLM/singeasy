import xml.etree.ElementTree as ET

from join import Kind, common_layout, join

VOICE, MEN, TENOR, PIANO = Kind(False, "G"), Kind(False, "F"), Kind(False, "G-1"), Kind(True, "G")


def part(name: str, clef: str, pitch: str, pair: bool = False, bars: int = 2) -> str:
    def note(p: str, staff: int) -> str:
        return (
            f"<note><pitch><step>{p}</step><octave>4</octave></pitch><duration>3</duration>"
            f"<voice>{staff}</voice><staff>{staff}</staff></note>"
        )

    out = ""
    for bar in range(bars):
        signs = (
            f"<attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>3</beats>"
            f'<beat-type>4</beat-type></time><clef number="1"><sign>{clef}</sign></clef></attributes>'
        )
        second = "<backup><duration>3</duration></backup>" + note(pitch, 2) if pair else ""
        out += f'<measure number="{bar + 1}">{"" if bar else signs}{note(pitch, 1)}{second}</measure>'
    return f'<part id="{name}">{out}</part>'


def page(*parts: str) -> ET.Element:
    return ET.fromstring(f"<score-partwise>{''.join(parts)}</score-partwise>")


def test_layout_finds_hidden_staves():
    layout, places = common_layout([[PIANO], [VOICE, MEN, PIANO], [MEN, PIANO], [VOICE, PIANO]])
    assert layout == [VOICE, MEN, PIANO]
    assert places == [[2], [0, 1, 2], [1, 2], [0, 2]]


def test_layout_grows_when_no_page_shows_everything():
    layout, places = common_layout([[VOICE, PIANO], [VOICE, VOICE, MEN], [PIANO]])
    assert layout == [VOICE, PIANO, VOICE, MEN] or layout == [VOICE, VOICE, MEN, PIANO]
    for kinds, own in zip([[VOICE, PIANO], [VOICE, VOICE, MEN], [PIANO]], places, strict=True):
        assert own == sorted(own) and [layout[i] for i in own] == kinds


def test_tenor_clef_goes_to_the_tenor():
    assert common_layout([[VOICE, VOICE, TENOR, MEN], [TENOR, MEN]])[1][1] == [2, 3]


def test_join_fills_silent_parts_and_keeps_bars_aligned():
    root = join([page(part("P1", "G", "C", pair=True)), page(part("P1", "G", "E"), part("P2", "F", "A"), part("P3", "G", "C", True))])
    parts = root.findall("part")
    assert [len(p.findall("measure")) for p in parts] == [4, 4, 4]
    assert [[m.find("note/pitch/step") is not None for m in p.findall("measure")] for p in parts] == [
        [False, False, True, True], [False, False, True, True], [True] * 4,
    ]
    # rests last as long as the bars they stand for
    first = parts[0].find("measure")
    assert int(first.findtext("note/duration")) == 3 * int(first.findtext("attributes/divisions"))
    # the repeated clef, key and time of the second page are gone from the piano, not the changes of divisions
    assert parts[2].findall("measure")[2].find("attributes/clef") is None
    assert [m.get("number") for m in parts[1].findall("measure")] == ["1", "2", "3", "4"]
