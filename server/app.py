"""Singeasy's server: turns photos and PDFs into MusicXML, and serves the website."""

import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import history
from join import starts_piece
from reader import MAX_PAGES, Page, Reader, UnreadableFile, prepare, title_of, to_musicxml

SITE = Path(__file__).parent.parent / "web" / "dist"
MAX_BYTES = 60 * 1024 * 1024
KEEP_SECONDS = 60 * 60
REST_SECONDS = 5 * 60  # the reading models take gigabytes: let go of them when nobody is scanning
# The Tailscale account that may use this reader; without it, everybody who can reach it may
OWNER = os.environ.get("SINGEASY_OWNER", "")
# Pages on other addresses that may use this reader, as in https://someone.github.io
SITES = os.environ.get("SINGEASY_SITES", "").split()


@dataclass
class Scan:
    folder: Path
    name: str = ""
    kept: str = field(default_factory=history.new_id)  # its place in the history
    state: str = "waiting"  # waiting, reading, done, failed
    pages: int = 0
    done: int = 0
    found: list[Page | None] = field(default_factory=list)
    error: str = ""
    created: float = field(default_factory=time.time)


scans: dict[str, Scan] = {}
queue = ThreadPoolExecutor(1)  # one score at a time; its pages already use several cores
reader: Reader | None = None
last_used = 0.0
lock = threading.Lock()


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    queue.shutdown(wait=False, cancel_futures=True)
    if reader:
        reader.close()
    for scan in scans.values():
        shutil.rmtree(scan.folder, ignore_errors=True)


def check_visitor(
    origin: str = Header(""), host: str = Header(""), tailscale_user_login: str = Header("")
) -> None:
    """Only the owner, as told by Tailscale: its proxy adds the account and drops what a visitor wrote there.
    The server itself has to listen on this computer only, or anybody could write that header."""
    if OWNER and not secrets.compare_digest(tailscale_user_login.encode(), OWNER.encode()):
        raise HTTPException(403, "This reader belongs to another Tailscale account.")
    # Other websites open in the same browser have no business here.
    if origin and origin not in SITES and urlsplit(origin).netloc != host:
        raise HTTPException(403, "This website may not use this reader.")


app = FastAPI(title="Singeasy", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
api = APIRouter(prefix="/api", dependencies=[Depends(check_visitor)])
if SITES:
    app.add_middleware(CORSMiddleware, allow_origins=SITES, allow_methods=["GET", "POST", "DELETE"], allow_headers=["Content-Type"])


def rest() -> None:
    global reader
    if reader and time.time() - last_used >= REST_SECONDS:
        reader.close()
        reader = None


def rest_later() -> None:
    global last_used
    last_used = time.time()
    # Through the queue, so that it never happens during a scan.
    timer = threading.Timer(REST_SECONDS + 0.1, lambda: queue.submit(rest))
    timer.daemon = True
    timer.start()


def known_title(scan: Scan, page: int) -> str:
    known = history.remembered([scan.folder / f"page{page:03}.jpg"])
    return known["title"] if known else ""


def keep(scan: Scan, starts: list[int], titles: list[str]) -> list[dict]:
    """Divides the pages into pieces and puts them in the history."""
    groups: list[list[int]] = []
    for i, page in enumerate(scan.found):
        if page:
            if not groups or i in starts:
                groups.append([])
            groups[-1].append(i)
    pieces = []
    for k, group in enumerate(groups):
        pages = [p for i in group if (p := scan.found[i])]
        title = titles[k].strip() if k < len(titles) else title_of(pages[0])
        if not title:
            title = (scan.name or "Untitled piece") if len(groups) == 1 else f"Page {group[0] + 1}"
        known = history.remembered([scan.folder / f"page{i:03}.jpg" for i in group])
        if known and not (k < len(titles) and titles[k].strip()):
            title = known["title"]
        pieces.append({"title": title, "pages": group, "xml": known["xml"] if known else to_musicxml(pages)})
    history.save(scan.kept, scan.name, sorted(scan.folder.glob("page*.jpg")), pieces, scan.created)
    return pieces


def work(scan: Scan, files: list[Path]) -> None:
    global reader
    try:
        scan.state = "reading"
        pages = prepare(files, scan.folder)
        scan.pages = len(pages)
        with lock:
            reader = reader or Reader()

        def progress(done: int) -> None:
            scan.done = done

        scan.found = reader.read(pages, progress)
        keep(scan, [i for i, p in enumerate(scan.found) if p and starts_piece(p)], [])
        scan.state = "done"
    except UnreadableFile as e:
        scan.state, scan.error = "failed", str(e)
    except Exception as e:  # noqa: BLE001 - the user has to hear about it, whatever it was
        import traceback

        traceback.print_exc()
        reader = None  # a crashed worker breaks its whole pool
        scan.state, scan.error = "failed", f"The page could not be read ({type(e).__name__}). Try a sharper photo."
    finally:
        rest_later()


def forget_old() -> None:
    for key, scan in list(scans.items()):
        if scan.state in ("done", "failed") and time.time() - scan.created > KEEP_SECONDS:
            scans.pop(key, None)
            shutil.rmtree(scan.folder, ignore_errors=True)


def get(key: str) -> Scan:
    if key not in scans:
        raise HTTPException(404, "This scan is no longer here. Send the pages again.")
    return scans[key]


@api.post("/scans")
def create(files: list[UploadFile]) -> dict:
    forget_old()
    if len(files) > MAX_PAGES:
        raise HTTPException(413, f"Send at most {MAX_PAGES} pages at a time.")
    folder = Path(tempfile.mkdtemp(prefix="singeasy-"))
    name = Path(files[0].filename or "").stem if len(files) == 1 and (files[0].filename or "").lower().endswith(".pdf") else ""
    saved, total = [], 0
    for i, upload in enumerate(files):
        path = folder / f"upload{i:03}"  # never the name the browser sent
        with path.open("wb") as out:
            while chunk := upload.file.read(1 << 20):
                total += len(chunk)
                if total > MAX_BYTES:
                    shutil.rmtree(folder, ignore_errors=True)
                    raise HTTPException(413, "These files are too big. Send at most 60 MB at a time.")
                out.write(chunk)
        saved.append(path)
    key = uuid.uuid4().hex
    scans[key] = scan = Scan(folder, re.sub(r"[_\s]+", " ", name).strip()[:200])
    queue.submit(work, scan, saved)
    return {"id": key}


@api.get("/scans/{key}")
def status(key: str) -> dict:
    s = get(key)
    music = [(i, p) for i, p in enumerate(s.found) if p]
    return {
        "state": s.state, "pages": s.pages, "done": s.done, "error": s.error,
        "music": [
            {"page": i, "starts": k == 0 or starts_piece(p), "title": known_title(s, i) or title_of(p)}
            for k, (i, p) in enumerate(music)
        ],
    }  # fmt: skip


class Division(BaseModel):
    starts: list[int]  # the pages on which a piece begins
    titles: list[str] = []


@api.post("/scans/{key}/pieces")
def pieces(key: str, division: Division) -> dict:
    """The music, divided into pieces."""
    s = get(key)
    if s.state != "done":
        raise HTTPException(409, "These pages are still being read.")
    return {"id": s.kept, "pieces": keep(s, division.starts, division.titles)}


GONE = "This scan is no longer in the history."


@api.get("/history")
def past() -> list[dict]:
    return history.listing()


@api.get("/history/{key}/pieces/{number}")
def past_piece(key: str, number: int) -> dict:
    try:
        return history.piece(key, number)
    except KeyError:
        raise HTTPException(404, GONE) from None


@api.get("/history/{key}/pages/{number}")
def past_page(key: str, number: int) -> FileResponse:
    try:
        path = history.folder(key) / f"page{number:03}.jpg"
    except KeyError:
        raise HTTPException(404, GONE) from None
    if not path.is_file():
        raise HTTPException(404, GONE)
    return FileResponse(path, media_type="image/jpeg")


@api.delete("/history/{key}")
def delete_past(key: str) -> dict:
    try:
        history.delete(key)
    except KeyError:
        raise HTTPException(404, GONE) from None
    return {}


@api.get("/scans/{key}/pages/{number}")
def page(key: str, number: int) -> FileResponse:
    path = get(key).folder / f"page{number:03}.jpg"
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg")


@api.delete("/scans/{key}")
def delete(key: str) -> dict:
    scan = get(key)
    if scan.state in ("done", "failed"):
        scans.pop(key, None)
        shutil.rmtree(scan.folder, ignore_errors=True)
    return {}


app.include_router(api)
if SITE.is_dir():
    app.mount("/", StaticFiles(directory=SITE, html=True))
