"""Joins the pages of a score.

Choir scores hide the staves that are silent: a piano introduction has no choir staves, a page for
the men has no women's staff. Parts are therefore matched by what they look like (a pair of staves or
a single one, and the clef), in order, and a part that a page doesn't show gets rests there.
"""

import copy
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class Kind:
    pair: bool  # two staves, as for a piano
    clef: str


def kind_of(part: ET.Element) -> Kind:
    pair = any(s.text == "2" for s in part.iter("staff"))
    clef = part.find(".//clef")
    sign = "" if clef is None else (clef.findtext("sign") or "") + (clef.findtext("clef-octave-change") or "")
    return Kind(pair, sign)


def match(layout: list[Kind], page: list[Kind]) -> list[int | None]:
    """For each part of the page its place in the layout, keeping the order; None if it is new."""

    def score(a: Kind, b: Kind) -> int:
        if a.pair != b.pair:
            return -1
        return 5 if a.pair or a.clef == b.clef else 2

    rows, cols = len(layout), len(page)
    best = [[0] * (cols + 1) for _ in range(rows + 1)]
    for i in range(rows - 1, -1, -1):
        for j in range(cols - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1])
            if score(layout[i], page[j]) > 0:
                best[i][j] = max(best[i][j], score(layout[i], page[j]) + best[i + 1][j + 1])
    result: list[int | None] = [None] * cols
    i = j = 0
    while i < rows and j < cols:
        s = score(layout[i], page[j])
        if s > 0 and best[i][j] == s + best[i + 1][j + 1]:
            result[j] = i
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return result


def common_layout(pages: list[list[Kind]]) -> tuple[list[Kind], list[list[int]]]:
    """All the parts of the score, and where the parts of each page belong among them."""
    layout = list(max(pages, key=len))
    for page in pages:
        places = match(layout, page)
        for j, place in enumerate(places):
            if place is None:  # a part no earlier page had: put it below the one above it
                at = places[j - 1] + 1 if j else 0  # type: ignore[operator]
                layout.insert(at, page[j])
                places = [p + 1 if p is not None and p >= at else p for p in places]
                places[j] = at
    return layout, [match_exactly(layout, page) for page in pages]


def match_exactly(layout: list[Kind], page: list[Kind]) -> list[int]:
    places = match(layout, page)
    if any(p is None for p in places):  # can't happen with the layout above, but never lose notes
        return list(range(len(page)))
    return places  # type: ignore[return-value]


def _length(measure: ET.Element, divisions: Fraction) -> Fraction:
    at = end = Fraction(0)
    for e in measure:
        d = Fraction(e.findtext("duration") or 0)
        if e.tag == "backup":
            at -= d
        elif e.tag == "forward" or (e.tag == "note" and e.find("chord") is None):
            at += d
        end = max(end, at)
    return end / divisions


def _lengths(part: ET.Element) -> list[Fraction]:
    divisions, out = Fraction(1), []
    for measure in part.findall("measure"):
        divisions = Fraction(measure.findtext("attributes/divisions") or divisions)
        out.append(_length(measure, divisions))
    return out


DIVISIONS = 48


def _rest(length: Fraction, pair: bool) -> ET.Element:
    measure = ET.Element("measure")
    duration = str(int(length * DIVISIONS))
    for staff in (1, 2) if pair else (1,):
        if staff == 2:
            ET.SubElement(ET.SubElement(measure, "backup"), "duration").text = duration
        note = ET.SubElement(measure, "note")
        ET.SubElement(note, "rest", measure="yes")
        ET.SubElement(note, "duration").text = duration
        ET.SubElement(note, "voice").text = "1" if staff == 1 else "5"
        ET.SubElement(note, "staff").text = str(staff)
    return measure


def _attributes(measure: ET.Element) -> ET.Element:
    found = measure.find("attributes")
    if found is None:
        found = ET.Element("attributes")
        measure.insert(0, found)
    return found


def _drop_repeated(part: ET.Element) -> None:
    """Every page starts with its clef, key and time again; keep only the changes."""
    force: dict[tuple[str, str], bytes] = {}
    for measure in part.findall("measure"):
        for attributes in measure.findall("attributes"):
            for tag in ("key", "time", "clef"):
                for e in attributes.findall(tag):
                    where, value = (tag, e.get("number", "1")), ET.tostring(e).strip()
                    if force.get(where) == value:
                        attributes.remove(e)
                    force[where] = value
            if len(attributes) == 0:
                measure.remove(attributes)


def join(pages: list[ET.Element]) -> ET.Element:
    kinds = [[kind_of(p) for p in page.findall("part")] for page in pages]
    layout, places = common_layout(kinds)
    root = ET.Element("score-partwise", version="4.0")
    for tag in ("work", "identification"):
        if (e := pages[0].find(tag)) is not None:
            root.append(copy.deepcopy(e))
    names = ET.SubElement(root, "part-list")
    parts = []
    for i, kind in enumerate(layout):
        name = ET.SubElement(names, "score-part", id=f"P{i + 1}")
        ET.SubElement(name, "part-name").text = "Piano" if kind.pair else "Voice"
        parts.append(ET.SubElement(root, "part", id=f"P{i + 1}"))

    number = 0
    for page, own in zip(pages, places, strict=True):
        shown = dict(zip(own, page.findall("part"), strict=True))
        lengths = [_lengths(p) for p in shown.values()]
        bars = max(map(len, lengths), default=0)
        # The parts of a page should agree; if one was misread, most of them are right.
        agreed = []
        for bar in range(bars):
            here = [x[bar] for x in lengths if bar < len(x)]
            agreed.append(max(set(here), key=here.count) or Fraction(4))
        model = next(iter(shown.values()), None)
        for i, target in enumerate(parts):
            source = shown.get(i)
            measures = [] if source is None else [copy.deepcopy(m) for m in source.findall("measure")]
            for bar in range(len(measures), bars):
                measure = _rest(agreed[bar], layout[i].pair)
                if bar == len(measures) or source is None:
                    attributes = _attributes(measure)
                    ET.SubElement(attributes, "divisions").text = str(DIVISIONS)
                    theirs = [m for m in model.findall("measure")][bar : bar + 1] if model is not None else []
                    for tag in ("key", "time"):
                        for e in theirs[0].findall(f"attributes/{tag}") if theirs else []:
                            attributes.append(copy.deepcopy(e))
                    if bar == 0 and layout[i].pair:
                        ET.SubElement(attributes, "staves").text = "2"
                    if bar == 0 and number == 0:
                        for staff, sign in enumerate("GF" if layout[i].pair else layout[i].clef[:1] or "G", 1):
                            clef = ET.SubElement(attributes, "clef", number=str(staff))
                            ET.SubElement(clef, "sign").text = sign
                            ET.SubElement(clef, "line").text = {"G": "2", "F": "4", "C": "3"}.get(sign, "2")
                            if not layout[i].pair and len(layout[i].clef) > 1:
                                ET.SubElement(clef, "clef-octave-change").text = layout[i].clef[1:]
                measures.append(measure)
            for bar, measure in enumerate(measures):
                measure.set("number", str(number + bar + 1))
                target.append(measure)
        number += bars
    for part in parts:
        _drop_repeated(part)
    return root
