"""Reads pages of sheet music with homr and joins them into one MusicXML file.

Pages are recognised side by side in separate processes, each on its own few CPU cores;
they are written afterwards, in order, because each page continues the time signature of the last.
"""

import copy
import os
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import get_context
from pathlib import Path

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from join import common_layout, join, kind_of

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

    def save(image: Image.Image) -> None:
        if len(pages) >= MAX_PAGES:
            raise UnreadableFile(f"That is more than {MAX_PAGES} pages. Split it into smaller files.")
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((LONGEST_SIDE, LONGEST_SIDE))
        path = out / f"page{len(pages):03}.jpg"
        image.save(path, quality=92)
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
                        save(page.render(scale=scale).to_pil())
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
    sys.stderr = open(os.devnull, "w")  # homr describes every step; errors still reach the server
    slot = slots.get()
    if hasattr(os, "sched_setaffinity"):
        cores = sorted(os.sched_getaffinity(0))
        own = cores[slot * CORES_PER_PAGE : (slot + 1) * CORES_PER_PAGE]
        if own:
            os.sched_setaffinity(0, own)


def _read_page(path: str, wants_title: bool):
    """The symbols of every part and the title, or None for a page without music."""
    import onnxruntime as ort
    from homr.main import (
        Config,
        NoStaffDetectedError,
        ProcessingConfig,
        detect_staffs_in_image,
        download_ocr_weights,
        parse_staffs,
        repair_systems,
    )

    ort.set_default_logger_severity(3)
    settings = ProcessingConfig(False, False, False, False, -1, False, False, False, wants_title)
    if wants_title:
        download_ocr_weights()  # also starts the text reader
    try:
        systems, image, debug, title, _, to_input = detect_staffs_in_image(path, settings)
        systems = repair_systems(debug, systems)
        config = Config()
        config.use_gpu_inference = False
        staffs = parse_staffs(
            debug, systems, image, selected_staff=-1, config=config, page_to_input_image=to_input
        )
    except NoStaffDetectedError:
        return None
    try:
        return staffs, title.result(60) if wants_title else ""
    except Exception:  # noqa: BLE001 - a score without its title is still a score
        return staffs, ""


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

    def read(self, pages: list[Path], progress: Callable[[int], None]) -> tuple[str, list[int]]:
        """The MusicXML text and the numbers of the pages where no music was found."""
        from homr.music_xml_generator import XmlGeneratorArguments, generate_xml, last_time_signatures

        futures = {self.pool.submit(_read_page, str(p), i == 0): i for i, p in enumerate(pages)}
        results: list = [None] * len(pages)
        try:
            for done, future in enumerate(as_completed(futures), 1):
                results[futures[future]] = future.result()
                progress(done)
        finally:
            for f in futures:
                f.cancel()

        empty = [i + 1 for i, r in enumerate(results) if r is None]
        found = [r for r in results if r is not None]
        if not found:
            raise UnreadableFile(
                "No staves were found. Take the photo from straight above, in good light, with the whole page in view."
            )

        def write(staffs, title, times=None) -> ET.Element:
            return generate_xml(XmlGeneratorArguments(), copy.deepcopy(staffs), title, times)

        # A page continues in the time signature the same part had on the page before.
        layout, places = common_layout([[kind_of(p) for p in write(*r).findall("part")] for r in found])
        times: list = [None] * len(layout)
        written = []
        for (staffs, title), own in zip(found, places, strict=True):
            known = next((t for t in times if t), None)
            written.append(write(staffs, title, [times[i] or known for i in own] if written else None))
            for i, time in zip(own, last_time_signatures(written[-1]), strict=True):
                times[i] = time or times[i]
        return ET.tostring(join(written), encoding="unicode"), empty
