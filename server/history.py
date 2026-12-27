"""Everything that was scanned, kept as plain files: the pages, and each piece as MusicXML.

    <folder>/<id>/scan.json, page000.jpg ..., piece00.musicxml ..., original.pdf when a PDF was sent

Corrected pieces are also kept by the look of their pages, beside that folder, so that they are found again
when the same pages are scanned another time.
"""

import hashlib
import json
import os
import re
import shutil
import time
import uuid
import xml.etree.ElementTree as ET
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import NotRequired, TypedDict

from PIL import Image

HOME = Path(os.environ.get("SINGEASY_HISTORY") or Path.home() / ".local/share/singeasy/history")
A4_INCHES = 11.69  # how tall a page is


class Reading(TypedDict):
    """A piece as it comes from the reader."""

    title: str
    pages: list[int]
    xml: str
    printed: NotRequired[str]  # every word on its pages, once


class Correction(TypedDict):
    title: str
    xml: str


class Piece(TypedDict):
    """A piece in scan.json. What can be worked out again is added when it is first asked for."""

    title: str
    pages: list[int]
    version: str
    printed: NotRequired[str]
    earlier: NotRequired[list[str]]  # the versions before it was corrected
    look: NotRequired[str]
    composer: NotRequired[str]
    words: NotRequired[str]


class PieceWithMusic(Piece):
    xml: str


class Record(TypedDict):
    """scan.json"""

    name: str
    created: float
    pages: int
    pieces: list[Piece]
    digest: NotRequired[str]
    id: NotRequired[str]  # the name of its folder, not written in it


def new_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]


def folder(key: str) -> Path:
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}", key):
        raise KeyError(key)
    return HOME / key


def save(
    key: str, name: str, pages: list[Path], pieces: list[Reading], created: float | None = None,
    original: Path | None = None, digest: str = "",
) -> None:  # fmt: skip
    """Writes a scan, or writes it again after it was divided differently. pieces: title, pages, xml, printed.
    original: the PDF that was sent. digest: what the files sent look like, to know them when they come again."""
    target = folder(key)
    target.mkdir(parents=True, exist_ok=True)
    for i, page in enumerate(pages):
        if not (target / f"page{i:03}.jpg").exists():
            shutil.copyfile(page, target / f"page{i:03}.jpg")
    if original and not (target / "original.pdf").exists():
        shutil.copyfile(original, target / "original.pdf")
    for old in target.glob("piece*.musicxml"):
        old.unlink()
    for i, piece in enumerate(pieces):
        (target / f"piece{i:02}.musicxml").write_text(piece["xml"], encoding="utf-8")
    scan: Record = {
        "name": name,
        "created": created or time.time(),
        "pages": len(pages),
        "digest": digest,
        "pieces": [
            {"title": p["title"], "pages": p["pages"], "version": version(p["xml"]), "printed": p.get("printed", "")}
            for p in pieces
        ],
    }
    # Written last and in one go: a scan without it isn't listed.
    _write(target, scan)


def version(xml: str) -> str:
    return hashlib.sha256(xml.encode()).hexdigest()[:16]


def digest(files: list[Path]) -> str:
    """The same for the same files."""
    sums = []
    for path in files:
        with path.open("rb") as f:
            sums.append(hashlib.file_digest(f, "sha256").digest())
    return hashlib.sha256(b"".join(sums)).hexdigest()


def known(files_digest: str) -> str | None:
    """The scan of these same files, if they were sent before."""
    for path in HOME.glob("*/scan.json"):
        with suppress(KeyError, ValueError):
            if files_digest and load(path.parent.name).get("digest") == files_digest:
                return path.parent.name
    return None


def pdf(key: str) -> tuple[Path, str]:
    """The PDF that was sent, or one made of the pages, and a name for it."""
    scan, target = load(key), folder(key)
    name = scan["name"] or (scan["pieces"][0]["title"] if scan["pieces"] else "") or "Score"
    for ready in ("original.pdf", "pages.pdf"):
        if (target / ready).exists():
            return target / ready, name
    pages = sorted(target.glob("page*.jpg"))
    if not pages:
        raise KeyError(key)
    draft = target / f"{uuid.uuid4().hex}.new"
    with ExitStack() as after:
        after.callback(draft.unlink, missing_ok=True)
        first, *rest = [after.enter_context(Image.open(p)) for p in pages]
        first.save(draft, "PDF", save_all=True, append_images=rest, resolution=max(first.size) / A4_INCHES)
        draft.replace(target / "pages.pdf")
    return target / "pages.pdf", name


def look(pages: list[Path]) -> str:
    """The same for the same pages: a PDF is always drawn in the same way."""
    return hashlib.sha256(b"".join(hashlib.sha256(p.read_bytes()).digest() for p in pages)).hexdigest()[:24]


def remembered(pages: list[Path]) -> Correction | None:
    """The corrected piece on these pages, if somebody corrected it before: title, xml."""
    path = HOME.parent / "corrected" / f"{look(pages)}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def correct(key: str, number: int, xml: str, title: str = "", remember: bool = True) -> None:
    """A better reading of a piece. Devices replace their copy if it is still one of the earlier versions."""
    before = piece(key, number)
    old, title = before["xml"], title or before["title"]
    if remember:
        path = HOME.parent / "corrected" / f"{look([folder(key) / f'page{i:03}.jpg' for i in before['pages']])}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"title": title, "xml": xml}, ensure_ascii=False), encoding="utf-8")
    if old == xml:
        return
    scan = json.loads((folder(key) / "scan.json").read_text(encoding="utf-8"))
    entry = scan["pieces"][number]
    entry["earlier"] = [*entry.get("earlier", []), version(old)]
    entry["version"] = version(xml)
    entry["title"] = title
    entry.pop("words", None)
    (folder(key) / f"piece{number:02}.musicxml").write_text(xml, encoding="utf-8")
    _write(folder(key), scan)


def _write(target: Path, scan: Record) -> None:
    draft = target / "scan.json.new"
    written = {k: v for k, v in scan.items() if k != "id"}
    draft.write_text(json.dumps(written, ensure_ascii=False), encoding="utf-8")
    draft.replace(target / "scan.json")


def load(key: str) -> Record:
    try:
        scan: Record = json.loads((folder(key) / "scan.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise KeyError(key) from None
    scan["id"] = key
    return scan


def once(text: str) -> str:
    """Every word once."""
    return " ".join(dict.fromkeys(re.findall(r"\w{2,}", text.lower())))


def sung(xml: str) -> tuple[str, str]:
    """The composer and the words of a piece, every word once: what it can be searched by."""
    try:
        score = ET.fromstring(xml)
    except ET.ParseError:
        return "", ""
    composer = next((c.text or "" for c in score.iter("creator") if c.get("type") == "composer"), "")
    words = []
    for part in score.iter("part"):
        begun: dict[str, str] = {}  # by verse
        for lyric in part.iter("lyric"):
            verse = lyric.get("number", "1")
            word = begun.pop(verse, "") + " ".join(t.text or "" for t in lyric.iter("text"))
            if lyric.findtext("syllabic") in ("begin", "middle"):
                begun[verse] = word
            else:
                words.append(word)
    return composer.strip(), once(" ".join(words))


def _add_looks(scan: Record) -> None:
    """What the pages of every piece look like: by that a device knows its copy, also after a new scan.
    And what is sung in it. Both are kept, not to work them out every time."""
    if all("look" in p and "words" in p for p in scan["pieces"]):
        return
    target = folder(scan["id"])
    for n, p in enumerate(scan["pieces"]):
        p["look"] = look([target / f"page{i:03}.jpg" for i in p["pages"]])
        p["composer"], p["words"] = sung((target / f"piece{n:02}.musicxml").read_text(encoding="utf-8"))
    _write(target, scan)


def listing() -> list[Record]:
    found = []
    for path in HOME.glob("*/scan.json"):
        try:
            scan = load(path.parent.name)
        except (KeyError, ValueError):
            continue
        with suppress(OSError):
            _add_looks(scan)
        found.append(scan)
    return sorted(found, key=lambda s: s["created"], reverse=True)


def piece(key: str, number: int) -> PieceWithMusic:
    scan = load(key)
    if not 0 <= number < len(scan["pieces"]):
        raise KeyError(number)
    return {**scan["pieces"][number], "xml": (folder(key) / f"piece{number:02}.musicxml").read_text(encoding="utf-8")}


def delete(key: str) -> None:
    load(key)
    shutil.rmtree(folder(key))
