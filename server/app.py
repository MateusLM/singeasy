"""Singeasy's server: turns photos and PDFs into MusicXML, and serves the website."""

import os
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

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from join import starts_piece
from reader import MAX_PAGES, Page, Reader, UnreadableFile, prepare, title_of, to_musicxml

SITE = Path(__file__).parent.parent / "web" / "dist"
MAX_BYTES = 60 * 1024 * 1024
KEEP_SECONDS = 60 * 60
REST_SECONDS = 5 * 60  # the reading models take gigabytes: let go of them when nobody is scanning
KEY = os.environ.get("SINGEASY_KEY", "")
# Pages on other addresses that may use this reader, as in https://someone.github.io
SITES = os.environ.get("SINGEASY_SITES", "").split()


@dataclass
class Scan:
    folder: Path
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


def check_key(x_key: str = Header("")) -> None:
    """Reading takes a lot of computing: on the internet, set SINGEASY_KEY so that not everybody can use it."""
    if KEY and not secrets.compare_digest(x_key.encode(), KEY.encode()):
        raise HTTPException(401, "The reader did not accept the key in its address.")


app = FastAPI(title="Singeasy", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
api = APIRouter(prefix="/api", dependencies=[Depends(check_key)])
if SITES:
    app.add_middleware(CORSMiddleware, allow_origins=SITES, allow_methods=["GET", "POST", "DELETE"], allow_headers=["X-Key", "Content-Type"])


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
    scans[key] = scan = Scan(folder)
    queue.submit(work, scan, saved)
    return {"id": key}


@api.get("/scans/{key}")
def status(key: str) -> dict:
    s = get(key)
    music = [(i, p) for i, p in enumerate(s.found) if p]
    return {
        "state": s.state, "pages": s.pages, "done": s.done, "error": s.error,
        "music": [
            {"page": i, "starts": k == 0 or starts_piece(p), "title": title_of(p)} for k, (i, p) in enumerate(music)
        ],
    }  # fmt: skip


class Division(BaseModel):
    starts: list[int]  # the pages on which a piece begins


@api.post("/scans/{key}/pieces")
def pieces(key: str, division: Division) -> list[dict]:
    """The music, divided into pieces."""
    s = get(key)
    if s.state != "done":
        raise HTTPException(409, "These pages are still being read.")
    groups: list[list[int]] = []
    for i, page in enumerate(s.found):
        if page:
            if not groups or i in division.starts:
                groups.append([])
            groups[-1].append(i)
    return [{"pages": g, "xml": to_musicxml([s.found[i] for i in g])} for g in groups]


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
