"""Reads a staff again when what was read can't be right.

A bar can't hold more than its time signature allows, and one singer can't sing the same note twice at once.
Where that happens the picture is read a few more times, slightly changed, and each bar is taken from the
reading that makes sense and that most of the others agree with.
"""

import copy
import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable
from difflib import SequenceMatcher
from fractions import Fraction

import cv2
import numpy as np


def _turned(image: np.ndarray, scale: float, angle: float) -> tuple[np.ndarray, np.ndarray]:
    high, wide = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((wide / 2, high / 2), angle, scale)
    return cv2.warpAffine(image, matrix, (wide, high), borderValue=(250, 250, 250)), cv2.invertAffineTransform(matrix)


SAME = np.array([[1.0, 0, 0], [0, 1.0, 0]])
# Slightly blurred, slightly bolder, slightly bigger, slightly turned: chosen by measuring many.
VIEWS: list[Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]]] = [
    lambda i: (cv2.GaussianBlur(i, (3, 3), 0), SAME),
    lambda i: (cv2.erode(i, np.ones((2, 2), np.uint8)), SAME),
    lambda i: _turned(i, 1.03, 0),
    lambda i: _turned(i, 1, 0.35),
]


def bars_of(symbols: list) -> list[list]:
    """The symbols of each bar, with the barline that ends it."""
    out: list[list] = [[]]
    for s in symbols:
        out[-1].append(s)
        if "barline" in s.rhythm or s.rhythm.startswith("repeatEnd"):
            out.append([])
    if not any(s.rhythm.startswith(("note", "rest")) for s in out[-1]) and len(out) > 1:
        last = out.pop()
        out[-1] += last
    return out


def faults(measure: ET.Element, full: Fraction | None, divisions: int) -> int:
    """What is impossible in a bar: a voice with too many beats, the same note in two voices at once."""
    at = onset = Fraction(0)
    sums: Counter = Counter()
    notes = []
    for e in measure:
        length = Fraction(int(float(e.findtext("duration") or 0)), divisions)
        if e.tag == "backup":
            at -= length
        elif e.tag == "forward":
            at += length
        elif e.tag == "note":
            voice = e.findtext("voice") or "1"
            if e.find("chord") is None:
                onset = at
                at += length
                sums[voice] += length
            if e.find("pitch") is not None and length:
                pitch = tuple(e.findtext(f"pitch/{x}") or "" for x in ("step", "alter", "octave"))
                notes.append((pitch, onset, onset + length, voice))
    found = sum(1 for x in sums.values() if full and x > full)
    # Unisons are written with two stems and the same length; anything else is one note read twice.
    for i, (p, a, b, v) in enumerate(notes):
        found += any(p == q and v != w and c < b and a < d and (a, b) != (c, d) for q, c, d, w in notes[i + 1 :])
    return found


def _length(measure: ET.Element, divisions: int) -> Fraction:
    at = end = Fraction(0)
    for e in measure:
        length = Fraction(int(float(e.findtext("duration") or 0)), divisions)
        if e.tag == "backup":
            at -= length
        elif e.tag == "forward" or (e.tag == "note" and e.find("chord") is None):
            at += length
        end = max(end, at)
    return end


def judge(symbols: list, write: Callable[[list, list], ET.Element]) -> tuple[list[int], list[str], list[bool]]:
    """The faults of every bar, its music as text to compare readings by, and whether it is exactly full."""
    part = write([symbols], []).find("part")
    marks, texts, short, exact = [], [], [], []
    divisions, full = 1, None
    for m in part.findall("measure") if part is not None else []:
        divisions = int(float(m.findtext("attributes/divisions") or divisions))
        if (time := m.find("attributes/time")) is not None and re.fullmatch(r"\d+", time.findtext("beats") or ""):
            full = Fraction(int(time.findtext("beats") or 4) * 4, int(time.findtext("beat-type") or 4))
        marks.append(faults(m, full, divisions))
        played = sum(
            int(float(e.findtext("duration") or 0))
            for e in m
            if e.tag == "note" and e.find("chord") is None and (e.findtext("voice") or "1") == "1"
        )
        exact.append(bool(full and _length(m, divisions) == full))
        short.append(int(bool(full and played and Fraction(played, divisions) < full)))
        texts.append(
            " ".join(
                "+" * (e.find("chord") is not None)
                + "".join(e.findtext(f"pitch/{x}") or "" for x in ("step", "alter", "octave"))
                + f":{Fraction(int(float(e.findtext('duration') or 0)), divisions)}"
                for e in m
                if e.tag == "note"
            )
        )
    # Too few beats are only wrong inside: a piece can begin with an upbeat, and its last bar then lacks it.
    for i in range(1, len(marks) - 1):
        marks[i] += short[i]
    return marks, texts, exact


def _elect(same: list, size: int) -> list:
    """Each bar as most readings have it, or nearly; one that is exactly full counts for more."""
    out: list = []
    for i in range(size):
        texts = [j[3][i].split() for j in same]

        def worth(j: tuple, i: int = i, texts: list = texts) -> float:
            own = j[3][i].split()
            like = sum(SequenceMatcher(None, own, t, autojunk=False).ratio() for t in texts)
            return like + (3 if j[4][i] and not j[2][i] else 0)

        out += copy.deepcopy(max(same, key=worth)[1][i])
    return out


def choose(readings: list[list], write: Callable[[list, list], ET.Element], vote: bool = False) -> list:
    """The best of several readings of a staff, bar by bar when they have the same bars. With vote, no
    reading is trusted more than the others."""
    judged = [(r, bars_of(r), *judge(r, write)) for r in readings]
    judged = [j for j in judged if j[2] and len(j[1]) == len(j[2])] or judged
    size = Counter(len(j[1]) for j in judged).most_common(1)[0][0]
    same = [j for j in judged if len(j[1]) == size]
    # What was read first stays unless there is a reason: it is the plain picture.
    first = judged[0]
    if len(first[1]) != size:
        return min(same, key=lambda j: (sum(j[2]), -sum(j[4])))[0] if sum(first[2]) > min(sum(j[2]) for j in same) else first[0]
    if any(len(j[2]) != size for j in same):
        return first[0]
    if vote:
        return _elect(same, size)
    out: list = []
    for i in range(size):
        best = first
        if first[2][i]:
            votes = Counter(j[3][i] for j in same)
            # Another reading only wins with a bar that is exactly full: else it is one guess against another.
            better = [j for j in same if j[4][i] and j[2][i] < first[2][i]]
            best = min(better, key=lambda j: (j[2][i], -votes[j[3][i]]), default=first)
        out += copy.deepcopy(best[1][i])
    # Two bars from different readings can disagree about a sign at the seam.
    return out if sum(judge(out, write)[0]) < sum(first[2]) else first[0]
