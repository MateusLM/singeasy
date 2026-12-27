"""Singeasy's server: turns photos and PDFs into MusicXML, and serves the website."""

import gzip
import hmac
import json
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

from fastapi import APIRouter, FastAPI, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import history
import shares
from join import starts_piece
from reader import MAX_PAGES, Page, Reader, UnreadableFile, prepare, title_of, to_musicxml

SITE = Path(__file__).parent.parent / "web" / "dist"
MAX_BYTES = 60 * 1024 * 1024
KEEP_SECONDS = 60 * 60
REST_SECONDS = 5 * 60  # the reading models take gigabytes: let go of them when nobody is scanning
KEEP_FREE = 5 * 1024**3  # bytes of this disk that scans never take
MAX_WAITING = 20
# The Tailscale account of the owner, and the code everybody else gets in with. Without either, whoever reaches it may use it.
OWNER = os.environ.get("SINGEASY_OWNER", "")
CODE = os.environ.get("SINGEASY_CODE", "")
WRONG_CODES, WRONG_SECONDS = 20, 10 * 60  # so many from one address, in so much time
# Pages on other addresses that may use this reader, as in https://someone.github.io
SITES = os.environ.get("SINGEASY_SITES", "").split()


@dataclass
class Scan:
    folder: Path
    name: str = ""
    kept: str = field(default_factory=history.new_id)  # its place in the history
    digest: str = ""
    original: Path | None = None  # the PDF, when it was one
    known: str = ""  # the scan in the history with these same files
    state: str = "waiting"  # waiting, reading, done, failed, known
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


def same(a: str, b: str) -> bool:
    return secrets.compare_digest(a.encode(), b.encode())


def is_owner(request: Request) -> bool:
    """As told by Tailscale: its proxy adds the account and drops what a visitor wrote there.
    The server itself has to listen on this computer only, or anybody could write that header."""
    if not OWNER:
        return not CODE
    # Visitors from the internet have no account.
    return "tailscale-funnel-request" not in request.headers and same(request.headers.get("tailscale-user-login", ""), OWNER)


def plain(code: str) -> str:
    """However it was typed: spaces, dashes and capitals don't matter."""
    return re.sub(r"[\W_]", "", code).lower()


wrong: dict[str, list[float]] = {}  # when an address sent wrong codes

# A download is a plain link, which can't carry the code: it carries a ticket for that one PDF instead.
SECRET = secrets.token_bytes(32)


def ticket(key: str) -> str:
    return hmac.new(SECRET, key.encode(), "sha256").hexdigest()[:32]


def refusal(request: Request) -> tuple[int, str] | None:
    """Why this visitor may not come in."""
    origin = request.headers.get("origin", "")
    # Other websites open in the same browser have no business here.
    if origin and origin not in SITES and urlsplit(origin).netloc != request.headers.get("host", ""):
        return 403, "This website may not use this reader."
    if is_owner(request):
        return None
    if not CODE:
        return 403, "This reader belongs to another Tailscale account."
    link = re.fullmatch(r"/api/history/([^/]+)/pdf", request.url.path)
    if link and same(request.query_params.get("ticket", ""), ticket(link[1])):
        return None
    if request.method == "GET" and re.fullmatch(r"/api/shared/[^/]+", request.url.path):
        return None  # the link is the permission to hear that song
    code = plain(request.headers.get("x-singeasy-code", ""))
    if not code:
        return 401, "The library opens with the code of your choir."
    # Tailscale's proxy writes the address; what a visitor wrote there is dropped.
    address = request.headers.get("x-forwarded-for", "") or (request.client.host if request.client else "")
    now = time.time()
    for a in [a for a, times in wrong.items() if now - times[-1] > WRONG_SECONDS]:
        wrong.pop(a, None)
    recent = [t for t in wrong.get(address, []) if now - t < WRONG_SECONDS]
    if len(recent) >= WRONG_CODES:
        return 429, "Too many wrong codes. Wait ten minutes and try again."
    if not same(code, plain(CODE)):
        wrong[address] = [*recent, now]
        return 401, "That code isn’t right. Check it and try again."
    return None


app = FastAPI(title="Singeasy", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
api = APIRouter(prefix="/api")


@app.middleware("http")
async def door(request: Request, call_next):
    """Before anything else, so that a stranger's files are never even received."""
    if request.url.path.startswith("/api"):
        if no := refusal(request):
            return JSONResponse({"detail": no[1]}, no[0])
        if request.method == "POST":
            length = request.headers.get("content-length", "")
            if not length.isdigit():
                return JSONResponse({"detail": "The size of the files is missing."}, 411)
            if int(length) > MAX_BYTES + (1 << 20):
                return JSONResponse({"detail": TOO_BIG}, 413)
    return await call_next(request)


TOO_BIG = "These files are too big. Send at most 60 MB at a time."
if SITES:
    app.add_middleware(
        CORSMiddleware, allow_origins=SITES, allow_methods=["GET", "POST", "DELETE"], allow_headers=["Content-Type", "X-Singeasy-Code"],
    )  # fmt: skip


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
    corrected = history.remembered([scan.folder / f"page{page:03}.jpg"])
    return corrected["title"] if corrected else ""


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
        pieces.append({"title": title, "pages": group, "xml": known["xml"] if known else to_musicxml(pages),
                       "printed": history.once(" ".join(t.text for p in pages for t in p.texts))})  # fmt: skip
    history.save(scan.kept, scan.name, sorted(scan.folder.glob("page*.jpg")), pieces, scan.created, scan.original, scan.digest)
    return pieces


def work(scan: Scan, files: list[Path]) -> None:
    global reader
    try:
        # A whole choir may send the same booklet: it was perhaps read while this one waited.
        if known := history.known(scan.digest):
            scan.known, scan.state = known, "known"
            return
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
        if scan.state in ("done", "failed", "known") and time.time() - scan.created > KEEP_SECONDS:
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
    if sum(s.state == "waiting" for s in scans.values()) >= MAX_WAITING:
        raise HTTPException(503, "Many scores are waiting to be read. Try again later.")
    if shutil.disk_usage(tempfile.gettempdir()).free < KEEP_FREE or shutil.disk_usage(Path.home()).free < KEEP_FREE:
        raise HTTPException(507, "The library is full. Ask the person who runs it to make room.")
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
                    raise HTTPException(413, TOO_BIG)
                out.write(chunk)
        saved.append(path)
    key = uuid.uuid4().hex
    scans[key] = scan = Scan(folder, re.sub(r"[_\s]+", " ", name).strip()[:200], digest=history.digest(saved))
    if len(saved) == 1:
        with saved[0].open("rb") as f:
            scan.original = saved[0] if b"%PDF-" in f.read(1024) else None
    if known := history.known(scan.digest):
        scan.known, scan.state = known, "known"
        return {"id": key}
    queue.submit(work, scan, saved)
    return {"id": key}


@api.get("/scans/{key}")
def status(key: str) -> dict:
    s = get(key)
    music = [(i, p) for i, p in enumerate(s.found) if p]
    return {
        "state": s.state, "pages": s.pages, "done": s.done, "error": s.error, "known": s.known,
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


def small(request: Request, data: list | dict) -> Response:
    """Pressed together, for a phone on the way to a rehearsal."""
    body, headers = json.dumps(data, ensure_ascii=False).encode(), {"Vary": "Accept-Encoding"}
    if "gzip" in request.headers.get("accept-encoding", ""):
        body, headers["Content-Encoding"] = gzip.compress(body, 6), "gzip"
    return Response(body, media_type="application/json", headers=headers)


class Song(BaseModel):
    title: str = Field(max_length=300)
    xml: str = Field(max_length=8_000_000, pattern="<score-")
    settings: dict = {}  # tempo, names of the voices and so on


@api.post("/shared")
def share(song: Song) -> dict:
    if len(json.dumps(song.settings)) > 50_000:
        raise HTTPException(413, "This song has too many settings to share.")
    if shutil.disk_usage(Path.home()).free < KEEP_FREE:
        raise HTTPException(507, "The library is full. Ask the person who runs it to make room.")
    return {"id": shares.add(song.model_dump())}


UNSHARED = "This link doesn’t work any more. Ask for a new one."


@api.get("/shared/{key}")
def shared(key: str, request: Request) -> Response:
    try:
        return small(request, shares.get(key))
    except KeyError:
        raise HTTPException(404, UNSHARED) from None


@api.delete("/shared/{key}")
def unshare(key: str) -> dict:
    try:
        shares.remove(key)
    except KeyError:
        raise HTTPException(404, UNSHARED) from None
    return {}


@api.get("/history")
def past(request: Request) -> Response:
    """The library. Everybody adds to it; only the owner takes away."""
    owner = is_owner(request)
    found = [
        {**{k: v for k, v in s.items() if k != "digest"}, "pdf": f"/api/history/{s['id']}/pdf?ticket={ticket(s['id'])}", "deletable": owner}
        for s in history.listing()
    ]
    return small(request, found)


@api.get("/history/{key}/pdf")
def past_pdf(key: str) -> FileResponse:
    try:
        path, name = history.pdf(key)
    except KeyError:
        raise HTTPException(404, GONE) from None
    return FileResponse(path, media_type="application/pdf", filename=re.sub(r'[\\/:*?"<>|\x00-\x1f\s]+', " ", name).strip() + ".pdf")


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
def delete_past(key: str, request: Request) -> dict:
    if not is_owner(request):
        raise HTTPException(403, "Only the person who runs this library can delete from it.")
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
    if scan.state in ("done", "failed", "known"):
        scans.pop(key, None)
        shutil.rmtree(scan.folder, ignore_errors=True)
    return {}


app.include_router(api)
if SITE.is_dir():
    app.mount("/", StaticFiles(directory=SITE, html=True))
