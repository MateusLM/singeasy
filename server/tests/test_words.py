import xml.etree.ElementTree as ET

from words import Word, put, rows_below, syllables


def words(line: str, y: float, step: float = 100) -> list[Word]:
    """Each word centred over a multiple of step."""
    out = []
    for i, w in enumerate(line.split()):
        if w != ".":
            out.append(Word(w, i * step - 6 * len(w), y, i * step + 6 * len(w), y + 20))
    return out


def part(*notes: tuple) -> ET.Element:
    out = ET.Element("part")
    measure = ET.SubElement(out, "measure")
    for x, more in notes:
        note = ET.fromstring(f"<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration>{more}</note>")
        note.append(ET.Comment(f" imgpos: {x}, 50 "))
        measure.append(note)
    return out


def sung(p: ET.Element, verse: int = 1) -> list[str]:
    return [next((x.findtext("text") for x in n.findall("lyric") if x.get("number") == str(verse)), "") for n in p.iter("note")]


def test_syllables():
    found = syllables(
        [
            Word("1.", 0, 0, 10, 9),
            Word("Não", 20, 0, 50, 9),
            Word("di", 60, 0, 80, 9),
            Word("-", 90, 0, 95, 9),
            Word("reis,", 100, 0, 150, 9),
            Word("___", 160, 0, 300, 9),
        ]
    )
    assert [(s.text, s.joined, s.joins) for s in found] == [("Não", False, False), ("di", False, True), ("reis,", True, False)]
    assert [s.text for s in syllables([Word("a-gi-mus", 0, 0, 80, 9), Word("mam_a", 90, 0, 150, 9)])] == [
        "a",
        "gi",
        "mus",
        "mam\u203fa",
    ]


def test_capitals_inside_a_word_are_misread():
    row = syllables([Word("nos-SO", 0, 0, 60, 9), Word("cO", 80, 0, 90, 9), Word("SAL-VA-ÇÃO", 100, 0, 200, 9)])
    assert [s.text for s in row] == ["nos", "so", "co", "SAL", "VA", "ÇÃO"]


def test_verses_stop_where_something_else_begins():
    page = words("Clear in the", 160) + words("mf", 160, 1) + words("Where are his", 195) + words("Printed in Britain", 400)
    assert [[s.text for s in r] for r in rows_below(page, 140, 900, -50, 10)] == [["Clear", "in", "the"], ["Where", "are", "his"]]


def test_each_syllable_goes_to_its_note_and_slurs_hold():
    slur = "<notations><slur type='{}' number='1'/></notations>"
    p = part((8, ""), (95, slur.format("start")), (150, slur.format("stop")), (204, ""), (290, ""))
    assert put(p, [syllables(words("An- gels are sing-", 0))], 10) == 4
    assert sung(p) == ["An", "gels", "", "are", "sing"]
    assert [x.findtext("syllabic") for x in p.iter("lyric")] == ["begin", "end", "single", "begin"]


def test_a_psalm_puts_many_words_on_one_note():
    p = part((60, "<type>whole</type>"), (400, ""), (500, ""))
    row = syllables(
        [*words("Cantai ao Senhor um cân- ti- co", 0, 60)[:5], Word("ti-", 385, 0, 415, 20), Word("co", 490, 0, 510, 20)]
    )
    put(p, [row], 10)
    assert " ".join(sung(p)).split() == ["Cantai", "ao", "Senhor", "um", "cân", "ti", "co"]
    assert sung(p)[1:] == ["ti", "co"]


def test_words_that_do_not_fit_are_left_out():
    p = part((100, ""), (300, ""))
    assert put(p, [syllables(words("Na- tum vi- de- te re- gem", 0, 60))], 10) == 0
    assert sung(p) == ["", ""]
