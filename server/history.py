"""Everything that was scanned, kept as plain files: the pages, and each piece as MusicXML.

    <folder>/<id>/scan.json, page000.jpg ..., piece00.musicxml ...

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
from contextlib import suppress
from pathlib import Path

HOME = Path(os.environ.get("SINGEASY_HISTORY") or Path.home() / ".local/share/singeasy/history")


def new_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]


def folder(key: str) -> Path:
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}", key):
        raise KeyError(key)
    return HOME / key


def save(key: str, name: str, pages: list[Path], pieces: list[dict], created: float | None = None) -> None:
    """Writes a scan, or writes it again after it was divided differently. pieces: title, pages, xml."""
    target = folder(key)
    target.mkdir(parents=True, exist_ok=True)
    for i, page in enumerate(pages):
        if not (target / f"page{i:03}.jpg").exists():
            shutil.copyfile(page, target / f"page{i:03}.jpg")
    for old in target.glob("piece*.musicxml"):
        old.unlink()
    for i, piece in enumerate(pieces):
        (target / f"piece{i:02}.musicxml").write_text(piece["xml"], encoding="utf-8")
    scan = {
        "name": name,
        "created": created or time.time(),
        "pages": len(pages),
        "pieces": [{"title": p["title"], "pages": p["pages"], "version": version(p["xml"])} for p in pieces],
    }
    # Written last and in one go: a scan without it isn't listed.
    _write(target, scan)


def version(xml: str) -> str:
    return hashlib.sha256(xml.encode()).hexdigest()[:16]


def look(pages: list[Path]) -> str:
    """The same for the same pages: a PDF is always drawn in the same way."""
    return hashlib.sha256(b"".join(hashlib.sha256(p.read_bytes()).digest() for p in pages)).hexdigest()[:24]


def remembered(pages: list[Path]) -> dict | None:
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
    (folder(key) / f"piece{number:02}.musicxml").write_text(xml, encoding="utf-8")
    _write(folder(key), scan)


def _write(target: Path, scan: dict) -> None:
    draft = target / "scan.json.new"
    draft.write_text(json.dumps(scan, ensure_ascii=False), encoding="utf-8")
    draft.replace(target / "scan.json")


def load(key: str) -> dict:
    try:
        return {"id": key, **json.loads((folder(key) / "scan.json").read_text(encoding="utf-8"))}
    except FileNotFoundError:
        raise KeyError(key) from None


def _add_looks(scan: dict) -> None:
    """What the pages of every piece look like: by that a device knows its copy, also after a new scan."""
    if all("look" in p for p in scan["pieces"]):
        return
    target = folder(scan["id"])
    for p in scan["pieces"]:
        p["look"] = look([target / f"page{i:03}.jpg" for i in p["pages"]])
    _write(target, {k: v for k, v in scan.items() if k != "id"})


def listing() -> list[dict]:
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


def piece(key: str, number: int) -> dict:
    scan = load(key)
    if not 0 <= number < len(scan["pieces"]):
        raise KeyError(number)
    return {**scan["pieces"][number], "xml": (folder(key) / f"piece{number:02}.musicxml").read_text(encoding="utf-8")}


def delete(key: str) -> None:
    load(key)
    shutil.rmtree(folder(key))
