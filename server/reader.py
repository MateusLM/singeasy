"""Reads pages of sheet music with homr.

Pages are recognised side by side in separate processes, each on its own few CPU cores. What was
found on them is kept, so that a booklet can be divided into its pieces without reading it again.
"""

import copy
import json
import os
import re
import sys
import traceback
import xml.etree.ElementTree as ET
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from multiprocessing import get_context
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

import handwriting
from join import after_preview, compose, is_noise
from reread import VIEWS, choose, judge
from words import Word, words_in_pdf

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 120_000_000

CORES_PER_PAGE = 4
MAX_PAGES = 40
LONGEST_SIDE = 3500


class UnreadableFile(ValueError):
    """The upload can't be used; the message is shown to the user."""


def prepare(files: list[Path], out: Path) -> list[Path]:
    """Every photo and every PDF page as an upright JPEG, in the order given."""
    import pypdfium2 as pdfium

    pages: list[Path] = []

    def save(image: Image.Image, words: Callable[[float], list[Word]] | None = None) -> None:
        if len(pages) >= MAX_PAGES:
            raise UnreadableFile(f"That is more than {MAX_PAGES} pages. Split it into smaller files.")
        image = ImageOps.exif_transpose(image).convert("RGB")
        before = image.width
        image.thumbnail((LONGEST_SIDE, LONGEST_SIDE))
        path = out / f"page{len(pages):03}.jpg"
        image.save(path, quality=92)
        if words:
            # The PDF knows its words better than any picture of them.
            try:
                stored = [vars(w) for w in words(image.width / before)]
            except Exception:  # noqa: BLE001 - then they are read from the picture
                stored = []
            path.with_suffix(".json").write_text(json.dumps(stored))
        pages.append(path)

    for file in files:
        with file.open("rb") as f:
            is_pdf = b"%PDF-" in f.read(1024)
        try:
            if is_pdf:
                pdf = pdfium.PdfDocument(file)
                try:
                    for page in pdf:
                        # 300 dpi, less for posters: homr shrinks the page anyway
                        scale = min(300 / 72, LONGEST_SIDE / max(page.get_size()))
                        save(page.render(scale=scale).to_pil(), lambda f, page=page, scale=scale: words_in_pdf(page, scale * f))
                finally:
                    pdf.close()
            else:
                with Image.open(file) as image:
                    save(image)
        except UnreadableFile:
            raise
        except pdfium.PdfiumError as e:
            raise UnreadableFile("This PDF can’t be opened. It may be damaged or password-protected.") from e
        except Exception as e:
            raise UnreadableFile("This file can’t be opened. Use a photo (JPEG, PNG, HEIC) or a PDF.") from e
    return pages


def _start_worker(slots) -> None:
    """Keep each worker on its own cores, so that they don't fight over them."""
    sys.stderr = open(os.devnull, "w")  # noqa: PTH123, SIM115 - open as long as the worker; homr describes every step; errors still reach the server
    slot = slots.get()
    if hasattr(os, "sched_setaffinity"):
        cores = sorted(os.sched_getaffinity(0))
        own = cores[slot * CORES_PER_PAGE : (slot + 1) * CORES_PER_PAGE]
        if own:
            os.sched_setaffinity(0, own)


@dataclass
class Stave:
    """One staff of a line of music, or the two staves of a keyboard."""

    symbols: list
    pair: bool
    top: float
    bottom: float
    left: float
    # The same place on the page's picture: left, top, right, bottom
    place: tuple[float, float, float, float] = (0, 0, 0, 0)


@dataclass
class Text:
    text: str
    left: float
    top: float
    right: float
    bottom: float


@dataclass
class Page:
    systems: list[list[Stave]]
    texts: list[Text]
    title: str
    words: list[Word] = field(default_factory=list)
    handwritten: bool = False
    unit: float = 0  # the space between two staff lines, on the page's picture
    signatures: list[int] = field(default_factory=list)  # the keys that were seen, where one is drawn


def _read_texts(image) -> tuple[list[Text], list[Word]]:
    """The printed text, in lines and in words: who sings what is often only written, not drawn."""
    import cv2
    from homr import title_detection

    if image.ndim == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    found = title_detection._reader(image, return_word_box=True)
    if found.boxes is None:
        return [], []

    def around(box) -> tuple[float, float, float, float]:
        xs, ys = [float(p[0]) for p in box], [float(p[1]) for p in box]
        return min(xs), min(ys), max(xs), max(ys)

    lines = [Text(text, *around(box)) for box, text in zip(found.boxes, found.txts, strict=True)]
    words = []
    for i, line in enumerate(lines):
        parts = found.word_results[i] if found.word_results and i < len(found.word_results) else ()
        parts = [(p[0], around(p[2])) for p in parts if p[0].strip() and p[2] is not None]
        words += [Word(text, *box) for text, box in parts] or [Word(line.text, line.left, line.top, line.right, line.bottom)]
    return lines, words


def _read_staff(debug, number: int, staff, image, regions, config, to_input, choir: bool, every: bool = False) -> list:
    """The symbols of a staff; looks again, in other ways, where the first reading is impossible. With every,
    all the readings, for others to decide."""
    from homr.number_recognition import read_numbers
    from homr.staff_parsing import _clean_up_voice, _get_symbol_center, prepare_staff_image
    from homr.staff_parsing_tromr import parse_staff_tromr

    picture, placed, to_page = prepare_staff_image(debug, number, staff, image, regions=regions)

    def read(view=None) -> list:
        seen, back = view(picture) if view else (picture, None)
        found = read_numbers(seen, parse_staff_tromr(staff=placed, staff_image=seen, config=config), placed)
        for s in found:
            center = _get_symbol_center(s)
            if center is not None:
                if back is not None:
                    center = tuple(back @ np.array([*center, 1.0]))
                s.image_coordinates = to_input(to_page(center))
        return _clean_up_voice(found)

    first = read()
    if every:
        return [r for r in (first, *(read(view) for view in VIEWS)) if r]
    try:
        if not first or not choir or after_preview(first) or not sum(judge(first, _write)[0]):
            return first
        return choose([first, *(r for view in VIEWS if (r := read(view)))], _write)
    except Exception:  # noqa: BLE001 - the first reading is still a reading
        return first


def _read_page(path: str) -> Page | None:
    """Every line of the page, staff by staff, or None for a page without music."""
    import onnxruntime as ort
    from homr import title_detection
    from homr.main import Config, NoStaffDetectedError, ProcessingConfig, detect_staffs_in_image, repair_systems
    from homr.staff_regions import StaffRegions

    ort.set_default_logger_severity(3)
    if title_detection._reader is None:
        title_detection.download_ocr_weights()  # also starts the text reader; once is enough
    settings = ProcessingConfig(False, False, False, False, -1, False, False, False, True)
    try:
        systems, image, debug, title, _, to_input = detect_staffs_in_image(path, settings)
        systems = repair_systems(debug, systems)
    except NoStaffDetectedError:
        return None
    try:
        name = title.result(60)
    except Exception:  # noqa: BLE001 - a score without its title is still a score
        name = ""
    config = Config()
    config.use_gpu_inference = False
    # homr can join the lines itself, but only when they all show the same staves.
    if handwriting.is_handwritten([s for system in systems for s in system.staffs]):
        try:
            if page := _read_handwritten(debug, image, systems, config, to_input, name):
                return page
        except Exception:  # noqa: BLE001 - then it is read like print
            traceback.print_exc()
    regions = StaffRegions(systems)
    lines, number = [], 0
    for system in systems:
        line = []
        for staff in system.staffs:
            symbols = _read_staff(
                debug, number, staff, image, regions, config, to_input,
                # A pair alone may be a choir on two staves; a single staff on a page may be a drawing.
                choir=(not staff.is_grandstaff or len(system.staffs) == 1) and sum(len(x.staffs) for x in systems) > 1,
            )  # fmt: skip
            number += 1
            if symbols:
                place = (*to_input((staff.min_x, staff.min_y)), *to_input((staff.max_x, staff.max_y)))
                line.append(
                    Stave(
                        symbols, staff.is_grandstaff, staff.min_y, staff.max_y, staff.min_x,
                        tuple(float(x) for x in place),  # type: ignore[arg-type]
                    )
                )  # fmt: skip
        if line:
            lines.append(line)
    texts, words = _all_words(image, path, to_input)
    return Page(lines, texts, name, words) if lines else None


def _all_words(image, path: str, to_input) -> tuple[list[Text], list[Word]]:
    try:
        texts, words = _read_texts(image)
    except Exception:  # noqa: BLE001 - only the labels and the lyrics are lost
        texts, words = [], []
    stored = Path(path).with_suffix(".json")
    known = [Word(**w) for w in json.loads(stored.read_text())] if stored.exists() else []
    if sum(len(w.text) for w in known) > 40:
        words = known
    else:
        moved = [(w, *to_input((w.left, w.top)), *to_input((w.right, w.bottom))) for w in words]
        words = [Word(w.text, *(float(x) for x in place)) for w, *place in moved]
    return texts, words


def _understand(lines: list[list[list]], unit: float) -> list[list[list]]:
    """What the staves say, from several readings of each."""
    clefs = handwriting.find_clefs(lines, unit)
    readings = [r for line in lines for own in line for r in own]
    time = handwriting.find_time(readings)
    beats = re.fullmatch(r"timeSignature(\d+)/(\d+)", time or "")
    known = (beats[1], beats[2]) if beats else None

    def write(staves: list, times: list) -> ET.Element:
        return _write(staves, times or [known] * len(staves) if known else times)

    out = [
        [
            choose([handwriting.in_time(handwriting.in_clef(r, clef), time) for r in own], write, vote=True)
            for own, clef in zip(line, signs, strict=True)
        ]
        for line, signs in zip(lines, clefs, strict=True)
    ]
    sign = next((s for r in readings for s in r if s.rhythm.startswith("timeSignature")), None)
    if beats and sign:
        full = int(beats[1]) * 4 / int(beats[2])
        out = [handwriting.in_step(line, full, unit, i == 0, i == len(out) - 1) for i, line in enumerate(out)]
        out[0] = [handwriting.with_time(symbols, sign, time) for symbols in out[0]]
    return out


def _read_handwritten(debug, image, systems, config, to_input, name: str) -> Page | None:
    """A page written by hand: every staff read five times, and what they mean found from all together."""
    from homr.model import MultiStaff
    from homr.staff_regions import StaffRegions

    staffs = handwriting.single_staffs(systems)
    regions = StaffRegions([MultiStaff([s], []) for s in staffs])
    groups = handwriting.lines(image, staffs)
    number, readings = 0, []
    for group in groups:
        readings.append([])
        for staff in group:
            readings[-1].append(_read_staff(debug, number, staff, image, regions, config, to_input, True, every=True))
            number += 1
    kept = [(g, r) for g, r in zip(groups, readings, strict=True) if all(r)]
    if not kept:
        return None
    unit = float(np.median([to_input((0, s.average_unit_size))[1] - to_input((0, 0))[1] for s in staffs]))
    kept = [(g, [[handwriting.plain(r) for r in own] for own in line]) for g, line in kept]
    understood = _understand([line for _, line in kept], unit)
    out = [
        [
            Stave(
                symbols, False, s.min_y, s.max_y, s.min_x,
                tuple(map(float, (*to_input((s.min_x, s.min_y)), *to_input((s.max_x, s.max_y))))),
            )
            for s, symbols in zip(group, line, strict=True)
        ]
        for (group, _), line in zip(kept, understood, strict=True)
    ]  # fmt: skip
    texts, words = _read_texts(image)
    seen = [handwriting.signature(r) for _, line in kept for own in line if handwriting.is_drawn(own) for r in own]
    return Page(out, texts, name, words, handwritten=True, unit=unit, signatures=[k for k in seen if k])


class Reader:
    def __init__(self) -> None:
        context = get_context("spawn")
        # Leave some of the computer free for whoever is using it.
        self.workers = max(1, min(3, (os.cpu_count() or 4) // CORES_PER_PAGE - 1))
        slots = context.Queue()
        for i in range(self.workers):
            slots.put(i)
        self.pool = ProcessPoolExecutor(self.workers, context, _start_worker, (slots,))

    def close(self) -> None:
        self.pool.shutdown(cancel_futures=True)

    def read(self, pages: list[Path], progress: Callable[[int], None]) -> list[Page | None]:
        """What is on each page, None where no music was found."""
        futures = {self.pool.submit(_read_page, str(p)): i for i, p in enumerate(pages)}
        results: list = [None] * len(pages)
        try:
            for done, future in enumerate(as_completed(futures), 1):
                page = future.result()
                results[futures[future]] = None if page is None or is_noise(page, _write) else page
                progress(done)
        finally:
            for f in futures:
                f.cancel()
        if not any(results):
            raise UnreadableFile(
                "No staves were found. Take the photo from straight above, in good light, with the whole page in view."
            )
        return results


def _write(staves: list, times: list) -> ET.Element:
    from homr.music_xml_generator import XmlGeneratorArguments, generate_xml

    return generate_xml(XmlGeneratorArguments(), copy.deepcopy(staves), "", times or None)


def title_of(page: Page) -> str:
    """The title, if it is one: at least a word, and not a dynamic such as "f dolce"."""
    title = page.title.strip(" \"'“”")
    return title if re.search(r"[^\W\d_]{3}", title) and not re.match(r"(?:[mpf]{1,3}|cresc|dim)\b", title) else ""


# What the Italian (and Portuguese, German, French) words mean when no number is printed: quarters a minute.
SPEEDS = [
    (r"presto|vivac|schnell", 144), (r"allegretto|alegreto", 104), (r"allegro|alegre\b|allegre", 116), (r"moderato|moderado", 96),
    (r"andantino", 84), (r"andante", 76), (r"adagio|lento|largo|grave|langsam", 60),
]  # fmt: skip


def tempo_of(page: Page, root: ET.Element) -> float | None:
    """Quarters a minute, from a marking such as "Andante (♩ = 84)" above the first line."""
    first = page.systems[0][0]
    marks = [
        int(m[1])
        for t in sorted(page.texts, key=lambda t: t.left)
        if t.bottom < first.bottom and (m := re.search(r"=\s*(?:ca?\.?\s*)?(\d{2,3})\b", t.text))
    ]
    if not marks or not 30 <= marks[0] <= 220:
        first_words = " ".join(t.text.lower() for t in page.texts if t.bottom < first.top + (first.bottom - first.top) / 4)
        return next((speed for word, speed in SPEEDS if re.search(rf"\b(?:{word})", first_words)), None)
    # The note before the number is a drawing that isn't read. It is nearly always the beat; in 6/8
    # a high number counts the eighths.
    beats, kind = int(root.findtext(".//time/beats") or 4), int(root.findtext(".//time/beat-type") or 4)
    if kind == 8 and beats % 3 == 0:
        return marks[0] / 2 if marks[0] > 84 else marks[0] * 1.5
    return marks[0] * 4 / kind


def _in_one_key(pages: list[Page]) -> list[Page]:
    """By hand the key is only written now and then: it is looked for in the whole piece."""
    if not all(p.handwritten for p in pages):
        return pages
    key = handwriting.find_key(
        [[s.symbols for s in line] for p in pages for line in p.systems],
        [k for p in pages for k in p.signatures],
        pages[-1].unit,
    )
    return [
        replace(p, systems=[[replace(s, symbols=handwriting.in_key(s.symbols, key)) for s in line] for line in p.systems])
        for p in pages
    ]


def to_musicxml(pages: list[Page]) -> str:
    """One piece, from the pages it is on."""
    from homr.music_xml_generator import last_time_signatures

    pages = _in_one_key(pages)
    root = compose(pages, _write, last_time_signatures)
    work = ET.Element("work")
    ET.SubElement(work, "work-title").text = title_of(pages[0])
    root.insert(0, work)
    if tempo := tempo_of(pages[0], root):
        first = root.find("part/measure")
        sound = ET.Element("sound", tempo=f"{tempo:g}")
        first.insert(1 if first.find("attributes") is not None else 0, sound)  # type: ignore[union-attr]
    return ET.tostring(root, encoding="unicode")
