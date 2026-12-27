"""Puts the lines of a score together, one part per singer.

In choir scores the staves change from line to line: a verse on one staff, the refrain on four, the
next verse on two, with or without the organ and its pedals. Every line is therefore looked at on its
own, and its staves are given to the singers by the printed labels ("SOPRANOS & ALTOS", "T."), or
else by the number of staves and their clefs. Whoever a line doesn't show gets rests.
"""

import copy
import itertools
import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from fractions import Fraction

from words import put, rows_below

SATB = ["Soprano", "Alto", "Tenor", "Bass"]
WORDS = {
    0: r"sop\w*|cantus|canto|tiples?",
    1: r"alt(?:o|os|us|i)?|contralt\w*",
    2: r"ten(?:or\w*)?",
    3: r"bas(?:s|se|ses|si|so|sus|ses|sses)?|ba[ij]x?\w*",
}
FILLING = r"(?:verse|vers|v|estrofe|verso|chorus|choir|coro|unis\w*|all|tutti|todos|and|und|et|e|y|i|ii|only|solo)"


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


# ---- Labels --------------------------------------------------------------------------------------


@dataclass
class Label:
    singers: set[int] = field(default_factory=set)  # places in SATB
    verses: dict[int, set[int]] = field(default_factory=dict)  # singer -> verses, if it says so
    keyboard: str = ""

    def add(self, other: "Label") -> None:
        self.singers |= other.singers
        for singer, verses in other.verses.items():
            self.verses.setdefault(singer, set()).update(verses)
        self.keyboard = self.keyboard or other.keyboard


def read_label(text: str) -> Label | None:
    """What a printed text says about who sings; None when it is something else, such as the words sung."""
    plain = text.strip().lower()
    label = Label()
    if re.fullmatch(r"(?:org(?:an|el|ao|\u00e3o|ano|\u00f3rgano)?|\u00f3rg\w*)\W*", plain):
        label.keyboard = "Organ"
        return label
    if re.fullmatch(r"(?:piano|pianoforte|pno|klavier)\W*(?:\(.*)?", plain):
        label.keyboard = "Piano"
        return label
    # A small "a" is far more often a word that is sung.
    if letters := re.fullmatch(r"([SATB])\W*(?:([SATB])\W*)?|([satb])\.", text.strip()):
        label.singers = {"satb".index(x.lower()) for x in letters.groups() if x}
        return label
    rest = plain
    for singer, word in WORDS.items():
        rest, n = re.subn(rf"\b(?:{word})\b", " ", rest)
        if n:
            label.singers.add(singer)
    if re.search(r"\b(?:unis\w*|tutti|todos|all)\b", plain) and not label.singers:
        label.singers = {0, 1, 2, 3}
    if not label.singers or re.sub(rf"\b{FILLING}\b|[\W\d_]|\bv\d", " ", rest).strip():
        return None
    if verse := re.search(r"\b(?:verse|vers|v|estrofe|verso)\W*(\d)", plain):
        label.verses = {singer: {int(verse[1])} for singer in label.singers}
    return label


def label_of(stave, above, texts) -> Label:
    """The labels to the left of a staff, or printed right above it."""
    unit = (stave.bottom - stave.top) / (12 if stave.pair else 4)
    label = Label()
    for t in texts:
        found = read_label(t.text)
        if found is None:
            continue
        middle = (t.top + t.bottom) / 2
        beside = t.right <= stave.left and stave.top - 2 * unit <= middle <= stave.bottom + 2 * unit
        ceiling = max(stave.top - 11 * unit, above)
        over = len(t.text.strip()) > 2 and ceiling <= middle <= stave.top and t.left >= stave.left - unit
        if beside or over:
            label.add(found)
    return label


# ---- Measures ------------------------------------------------------------------------------------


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
    ET.SubElement(ET.SubElement(measure, "attributes"), "divisions").text = str(DIVISIONS)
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


def split_pair(part: ET.Element) -> list[ET.Element]:
    """The two staves of a closed score that was taken for a piano, each as its own part."""
    out = []
    for number in ("1", "2"):
        single = ET.Element("part")
        for measure in part.findall("measure"):
            single.append(_pick(measure, lambda n, _, number=number: (n.findtext("staff") or "1") == number, number))
        out.append(single)
    return out


def _pick(measure: ET.Element, wanted: Callable[[ET.Element, Fraction], bool], staff: str = "") -> ET.Element:
    """A copy of the measure with only some of its notes, all of them at their own time."""
    out = ET.Element("measure", measure.attrib)
    cursor = at = onset = Fraction(0)
    last: tuple[Fraction, str] | None = None

    def go(to: Fraction) -> None:
        nonlocal cursor
        if to != cursor:
            step = ET.SubElement(out, "forward" if to > cursor else "backup")
            ET.SubElement(step, "duration").text = str(abs(to - cursor))
            cursor = to

    end = Fraction(0)
    for e in measure:
        duration = Fraction(e.findtext("duration") or 0)
        if e.tag == "backup":
            at -= duration
        elif e.tag == "forward":
            at += duration
        elif e.tag == "note":
            chord = e.find("chord") is not None
            if not chord:
                onset = at
                at += duration
            if wanted(e, onset):
                note = copy.deepcopy(e)
                together = last == (onset, e.findtext("duration") or "")
                for old in note.findall("chord"):
                    note.remove(old)
                if chord and together:
                    note.insert(0, ET.Element("chord"))
                else:
                    go(onset)
                    cursor += duration
                if staff:
                    for s in note.findall("staff"):
                        s.text = "1"
                out.append(note)
                last = (onset, e.findtext("duration") or "")
        elif e.tag == "attributes":
            kept = copy.deepcopy(e)
            for tag in ("clef", "staves"):
                for x in kept.findall(tag) if staff else []:
                    if tag == "staves" or x.get("number", "1") != staff:
                        kept.remove(x)
                    else:
                        x.set("number", "1")
            if len(kept):
                go(at)
                out.append(kept)
        elif not (staff and e.findtext("staff") and e.findtext("staff") != staff):
            if e.tag != "barline":
                go(at)
            out.append(copy.deepcopy(e))
        end = max(end, at)
    if cursor < end:
        # before a closing barline
        closing = [b for b in out.findall("barline") if b.get("location", "right") == "right"]
        for b in closing:
            out.remove(b)
        go(end)
        out.extend(closing)
    return out


def _pitch(note: ET.Element) -> int:
    step = "C D EF G A B".index(note.findtext("pitch/step") or "C")
    return 12 * int(note.findtext("pitch/octave") or 4) + step + int(float(note.findtext("pitch/alter") or 0))


def divide(part: ET.Element, upper: bool) -> ET.Element:
    """One of the two voices on a shared staff. Both sing a lone note; a chord is divided."""
    out = ET.Element("part")
    for measure in part.findall("measure"):
        notes, at, onset = [], Fraction(0), Fraction(0)
        for e in measure:
            duration = Fraction(e.findtext("duration") or 0)
            if e.tag == "backup":
                at -= duration
            elif e.tag == "forward":
                at += duration
            elif e.tag == "note":
                if e.find("chord") is None:
                    onset = at
                    at += duration
                notes.append((e, onset, onset + duration, e.findtext("voice") or "1"))
        voices = sorted({v for *_, v in notes}, key=int)
        means = [[_pitch(n) for n, *_, w in notes if w == v and n.find("pitch") is not None] for v in voices]
        if len(voices) == 2 and all(means) and sum(means[1]) / len(means[1]) > sum(means[0]) / len(means[0]) + 2:
            voices.reverse()

        def mine(e: ET.Element, at: Fraction, notes=notes, voices=voices) -> bool:
            voice = e.findtext("voice") or "1"
            if any(v != voice and start <= at < end for _, start, end, v in notes):
                return (voices.index(voice) == 0) == upper
            chord = [n for n, start, _, v in notes if v == voice and start == at and n.find("pitch") is not None]
            if e.find("pitch") is None or len(chord) < 2:
                return True
            return (_pitch(e) == max(map(_pitch, chord))) == upper

        picked = _pick(measure, mine)
        # The words are written once for both voices.
        words = {}
        for e, start, _, _ in notes:
            if (found := e.findall("lyric")) and start not in words:
                words[start] = found
        at = onset = Fraction(0)
        done = set()
        for e in picked:
            duration = Fraction(e.findtext("duration") or 0)
            if e.tag == "backup":
                at -= duration
            elif e.tag == "forward":
                at += duration
            elif e.tag == "note":
                if e.find("chord") is None:
                    onset = at
                    at += duration
                if e.find("lyric") is None and onset in words and onset not in done and e.find("pitch") is not None:
                    e.extend(copy.deepcopy(words[onset]))
                done.add(onset)
        for note in picked.findall("note"):
            for tag in ("stem", "beam"):
                for x in note.findall(tag):
                    note.remove(x)
            if (voice := note.find("voice")) is not None:
                voice.text = "1"
        out.append(picked)
    return out


def _octave(part: ET.Element, singer: int) -> None:
    """A tune in unison: women sing it as written in the treble clef, men an octave lower."""
    for clef in part.iter("clef"):
        if clef.findtext("sign") != "G":
            return
        low = clef.find("clef-octave-change")
        if singer < 2 and low is not None:
            clef.remove(low)
            shift = 1
        elif singer >= 2 and low is None:
            ET.SubElement(clef, "clef-octave-change").text = "-1"
            shift = -1
        else:
            return
        for octave in part.iter("octave"):
            octave.text = str(int(octave.text or 4) + shift)
        return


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


# ---- Lines ---------------------------------------------------------------------------------------


@dataclass
class Line:
    voices: list[ET.Element]
    labels: list[Label]
    keys: ET.Element | None = None
    pedal: ET.Element | None = None
    keyboard: str = ""


def _sort_staves(staves, texts, accompanied: bool) -> tuple[list[int], int | None, int | None, list[Label]]:
    """Which staves are sung, which are the keyboard's and which its pedals'."""
    labels = []
    for i, stave in enumerate(staves):
        labels.append(label_of(stave, staves[i - 1].bottom if i else 0, texts))
    pairs = [i for i, s in enumerate(staves) if s.pair]
    if len(pairs) != 1 or pairs[0] < 2:  # under two sung staves or more it can only be the keyboard
        pairs = [i for i in pairs if not labels[i].singers]
    named = [i for i in pairs if labels[i].keyboard]
    keys = named[-1] if named else pairs[-1] if pairs and accompanied else None
    pedal = keys + 1 if keys is not None and keys + 2 == len(staves) and not labels[keys + 1].singers else None
    voices = [i for i in range(len(staves)) if i not in (keys, pedal)]
    return voices, keys, pedal, labels


def _give(count: int, labels: list[Label], kinds: list[Kind], full: list[Kind], choir: bool) -> list[list[int]]:
    """For each sung staff of a line the parts that sing it."""
    if count == len(full):
        return [[i] for i in range(count)]
    if choir:
        if all(x.singers for x in labels):
            return [sorted(x.singers) for x in labels]
        men = [k.clef.startswith("F") for k in kinds]
        if count == 1:
            return [[2, 3] if men[0] else [0, 1]]
        if count == 2:
            return [[0, 1], [2, 3]] if men[1] else [[0], [1]]
        if count == 3:
            return [[0, 1], [2], [3]] if men[1] or kinds[1].clef == "G-1" else [[0], [1], [2, 3]]
    places = match(full, kinds)
    free = [i for i in range(len(full)) if i not in places]
    return [[p] if p is not None else [free.pop(0)] if free else [len(full) - 1] for p in places]


def _unit(stave) -> float:
    return (stave.bottom - stave.top) / (12 if stave.pair else 4)


def _join_lone(systems: list, texts: list) -> list:
    """Puts the first line together when its voices were taken for lines of their own, as happens when
    something is printed before it. Another line shows how many voices there are."""
    fuller = [s for s in systems if len(s) > 1]
    if not fuller:
        return systems
    size = Counter(map(len, fuller)).most_common(1)[0][0]
    inside = sorted((b.top - a.bottom) / _unit(a) for s in fuller if len(s) == size for a, b in itertools.pairwise(s))
    usual = inside[len(inside) // 2]
    out, i = [], 0
    while i < len(systems):
        run = systems[i : i + size]
        lone = len(run) == size and all(len(s) == 1 and not s[0].pair for s in run)
        if lone and (i + size == len(systems) or len(systems[i + size]) > 1):
            staves = [s[0] for s in run]
            singers = [min(label_of(s, 0, texts).singers, default=-1) for s in staves]
            named = singers[0] >= 0 and all(a < b for a, b in itertools.pairwise(singers))
            near = all((b.top - a.bottom) / _unit(a) < 1.2 * usual for a, b in itertools.pairwise(staves))
            if named or near:
                out.append(staves)
                i += size
                continue
        out.append(systems[i])
        i += 1
    return out


SIGNS = ("clef", "keySignature", "timeSignature", "barline", "repeatStart")


def after_preview(symbols: list) -> int:
    """Editions of early music first show the original clef with a note, then the range of the voice as
    two notes one above the other, and only then the music. Where the music begins, or 0."""
    rhythms = [s.rhythm for s in symbols[:20]]
    bar = next((i for i, r in enumerate(rhythms) if r.startswith(("barline", "repeatStart"))), None)
    if bar is None or not 1 <= sum(r.startswith("note") for r in rhythms[:bar]) <= 2:
        return 0
    i = bar
    while i < len(rhythms) and rhythms[i].startswith(SIGNS):
        i += 1
    span = rhythms[i : i + 4]
    if len(span) < 4 or not (span[0].startswith("note") and span[1] == "chord" and span[2].startswith("note")):
        return 0
    if not span[3].startswith(SIGNS):
        return 0
    i += 3
    while i < len(rhythms) and rhythms[i].startswith(SIGNS):
        i += 1
    return i


def _drop_preview(system: list, following: list | None) -> list:
    """The first line without such previews; its signs are then taken from the line below it."""
    begins = [after_preview(s.symbols) for s in system]
    if sum(b > 0 for b in begins) * 2 <= len(system):
        return system
    times = Counter(s.rhythm for v in system for s in v.symbols[:20] if re.match(r"timeSignature\d", s.rhythm))
    out = []
    for i, (stave, begin) in enumerate(zip(system, begins, strict=False)):
        below = following[i].symbols if following and len(following) == len(system) else []
        signs = []
        for kind in ("clef", "keySignature"):
            own = [s for s in stave.symbols[:begin] if s.rhythm.startswith(kind)]
            model = next((s for s in below[:4] if s.rhythm.startswith(kind)), own[-1] if own else None)
            if model is not None:
                signs.append(copy.deepcopy(model))
        if times:
            usual = times.most_common(1)[0][0]
            signs.append(copy.deepcopy(next(s for v in system for s in v.symbols[:20] if s.rhythm == usual)))
        out.append(replace(stave, symbols=signs + stave.symbols[begin:]) if begin else stave)
    return out


def lines_of(page) -> list:
    systems = _whole_lines(_join_lone(page.systems, page.texts))
    if starts_piece(page):
        systems[0] = _drop_preview(systems[0], systems[1] if len(systems) > 1 else None)
    return systems


def is_noise(page, write: Callable[[list, list], ET.Element]) -> bool:
    """A drawing on a cover can look like a staff, but its bars have no common length."""
    if len(page.systems) != 1 or len(page.systems[0]) != 1:
        return False
    lengths = _lengths(write([page.systems[0][0].symbols], []).find("part"))  # type: ignore[arg-type]
    return len(lengths) < 2 or Counter(lengths).most_common(1)[0][1] * 2 < len(lengths) + 1


def starts_piece(page) -> bool:
    """Whether a new piece begins on this page: only there is the time signature printed at the
    beginning of the first line, or a big title without a bar number under it."""
    first = _whole_lines(page.systems)[0]
    if any(x.rhythm.startswith("timeSig") for stave in first for x in stave.symbols[:14]):
        return True
    stave = first[0]
    unit = (stave.bottom - stave.top) / (12 if stave.pair else 4)
    above = [t for t in page.texts if t.bottom <= stave.top + unit]
    counted = any(
        (n := re.fullmatch(r"\W?(\d+)\W?(?:\(\d+\))?", t.text.strip())) and int(n[1]) > 1 and t.left < stave.left + 8 * unit
        for t in above
    )
    big = any(t.bottom - t.top > 3.8 * unit and len(re.findall(r"[^\W\d_]", t.text)) > 3 for t in above)
    return big and not counted


def _whole_lines(systems: list) -> list:
    """Without the short staves some editions print beside the first line to show the original clefs."""
    spans = [(s[0].top, s[-1].bottom) for s in systems]

    def beside(i: int) -> bool:
        middle = sum(spans[i]) / 2
        return any(j != i and a < middle < b and len(systems[j]) > len(systems[i]) for j, (a, b) in enumerate(spans))

    return [s for i, s in enumerate(systems) if not beside(i)]


def _sing(system: list, parts: list[ET.Element], voices: list[int], page) -> None:
    """Puts the printed words under the notes of one line. The men of a short score sing the words above them."""
    words = getattr(page, "words", None)
    if not words:
        return
    every = [s.place for line in page.systems for s in line]
    before: list = []
    for i in voices:
        left, top, _, bottom = system[i].place
        unit = (bottom - top) / (12 if system[i].pair else 4)
        if unit <= 0:
            return
        middle = bottom
        limit = min((p[1] for p in every if p[1] > bottom), default=bottom + 14 * unit)
        if system[i].pair:  # the words of a bracketed pair are between its staves
            middle, limit = top + 4 * unit, bottom - 4 * unit
        rows = rows_below(words, middle, limit, left, unit)
        if before and sum(map(len, rows)) < 0.4 * sum(map(len, before)):
            rows = before
        put(parts[i], rows, unit)
        before = rows


def compose(pages: list, write: Callable[[list, list], ET.Element], last_times: Callable[[ET.Element], list]) -> ET.Element:
    """The whole score. write turns the symbols of the staves of one line into MusicXML."""
    systems = [(system, page) for page in pages for system in lines_of(page)]
    # A line of only a pair of staves is a short score of the choir, unless other lines show both.
    accompanied = any(any(s.pair for s in system) and len(system) > 1 for system, _ in systems) or any(
        (found := read_label(t.text)) and found.keyboard for page in pages for t in page.texts
    )
    lines: list[Line] = []
    time = None
    for system, page in systems:
        root = write([s.symbols for s in system], [time] * len(system) if time else [])
        parts = root.findall("part")
        time = next((t for t in last_times(root) if t), time)
        voices, keys, pedal, labels = _sort_staves(system, page.texts, accompanied)
        _sing(system, parts, voices, page)
        line = Line([], [])
        for i in voices:
            split = split_pair(parts[i]) if system[i].pair and kind_of(parts[i]).pair else [parts[i]]
            line.voices += split
            line.labels += [labels[i]] if len(split) == 1 else [Label(), Label()]
        if keys is not None:
            line.keys, line.keyboard = parts[keys], labels[keys].keyboard
        if pedal is not None:
            line.pedal = parts[pedal]
        lines.append(line)

    most = max(len(x.voices) for x in lines)
    fullest = [[kind_of(v) for v in x.voices] for x in lines if len(x.voices) == most]
    full = [Counter(kinds[i] for kinds in fullest).most_common(1)[0][0] for i in range(most)]
    # By hand all four voices are often written in the treble clef, which men sing an octave lower.
    by_hand = all(getattr(page, "handwritten", False) for page in pages)
    trebles = by_hand and most == 4 and all(k.clef == "G" for k in full)
    choir = trebles or (most == 4 and full[0].clef == "G" and full[1].clef != "F" and full[3].clef == "F")
    names = SATB if choir else ["Voice"] * most
    keyboard = next((x.keyboard for x in lines if x.keyboard), "Piano")

    out = ET.Element("score-partwise", version="4.0")
    part_list = ET.SubElement(out, "part-list")
    wanted = [(name, False) for name in names]
    if any(x.keys is not None for x in lines):
        wanted.append((keyboard, True))
    if any(x.pedal is not None for x in lines):
        wanted.append(("Pedal", False))
    targets = []
    for i, (name, _) in enumerate(wanted, 1):
        ET.SubElement(ET.SubElement(part_list, "score-part", id=f"P{i}"), "part-name").text = name
        targets.append(ET.SubElement(out, "part", id=f"P{i}"))

    number, tune = 0, Label()
    for line in lines:
        shown: dict[int, ET.Element] = {}
        labels = line.labels
        if choir and len(line.voices) == 1:
            # The label is only printed where the tune starts.
            tune = labels[0] if labels[0].singers else tune
            labels = [tune]
        else:
            tune = Label()
        for part, label, singers in zip(
            line.voices, labels, _give(len(line.voices), labels, [kind_of(v) for v in line.voices], full, choir), strict=True
        ):
            for singer in singers:
                own = part
                if len(singers) > 1:
                    # soprano before alto, tenor before bass
                    partner = singer ^ 1
                    first = singer % 2 == 0 if partner in singers else True
                    own = divide(part, first) if partner in singers else copy.deepcopy(part)
                    _octave(own, singer)
                elif trebles and singer >= 2:
                    own = copy.deepcopy(part)
                    _octave(own, singer)
                if verses := label.verses.get(singer):
                    own = copy.deepcopy(own)
                    for note in own.iter("note"):
                        note.set("time-only", ",".join(map(str, sorted(verses))))
                shown[singer] = own
        if line.keys is not None:
            shown[most] = line.keys
        if line.pedal is not None:
            shown[len(wanted) - 1] = line.pedal
        number += _append(targets, [pair for _, pair in wanted], shown, number)
    _agree_on_repeats(targets)
    for part in targets:
        _drop_repeated(part)
    return out


def _agree_on_repeats(parts: list[ET.Element]) -> None:
    """Repeats and endings belong to the bar, not to a staff: what one staff shows counts for all."""
    columns = list(zip(*(p.findall("measure") for p in parts), strict=True))
    forward, backward = set(), set()
    starts: dict[int, int] = {}
    stops: set[int] = set()
    for i, column in enumerate(columns):
        for e in (x for m in column for x in m.iter("repeat")):
            (forward if e.get("direction") == "forward" else backward).add(i)
        for e in (x for m in column for x in m.iter("ending")):
            if e.get("type") == "start":
                starts[i] = int(re.sub(r"\D.*", "", e.get("number") or "") or 1)
            else:
                stops.add(i)
        for m in column:
            for barline in m.findall("barline"):
                for tag in ("repeat", "ending"):
                    for e in barline.findall(tag):
                        barline.remove(e)
                if len(barline) == 0:
                    m.remove(barline)
    endings: dict[int, int] = {}  # first bar -> last bar
    order = sorted(starts)
    for k, i in enumerate(order):
        limit = order[k + 1] - 1 if k + 1 < len(order) else len(columns) - 1
        close = [j for j in sorted(stops | backward) if i <= j <= limit]
        # The last ending is often left open: only its first bar is certain.
        endings[i] = close[0] if close and close[0] - i < 16 else i
        previous = order[k - 1] if k else None
        if previous is not None and endings[previous] == i - 1 and starts[i] <= starts[previous]:
            starts[i] = starts[previous] + 1  # a "2" taken for a "1"

    def bar(m: ET.Element, side: str) -> ET.Element:
        for b in m.findall("barline"):
            if b.get("location", "right") == side:
                return b
        b = ET.Element("barline", location=side)
        if side == "left":
            m.insert(0, b)
        else:
            m.append(b)
        return b

    for i, column in enumerate(columns):
        for m in column:
            if i in starts:
                ET.SubElement(bar(m, "left"), "ending", number=str(starts[i]), type="start")
            if i in forward:
                ET.SubElement(bar(m, "left"), "repeat", direction="forward")
            for first, last in endings.items():
                if last == i:
                    kind = "stop" if i in backward or i in stops else "discontinue"
                    ET.SubElement(bar(m, "right"), "ending", number=str(starts[first]), type=kind)
            if i in backward:
                ET.SubElement(bar(m, "right"), "repeat", direction="backward")


def _append(targets: list[ET.Element], pairs: list[bool], shown: dict[int, ET.Element], number: int) -> int:
    """Adds the bars of one line to every part, rests to the parts it doesn't show."""
    lengths = {i: _lengths(p) for i, p in shown.items()}
    # A staff can lose a barline to a smudge: go by the number most of them have.
    counts = Counter(len(x) for x in lengths.values())
    common = Counter(x for own in lengths.values() for x in own).most_common(1)[0][0] if lengths else Fraction(0)

    def fits(n: int) -> float:
        own = [x for x in lengths.values() if len(x) == n]
        return sum(x.count(common) for x in own) / max(1, sum(map(len, own)))

    bars = max(counts, key=lambda n: (counts[n], fits(n), -n))
    agreed = []
    for bar in range(bars):
        here = Counter(x[bar] for x in lengths.values() if bar < len(x) and x[bar] > 0)
        agreed.append(here.most_common(1)[0][0] if here else Fraction(4))
    model = next((p for i, p in shown.items() if len(lengths[i]) == bars), next(iter(shown.values())))
    model_bars = model.findall("measure")
    for i, target in enumerate(targets):
        source = shown.get(i)
        measures = [copy.deepcopy(m) for m in source.findall("measure")] if source is not None else []
        if len(measures) > bars:
            complete = lengths[i][:bars] == agreed
            # Marks after the end of a line are sometimes read as one more bar.
            measures = measures[:bars] if complete else _fold(measures, bars)
        for bar in range(len(measures), bars):
            measure = _rest(agreed[bar], pairs[i])
            attributes = measure.find("attributes")
            theirs = model_bars[bar] if bar < len(model_bars) else None
            if theirs is not None and attributes is not None:
                for tag in ("key", "time"):
                    attributes.extend(copy.deepcopy(e) for e in theirs.findall(f"attributes/{tag}"))
                if bar == 0 and number == 0:
                    if pairs[i]:
                        ET.SubElement(attributes, "staves").text = "2"
                    low = len(targets) > 2 and i in (3, len(targets) - 1) and not pairs[i]
                    for staff, sign in enumerate("GF" if pairs[i] else "F" if low else "G", 1):
                        clef = ET.SubElement(attributes, "clef", number=str(staff))
                        ET.SubElement(clef, "sign").text = sign
                        ET.SubElement(clef, "line").text = "2" if sign == "G" else "4"
                for barline in theirs.findall("barline"):
                    if barline.get("location", "right") == "left":
                        measure.insert(1, copy.deepcopy(barline))
                    else:
                        measure.append(copy.deepcopy(barline))
            measures.append(measure)
        for bar, measure in enumerate(measures):
            measure.set("number", str(number + bar + 1))
            target.append(measure)
    return bars


def _fold(measures: list[ET.Element], bars: int) -> list[ET.Element]:
    """Too many bars on one staff, from a stem taken for a barline: keep all the music, in the last bar."""
    kept = measures[:bars]
    for extra in measures[bars:]:
        kept[-1].extend(e for e in extra if e.tag != "attributes")
    return kept
