"""Handwritten scores, which the recogniser wasn't taught to read.

It finds most of their notes, but where a line has no clef, as writers leave out, it guesses one and gets
every note wrong. What is on the page helps: staves that belong together are joined by their barlines, the
same singer has the same clef on every line, and notes sung together make chords, which they only do in the
right clefs. The key is then the one in which the piece ends at home.
"""

import copy
import itertools
import math
import re
from collections import Counter
from dataclasses import dataclass
from statistics import median

import numpy as np

LETTERS = "CDEFGAB"
# What the bottom line of the staff is.
BOTTOM = {
    "G2": ("E", 4), "F4": ("G", 2), "C3": ("F", 3), "C4": ("D", 3), "C1": ("C", 4), "C2": ("A", 3), "C5": ("B", 2),
    "F3": ("B", 2), "F5": ("E", 2), "G1": ("G", 4),
}  # fmt: skip
SHARPS = "FCGDAEB"
MAJOR = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F": -1}


def is_handwritten(staffs: list) -> bool:
    """Printed noteheads are wider than high, always by the same amount; a pen makes round dots."""
    shapes = []
    for staff in staffs:
        for s in staff.symbols:
            box = getattr(s, "box", None)
            if type(s).__name__ == "Note" and box is not None and box.size[1]:
                shapes.append(box.size[0] / box.size[1])
    return len(shapes) >= 30 and median(shapes) < 1.08


def single_staffs(systems: list) -> list:
    """Every staff on its own, from the top: which belong together is found again from the barlines."""
    out = []
    for system in systems:
        for staff in system.staffs:
            out += list(staff.split() or [staff]) if staff.is_grandstaff else [staff]
    return sorted(out, key=lambda s: s.min_y)


def joined(image: np.ndarray, upper, lower) -> bool:
    """Whether a line is drawn from one staff to the next, at the beginning or at the end."""
    grey = image if image.ndim == 2 else image[..., 0]
    dark = grey < (float(np.percentile(grey, 50)) * 0.72)
    unit = float(upper.average_unit_size)
    best = 0.0
    for x, side in ((max(upper.min_x, lower.min_x), 0), (min(upper.max_x, lower.max_x), -1)):
        a, b = upper.grid[side].y[-1], lower.grid[side].y[0]
        rows = dark[int(a + 0.4 * unit) : int(b - 0.4 * unit)]
        if not len(rows):
            return False
        for c in range(int(x - 1.2 * unit), int(x + 1.2 * unit)):
            # Lines by hand lean a little.
            best = max(best, rows[:, max(0, c - 3) : c + 4].any(axis=1).mean())
    return best > 0.9


def lines(image: np.ndarray, staffs: list) -> list[list]:
    out = [[staffs[0]]]
    for a, b in itertools.pairwise(staffs):
        if joined(image, a, b):
            out[-1].append(b)
        else:
            out.append([b])
    return out


def _index(letter: str, octave: int) -> int:
    return LETTERS.index(letter) + 7 * octave


def places(symbols: list) -> list[tuple[float, int]]:
    """The notes as they stand on the staff, whatever clef was read: x on the page, steps above the bottom line."""
    clef, out = "G2", []
    for s in symbols:
        if s.rhythm.startswith("clef"):
            clef = s.rhythm[5:].split("_")[0]
        found = re.fullmatch(r"([A-G])(\d)", str(s.pitch))
        if found and clef in BOTTOM and s.rhythm.startswith("note") and s.image_coordinates is not None:
            out.append((float(s.image_coordinates[0]), _index(found[1], int(found[2])) - _index(*BOTTOM[clef])))
    return out


def in_clef(symbols: list, clef: str) -> list:
    """The same places on the staff, read in another clef."""
    now, out = "G2", []
    for s in symbols:
        s = copy.copy(s)
        if s.rhythm.startswith("clef"):
            now = s.rhythm[5:].split("_")[0]
            s.rhythm = f"clef_{clef}"
        found = re.fullmatch(r"([A-G])(\d)", str(s.pitch))
        if found and now in BOTTOM:
            i = _index(found[1], int(found[2])) - _index(*BOTTOM[now]) + _index(*BOTTOM[clef])
            s.pitch = f"{LETTERS[i % 7]}{i // 7}"
        out.append(s)
    return out


def in_key(symbols: list, fifths: int) -> list:
    """The key signature, and what it does to every note without an accidental of its own in the bar."""
    out: list = []
    written: dict[str, str] = {}
    sharp = SHARPS[:fifths] if fifths > 0 else ""
    flat = SHARPS[::-1][:-fifths] if fifths < 0 else ""
    for s in symbols:
        s = copy.copy(s)
        if s.rhythm.startswith("keySignature"):
            s.rhythm = f"keySignature_{fifths}"
        elif "barline" in s.rhythm or s.rhythm.startswith("repeat"):
            written = {}
        elif s.rhythm.startswith("note") and (found := re.fullmatch(r"([A-G])\d", str(s.pitch))):
            if str(s.lift) in ("#", "b", "N"):
                written[s.pitch] = s.lift
            s.lift = written.get(s.pitch, "#" if found[1] in sharp else "b" if found[1] in flat else "_")
        out.append(s)
    return out


def sonorities(staves: list[list[tuple[float, int]]], unit: float) -> list[list[tuple[int, int]]]:
    """What stands above each other: (staff, place) of the notes at about the same x."""
    notes = sorted((x, i, p) for i, own in enumerate(staves) for x, p in own)
    out: list[list[tuple[int, int]]] = []
    start = None
    for x, i, p in notes:
        if start is None or x - start > 0.85 * unit:
            out.append([])
            start = x
        out[-1].append((i, p))
    return out


def _is_chord(steps: set[int], bass: int) -> float:
    """1 for a chord on its root, less for the others: the basses mostly sing the root, and seldom the fifth."""
    best = 0.0
    for root in steps:
        above = {(s - root) % 7 for s in steps}
        if above <= {0, 2, 4, 6}:
            place = {0: 1.0, 2: 0.7, 4: 0.3, 6: 0.4}[(bass - root) % 7]
            best = max(best, place * (1.0 if above <= {0, 2, 4} else 0.7))
    return best


def fits(chords: list[list[tuple[int, int]]], clefs: tuple[str, ...]) -> tuple[float, int]:
    """How much of what sounds together is a chord, in these clefs."""
    good, many = 0.0, 0
    for c in chords:
        steps = {(p + _index(*BOTTOM[clefs[i]])) % 7 for i, p in c}
        if len(c) >= 3 and len({i for i, _ in c}) >= min(3, len(clefs)):
            many += 1
            lowest = max(c, key=lambda n: (n[0], -n[1]))
            good += _is_chord(steps, (lowest[1] + _index(*BOTTOM[clefs[lowest[0]]])) % 7)
    return good, many


def _clef(symbols: list) -> str:
    """The clef that was read. Old C clefs aren't written by hand any more: that is a crowded treble clef."""
    found = next((s.rhythm[5:].split("_")[0] for s in symbols if s.rhythm.startswith("clef")), "")
    return "G2" if found.startswith("C") else found


def signature(symbols: list) -> int:
    found = next((s.rhythm for s in symbols[:5] if s.rhythm.startswith("keySignature")), "")
    return int(m[1]) if (m := re.fullmatch(r"keySignature_(-?\d)", found)) else 0


def is_drawn(readings: list[list]) -> bool:
    """Whether a staff begins with a clef and a key at all: then most readings see sharps or flats. Where
    there is nothing, a clef is made up, and no key with it."""
    return 2 * sum(signature(r) != 0 for r in readings) > len(readings)


def find_clefs(groups: list[list[list]], unit: float) -> list[list[str]]:
    """The clef of every staff. groups: the lines, each with its staves, each with all its readings. Only
    where a clef is drawn it is believed, and holds for the same singer on the other lines."""
    most = max(map(len, groups))
    full = [g for g in groups if len(g) == most]
    known: list[str] = []
    for i in range(most):
        votes = Counter(c for g in full if is_drawn(g[i]) for r in g[i] if (c := _clef(r)))
        known.append(votes.most_common(1)[0][0] if votes else "")
    if not all(known):
        # Nothing to go by but the music: in the right clefs what sounds together makes chords.
        chords = [sonorities([places(s[k]) for s in g], unit) for g in full for k in range(min(len(s) for s in g))]
        best = (-1.0, known)
        for clefs in itertools.product(*[(k,) if k else ("G2", "F4") for k in known]):
            if any(x == "F4" and y == "G2" for x, y in itertools.pairwise(clefs)):
                continue  # high voices are written above low ones
            good = many = 0.0
            for c in chords:
                g, m = fits(c, clefs)
                good, many = good + g, many + m
            said = [_clef(r) == clefs[i] for g in full for i in range(most) for r in g[i]]
            best = max(best, (good / max(1.0, many) + 0.1 * sum(said) / len(said), list(clefs)))
        known = best[1]
    out, alone = [], "G2"
    for g in groups:
        if len(g) == most:
            out.append(list(known))
            continue
        for s in g:
            if is_drawn(s):
                alone = Counter(map(_clef, s)).most_common(1)[0][0] or alone
        out.append([alone] * len(g))
    return out


def find_key(groups: list[list[list]], drawn: list[int], unit: float) -> int:
    """The key of a piece whose clefs are right, from the signatures that were seen and the last chord.
    Sharps are written on top of each other and of the clef, so that some are missed, but none are added."""
    said = Counter(drawn).most_common(1)[0][0] if drawn else 0
    last = groups[-1]
    ends = [c for c in sonorities([places(s) for s in last], unit) if len(c) >= 3 and len({i for i, _ in c}) == len(last)]
    if not ends or len(last) < 2:
        return said
    clefs = [_clef(s) or "G2" for s in last]
    steps = [(i, p + _index(*BOTTOM[clefs[i]])) for i, p in ends[-1]]
    low = min(steps, key=lambda n: (-n[0], n[1]))[1]
    if not {(s - low) % 7 for _, s in steps} <= {0, 2, 4}:
        return said
    # A piece ends on its home chord. E can be the home of four sharps, or as E flat of three flats.
    home = LETTERS[low % 7]
    under = LETTERS[(low - 1) % 7]
    raised = sum(
        str(x.lift) == "#" and str(x.pitch)[:1] == under for g in groups for s in g for x in s if x.rhythm.startswith("note")
    )
    keys = [k - (3 if raised >= 3 and under not in SHARPS[: max(0, said)] else 0) for k in (MAJOR[home], MAJOR[home] - 7)]
    keys = [k for k in keys if abs(k) <= 6 and k * said >= 0]
    guess = min(keys, key=abs, default=said)
    return guess if abs(guess) > abs(said) else said


def _rename(symbol, rhythm: str) -> None:
    symbol.rhythm = rhythm
    symbol._duration = None  # homr keeps the length it had before


def plain(symbols: list) -> list:
    """Without the notes that have no pitch. Small notes are how a pen writes, not grace notes."""
    out: list = []
    joins, kept = None, False  # the sign that joins a chord, and whether the chord has a note already
    for s in symbols:
        if s.rhythm == "chord":
            joins = s
            continue
        if not s.rhythm.startswith(("note", "rest")):
            joins, kept = None, False
            out.append(s)
            continue
        kept = kept and joins is not None
        if s.rhythm.startswith("rest") or re.fullmatch(r"[A-G]\d", str(s.pitch)):
            if kept:
                out.append(joins)
            if re.fullmatch(r"note_\d+\.*G", s.rhythm):
                s = copy.copy(s)
                _rename(s, s.rhythm.rstrip("G"))
            out.append(s)
            kept = True
        joins = None
    return out


def find_time(readings: list[list]) -> str | None:
    """The time signature. Often only its lower half is read: then the bars tell how many beats they have."""
    seen = Counter(s.rhythm for r in readings for s in r[:8] if re.fullmatch(r"timeSignature\d+/\d+", s.rhythm))
    totals = Counter(b.total() for r in readings if (p := to_bars(r)) for b in p[1][1:-1] if b.moments)
    if seen:
        return seen.most_common(1)[0][0]
    if not totals:
        return None
    full, times = totals.most_common(1)[0]
    if times < 0.4 * sum(totals.values()) or full not in (2.0, 3.0, 4.0):
        return None
    return f"timeSignature{int(full)}/4"


def in_time(symbols: list, time: str | None) -> list:
    """With the time signature most readings have, and only where one was read."""
    out = []
    for s in symbols:
        if time and s.rhythm.startswith("timeSignature"):
            s = copy.copy(s)
            s.rhythm = time
        out.append(s)
    return out


# ---- Rhythm: every bar is full, and what stands above each other is sung together ----------------------

LENGTHS = {"1": 4.0, "2": 2.0, "4": 1.0, "8": 0.5, "16": 0.25}
NAMES = {4.0: "1", 3.0: "2.", 2.0: "2", 1.5: "4.", 1.0: "4", 0.75: "8.", 0.5: "8", 0.25: "16"}


@dataclass
class Moment:
    symbols: list  # the notes of a chord, with the signs that join them; or a rest
    x: float
    length: float


@dataclass
class Bar:
    moments: list[Moment]
    other: list  # clefs and the like at its beginning
    end: object | None  # the barline
    x: float  # where it ends

    def total(self) -> float:
        return sum(m.length for m in self.moments)


def _length(symbol) -> float | None:
    found = re.fullmatch(r"(?:note|rest)_(\d+)(\.?)", symbol.rhythm)
    if not found or found[1] not in LENGTHS:
        return None
    return LENGTHS[found[1]] * (1.5 if found[2] else 1)


def _x(symbol) -> float | None:
    return float(symbol.image_coordinates[0]) if symbol.image_coordinates is not None else None


def to_bars(symbols: list) -> tuple[list, list[Bar]] | None:
    """The signs at the beginning, and the bars; None when there is something in it this can't handle."""
    head: list = []
    bars = [Bar([], [], None, 0.0)]
    started = joins = False
    x = 0.0
    for s in symbols:
        if s.rhythm == "chord":
            if bars[-1].moments:
                bars[-1].moments[-1].symbols.append(s)
                joins = True
            continue
        x = _x(s) if _x(s) is not None else x
        if s.rhythm.startswith(("note", "rest")):
            started = True
            length = _length(s)
            if length is None:
                return None
            if joins:
                bars[-1].moments[-1].symbols.append(s)
                bars[-1].moments[-1].length = min(bars[-1].moments[-1].length, length)
            else:
                bars[-1].moments.append(Moment([s], x, length))
        elif "barline" in s.rhythm or s.rhythm.startswith("repeat"):
            bars[-1].end, bars[-1].x = s, x
            bars.append(Bar([], [], None, x))
        elif not started:
            head.append(s)
        else:
            bars[-1].other.append(s)
        joins = False
    if not bars[-1].moments and len(bars) > 1:
        bars.pop()
    elif bars[-1].end is None:
        bars[-1].x = x + 1
    return head, bars


def from_bars(head: list, bars: list[Bar]) -> list:
    out = list(head)
    for b in bars:
        out += b.other
        for m in b.moments:
            out += m.symbols
        if b.end is not None:
            out.append(b.end)
    return out


def _again(bars: list[Bar], model: list[Bar]) -> list[Bar]:
    """The same notes between the barlines of another staff: by hand they are drawn through all of them."""
    out = [Bar([], [], copy.copy(m.end), m.x) for m in model]
    for b in bars:
        for m in b.moments:
            place = next((i for i, o in enumerate(out) if m.x < o.x), len(out) - 1)
            out[place].moments.append(m)
    return out


def _fill(bar: Bar, full: float, known: list[tuple[float, float]], unit: float) -> bool:
    """Changes the lengths as little as possible so that the bar is full; known are the x and the beat of
    what the others sing."""
    if not bar.moments:
        return False

    def expected(x: float) -> float | None:
        near = min(known, key=lambda k: abs(k[0] - x), default=None)
        return near[1] if near and abs(near[0] - x) < 1.4 * unit else None

    steps = round(full * 4)
    best: dict[int, tuple[float, list[float]]] = {0: (0.0, [])}
    for m in bar.moments:
        beat = expected(m.x)
        following: dict[int, tuple[float, list[float]]] = {}
        for at, (cost, lengths) in best.items():
            off = 0.0 if beat is None else 2.5 * min(2.0, abs(beat - at / 4))
            for length in NAMES:
                to = at + round(length * 4)
                if to > steps:
                    continue
                total = cost + off + abs(math.log2(length / m.length))
                if to not in following or total < following[to][0]:
                    following[to] = (total, [*lengths, length])
        best = following
    if steps not in best:
        return False
    for m, length in zip(bar.moments, best[steps][1], strict=False):
        for s in m.symbols:
            if (own := _length(s)) is not None and (own == m.length or own < length):
                _rename(s, re.sub(r"_\d+\.?$", f"_{NAMES[length]}", s.rhythm))
        m.length = length
    return True


def in_step(line: list[list], full: float, unit: float, first: bool, last: bool) -> list[list]:
    """The staves of a line with full bars. The first bar of a piece may be an upbeat, and the last lack it."""
    parsed = [to_bars(copy.deepcopy(s)) for s in line]
    if any(p is None for p in parsed):
        return line
    staves = [bars for _, bars in parsed]  # type: ignore[misc]
    count = Counter(map(len, staves)).most_common(1)[0][0]
    exact = [sum(b.total() == full for b in s) for s in staves]
    model = max((i for i in range(len(staves)) if len(staves[i]) == count), key=lambda i: exact[i])
    staves = [s if len(s) == count else _again(s, staves[model]) for s in staves]
    for b in range(count):
        column = [s[b] for s in staves]
        size = full
        if (first and b == 0) or (last and b == count - 1):
            totals = Counter(c.total() for c in column if c.moments and c.total() <= full)
            size = totals.most_common(1)[0][0] if totals else full
        known = []
        for c in column:
            if c.total() == size:
                at = 0.0
                for m in c.moments:
                    known.append((m.x, at))
                    at += m.length
        for c in column:
            if c.total() != size:
                _fill(c, size, known, unit)
    return [from_bars(p[0], s) for p, s in zip(parsed, staves, strict=False)]  # type: ignore[index]


def with_time(symbols: list, sign, time: str) -> list:
    """The time signature belongs on every staff, also where the writer left it out."""
    if any(s.rhythm.startswith("timeSignature") for s in symbols[:6]):
        return symbols
    at = next((i for i, s in enumerate(symbols) if not s.rhythm.startswith(("clef", "keySignature"))), len(symbols))
    sign = copy.copy(sign)
    sign.rhythm = time
    return [*symbols[:at], sign, *symbols[at:]]
