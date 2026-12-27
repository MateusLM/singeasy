"""The words that are sung: finds the syllables on the page and puts them under their notes."""

import itertools
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fractions import Fraction
from statistics import median


@dataclass
class Word:
    """A piece of printed text, in pixels of the page's picture."""

    text: str
    left: float
    top: float
    right: float
    bottom: float


@dataclass
class Syllable:
    text: str
    left: float
    right: float
    joined: bool = False  # a hyphen before it
    joins: bool = False  # a hyphen after it


HYPHENS = "-\u00ad\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u30fc\u4e00"
MUSIC_FONTS = re.compile(
    r"feta|emmentaler|parmesan|maestro|opus|sonata|petrucci|bravura|leland|leipzig|gonville|engraver|inkpen|music|mscore|finale|"
    r"broadway|jazz|helsinki|reprise|chaconne|november|november2|toccata|musisync|rosegarden|musejazz|gootville|marl|notes|capella|"
    r"ghent|swing|golden ?age|tamburo|norfolk|pori|stockhausen|ash|copyist|crescendo",
    re.I,
)
# Printed between the staves too, but not sung.
MARKS = re.compile(
    r"^(?:[mpfs]{1,3}z?|sfz?|cresc\.?|dim\.?|decresc\.?|rall\.?\w*|rit\.?\w*|ritard\w*|a tempo|dolce|espress\w*|legato|poco|pi\u00f9|"
    r"molto|sempre|ped\.?|man\.?|unis\.?|div\.?|solo|tutti|coro|fim|fine|d\.?c\.?|d\.?s\.?|al|simile|sost\.?|ten\.|marc\.?|[satb]\.)$",
    re.I,
)


def words_in_pdf(page, scale: float) -> list[Word]:
    """The letters stored in a PDF page, put together to words; empty for a scanned page."""
    import ctypes

    import pypdfium2.raw as raw

    text = page.get_textpage()
    height = page.get_height()
    letters: list[Word] = []
    for i in range(raw.FPDFText_CountChars(text)):
        char = chr(raw.FPDFText_GetUnicode(text, i))
        if not char.isprintable() or char.isspace():
            continue
        size = raw.FPDFText_GetFontInfo(text, i, None, 0, None)
        name = ctypes.create_string_buffer(max(size, 1))
        raw.FPDFText_GetFontInfo(text, i, name, size, None)
        if MUSIC_FONTS.search(name.value.decode("utf-8", "ignore")):
            continue
        left, right, bottom, top = (ctypes.c_double() for _ in range(4))
        if not raw.FPDFText_GetCharBox(text, i, left, right, bottom, top):
            continue
        x, y = ctypes.c_double(), ctypes.c_double()
        raw.FPDFText_GetCharOrigin(text, i, x, y)
        matrix = raw.FS_MATRIX()
        raw.FPDFText_GetMatrix(text, i, matrix)
        em = (raw.FPDFText_GetFontSize(text, i) or 1) * (abs(matrix.d) or 1)
        # From the baseline up, whatever the letter: that is how lines are found again.
        base = (height - y.value) * scale
        letters.append(Word(char, left.value * scale, base - 0.6 * em * scale, right.value * scale, base))
    if not letters:
        return []
    letters += _drawn_hyphens(page, height, scale, median(w.bottom - w.top for w in letters) / 0.6)
    lines: list[list[Word]] = []
    for w in sorted(letters, key=lambda w: w.bottom):
        if lines and w.bottom - lines[-1][0].bottom < 0.3 * (w.bottom - w.top) / 0.6:
            lines[-1].append(w)
        else:
            lines.append([w])
    words: list[Word] = []
    for line in lines:
        last = None
        for w in sorted(line, key=lambda w: w.left):
            em = (w.bottom - w.top) / 0.6
            if last and -0.5 * em < w.left - last.right < 0.18 * em:
                last.text += w.text
                last.right = max(last.right, w.right)
            else:
                last = Word(w.text, w.left, w.top, w.right, w.bottom)
                words.append(last)
    return words


def _drawn_hyphens(page, height: float, scale: float, em: float) -> list[Word]:
    """Some programs draw the hyphens between syllables as little lines."""
    found = []
    for path in page.get_objects(filter=[2]):  # paths
        left, bottom, right, top = path.get_bounds()
        wide, high = (right - left) * scale, (top - bottom) * scale
        if 0.12 * em < wide < 0.6 * em and high < 0.14 * em:
            base = (height - (top + bottom) / 2) * scale + 0.25 * em
            found.append(Word("-", left * scale, base - 0.6 * em, right * scale, base))
    return found


def syllables(words: list[Word]) -> list[Syllable]:
    """One printed line of words, cut at its hyphens."""
    out: list[Syllable] = []
    hyphen = False
    for w in sorted(words, key=lambda w: w.left):
        width = (w.right - w.left) / max(1, len(w.text))
        for part in re.finditer(rf"[{HYPHENS}]+|[^{HYPHENS}]+", w.text):
            if part[0][0] in HYPHENS:
                hyphen = True
                if out:
                    out[-1].joins = True
                continue
            text = re.sub(r"(?<=\w)_(?=\w)", "\u203f", part[0]).strip("_ \u2026")
            if not re.search(r"[^\W\d_]", text):  # verse numbers, extender lines, dust
                hyphen = hyphen and not text
                continue
            left = w.left + width * part.start()
            out.append(Syllable(text, left, left + width * len(part[0]), joined=hyphen and bool(out)))
            hyphen = False
    for a, b in itertools.pairwise(out):
        # The picture reader takes a lone "so" for "SO"; inside a word that can't be, unless all is in capitals.
        if (a.joins or b.joined) and b.text[:2].upper() == b.text[:2] and re.search(r"[a-z\u00e0-\u00ff]", a.text + b.text[2:]):
            b.text = b.text.lower()
        a.joins = b.joined = a.joins or b.joined
    for x in out:
        if re.search(r"[a-z\u00e0-\u00ff][A-Z\u00c0-\u00de]", x.text):  # "cO"
            x.text = x.text[0] + x.text[1:].lower()
    if out:
        out[-1].joins = hyphen
    return out


def rows_below(words: list[Word], bottom: float, limit: float, left: float, unit: float) -> list[list[Syllable]]:
    """The verses printed between a staff and whatever comes below it."""
    inside = [
        w
        for w in words
        if bottom + 0.3 * unit < (w.top + w.bottom) / 2 < limit and w.right > left and not MARKS.match(w.text.strip(" .,;:!"))
        and not MARKS.match(w.text.strip())
    ]  # fmt: skip
    rows: list[list[Word]] = []
    for w in sorted(inside, key=lambda w: (w.top + w.bottom) / 2):
        middle = (w.top + w.bottom) / 2
        near = rows and abs(middle - median((x.top + x.bottom) / 2 for x in rows[-1])) < 0.9 * unit
        if near:
            rows[-1].append(w)
        else:
            rows.append([w])
    # They follow each other closely; what comes after a gap belongs to something else.
    close: list[list[Word]] = []
    last = bottom + 5 * unit
    for r in rows:
        middle = median((w.top + w.bottom) / 2 for w in r)
        if middle > last + 3.6 * unit:
            break
        close.append(r)
        last = middle
    found = [syllables(r) for r in close]
    longest = max((len(r) for r in found), default=0)
    # A stray word is not a verse.
    return [r for r in found if len(r) >= max(1, 0.3 * longest)]


def _moments(part: ET.Element) -> list[tuple[float, list[ET.Element], bool]]:
    """The times at which something is sung: place on the page, notes, and whether a syllable is unlikely
    because the note goes on from the one before."""
    out = []
    held: set[str] = set()  # voices inside a slur
    for measure in part.findall("measure"):
        at = onset = Fraction(0)
        times: dict[Fraction, list[ET.Element]] = {}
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
                if e.find("pitch") is not None and e.find("grace") is None:
                    times.setdefault(onset, []).append(e)
        for _, notes in sorted(times.items()):
            places, inside = [], []
            for n in notes:
                comments = (c.text or "" for c in n if c.tag is ET.Comment)
                places.extend(float(m[1]) for text in comments if (m := re.search(r"imgpos:\s*(-?[\d.]+)", text)))
                voice = n.findtext("voice") or "1"
                tied = any(t.get("type") == "stop" for t in n.iter("tie")) or any(t.get("type") == "stop" for t in n.iter("tied"))
                inside.append(tied or voice in held)
            for n in notes:
                voice = n.findtext("voice") or "1"
                for s in n.iter("slur"):
                    (held.discard if s.get("type") == "stop" else held.add)(voice)
            if places:
                out.append((median(places), notes, all(inside)))
    # The places are read with some noise, but the music only goes forward.
    line, far = [], float("-inf")
    for x, notes, on in out:
        far = max(far, x)
        line.append((far, notes, on))
    return line


def _match(row: list[Syllable], line: list, unit: float) -> list[tuple[int, int]]:
    """Which syllable goes to which moment, both in order, moving each as little as possible."""
    rows, cols = len(row), len(line)
    lost, held = 16.0, 2.5
    best = [[0.0] * (cols + 1) for _ in range(rows + 1)]
    for i in range(rows - 1, -1, -1):
        best[i][cols] = best[i + 1][cols] + lost
        for j in range(cols - 1, -1, -1):
            best[i][j] = min(best[i][j + 1], best[i + 1][j] + lost, best[i + 1][j + 1] + _cost(row[i], line[j], unit, held))
    pairs, i, j = [], 0, 0
    while i < rows and j < cols:
        if best[i][j] == best[i + 1][j + 1] + _cost(row[i], line[j], unit, held):
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i][j + 1]:
            j += 1
        else:
            i += 1
    return pairs


def _cost(s: Syllable, moment: tuple, unit: float, held: float) -> float:
    x, _, on = moment
    # Centred under its note, or beginning there when it is held for several.
    return min(abs((s.left + s.right) / 2 - x), abs(s.left + 0.6 * unit - x) + 0.3 * unit) / unit + (held if on else 0)


def put(part: ET.Element, rows: list[list[Syllable]], unit: float) -> int:
    """Writes the verses under the notes of a part; says how many syllables found their note. A verse that
    doesn't clearly fit is left out: words in the wrong place are worse than none."""
    line = _moments(part)
    placed = 0
    number = 0
    for row in rows:
        pairs = _match(row, line, unit)
        texts: list[tuple[int, Syllable]] = []
        lost = 0
        for k, (i, j) in enumerate(pairs):
            group = row[0 if k == 0 else i : pairs[k + 1][0] if k + 1 < len(pairs) else len(row)]
            # Only on the long reciting note of a psalm are many syllables sung.
            if len(group) > 1 and not any((n.findtext("type") or "") in ("whole", "breve", "long") for n in line[j][1]):
                lost += len(group) - 1
                group = [row[i]]
            text = "".join(x.text + ("" if x.joins and n + 1 < len(group) else " ") for n, x in enumerate(group)).strip()
            texts.append((j, Syllable(text, group[0].left, group[-1].right, group[0].joined, group[-1].joins)))
        if not pairs or lost > 0.2 * len(row) or _strain(row, line, pairs, unit) > 3.2:
            continue
        number += 1
        for j, s in texts:
            kind = {(0, 0): "single", (0, 1): "begin", (1, 1): "middle", (1, 0): "end"}[(int(s.joined), int(s.joins))]
            # Once, for all who sing at this moment: printed under each voice, the words would cover each other.
            note = min(line[j][1], key=lambda n: int(n.findtext("voice") or 1))
            lyric = ET.SubElement(note, "lyric", number=str(number))
            ET.SubElement(lyric, "syllabic").text = kind
            ET.SubElement(lyric, "text").text = s.text
            placed += 1
    return placed


def _strain(row: list[Syllable], line: list, pairs: list[tuple[int, int]], unit: float) -> float:
    """How far the syllables had to be moved, in spaces of the staff."""
    return sum(_cost(row[i], line[j], unit, 0) for i, j in pairs) / len(pairs)
