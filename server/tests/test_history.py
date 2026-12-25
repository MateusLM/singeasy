import pytest
from fastapi.testclient import TestClient

import app as server
import history


@pytest.fixture
def kept(tmp_path):
    page = tmp_path / "page.jpg"
    page.write_bytes(b"picture")
    key = history.new_id()
    pieces = [{"title": "Santo", "pages": [0], "xml": "<a/>"}, {"title": "Glória", "pages": [1], "xml": "<b/>"}]
    history.save(key, "Missa", [page, page], pieces, 5.0)
    yield key
    if history.folder(key).exists():
        history.delete(key)


def test_history(kept):
    client = TestClient(server.app)
    found = next(s for s in client.get("/api/history").json() if s["id"] == kept)
    assert found["name"] == "Missa" and [p["title"] for p in found["pieces"]] == ["Santo", "Glória"]
    assert client.get(f"/api/history/{kept}/pieces/1").json()["xml"] == "<b/>"
    assert client.get(f"/api/history/{kept}/pages/1").content == b"picture"
    for wrong in (f"{kept}/pieces/2", f"{kept}/pages/7", "20260101-000000-00000000/pieces/0", "..%2f..%2fetc/pieces/0"):
        assert client.get(f"/api/history/{wrong}").status_code == 404
    assert client.delete(f"/api/history/{kept}").status_code == 200
    assert client.get(f"/api/history/{kept}/pieces/0").status_code == 404


def test_scanning_the_same_pages_again_finds_the_correction(kept, tmp_path):
    history.correct(kept, 0, "<by-hand/>", "Santo, Santo")
    page = tmp_path / "again.jpg"
    page.write_bytes(b"picture")
    assert history.remembered([page]) == {"title": "Santo, Santo", "xml": "<by-hand/>"}
    assert history.load(kept)["pieces"][0]["title"] == "Santo, Santo"
    page.write_bytes(b"another picture")
    assert history.remembered([page]) is None


def test_dividing_again_replaces_the_pieces(kept):
    history.save(kept, "Missa", [], [{"title": "Tudo", "pages": [0, 1], "xml": "<c/>"}], 5.0)
    assert [p["title"] for p in history.load(kept)["pieces"]] == ["Tudo"]
    assert len(list(history.folder(kept).glob("piece*"))) == 1 and len(list(history.folder(kept).glob("page*"))) == 2


def test_a_correction_remembers_the_earlier_version(kept):
    history.correct(kept, 1, "<better/>")
    first, second = history.load(kept)["pieces"]
    assert second["version"] == history.version("<better/>") and second["earlier"] == [history.version("<b/>")]
    assert "earlier" not in first and history.piece(kept, 1)["xml"] == "<better/>"


def test_a_piece_is_known_by_its_pages(kept):
    page = history.folder(kept) / "page000.jpg"
    listed = history.listing()[0]
    assert [p["look"] for p in listed["pieces"]] == [history.look([page])] * 2
    # kept, so that it isn't worked out every time, and still there after a correction
    history.correct(kept, 1, "<better/>")
    assert history.load(kept)["pieces"][1]["look"] == history.look([page])


@pytest.mark.parametrize("key", ["..", "../x", "", "20260101-000000-0000000g"])
def test_only_its_own_folders(key):
    with pytest.raises(KeyError):
        history.folder(key)
