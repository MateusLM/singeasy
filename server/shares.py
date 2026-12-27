"""Songs that somebody shared with a link: whoever has the link can hear that one, without the code of the choir.

<folder>/<digest>.<id>.json, with the title, the music and how it was set
"""

import hashlib
import json
import re
import secrets
from pathlib import Path
from typing import Any, TypedDict

import history

HOME = history.HOME.parent / "shared"


class Shared(TypedDict):
    title: str
    xml: str
    settings: dict[str, Any]  # tempo, names of the voices and so on


def add(song: Shared) -> str:
    """The id of the link. It can't be guessed; the same song keeps the one it has."""
    text = json.dumps(song, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(text.encode()).hexdigest()[:24]
    if there := next(HOME.glob(f"{digest}.*.json"), None):
        return there.name.split(".")[1]
    key = secrets.token_urlsafe(12)
    HOME.mkdir(parents=True, exist_ok=True)
    draft = HOME / f"{key}.new"
    draft.write_text(text, encoding="utf-8")
    draft.replace(HOME / f"{digest}.{key}.json")
    return key


def _find(key: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{16}", key):
        raise KeyError(key)
    if found := next(HOME.glob(f"*.{key}.json"), None):
        return found
    raise KeyError(key)


def get(key: str) -> Shared:
    return json.loads(_find(key).read_text(encoding="utf-8"))


def remove(key: str) -> None:
    _find(key).unlink()
