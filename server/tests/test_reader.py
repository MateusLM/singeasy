import xml.etree.ElementTree as ET

import pytest

from reader import Page, Stave, Text, tempo_of, title_of


@pytest.mark.parametrize(
    ("text", "time", "quarters"),
    [
        ("Andante legato ( = 84)", (3, 4), 84), ("Embalando . = 48", (9, 8), 72), ("Dolce ( = 108)", (6, 8), 54),
        ("Andante lento(= 69-72)", (4, 4), 69), ("1592", (4, 4), None), ("Alla breve = 60", (2, 2), 120),
        ("Allegro ma non troppo", (4, 4), 116), ("Andante", (3, 4), 76),
    ],
)  # fmt: skip
def test_tempo(text, time, quarters):
    page = Page([[Stave([], False, 300, 340, 100)]], [Text(text, 100, 250, 200, 270)], "")
    root = ET.fromstring("<s><time><beats>{}</beats><beat-type>{}</beat-type></time></s>".format(*time))
    assert tempo_of(page, root) == quarters


def test_titles():
    assert [title_of(Page([], [], t)) for t in ("Santo", '"Jingle Bells"', "f dolce", "mf", "13(49)", "cresc.")] == [
        "Santo", "Jingle Bells", "", "", "", "",
    ]  # fmt: skip
