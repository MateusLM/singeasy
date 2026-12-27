import io
import multiprocessing
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import app as server


@pytest.fixture(scope="module")
def client():
    with TestClient(server.app) as c:
        yield c


def finish(client, key):
    for _ in range(120):
        s = client.get(f"/api/scans/{key}").json()
        if s["state"] in ("done", "failed"):
            return s
        time.sleep(0.5)
    raise AssertionError("the scan never finished")


def send(client, *files):
    r = client.post("/api/scans", files=[("files", f) for f in files])
    assert r.status_code == 200
    return r.json()["id"]


def test_a_file_that_is_not_a_picture(client):
    s = finish(client, send(client, ("../../evil.jpg", b"hello", "image/jpeg")))
    assert s["state"] == "failed" and "can’t be opened" in s["error"]


def test_a_broken_pdf(client):
    s = finish(client, send(client, ("a.pdf", b"%PDF-1.4 nothing here", "application/pdf")))
    assert s["state"] == "failed" and "PDF" in s["error"]


def test_a_page_without_music_and_rest_afterwards(client, monkeypatch):
    monkeypatch.setattr(server, "REST_SECONDS", 1)
    out = io.BytesIO()
    Image.new("RGB", (1200, 1600), "white").save(out, "PNG")
    key = send(client, ("blank.png", out.getvalue(), "image/png"))
    s = finish(client, key)
    assert s["state"] == "failed" and "No staves" in s["error"]
    assert client.get(f"/api/scans/{key}/pages/0").headers["content-type"] == "image/jpeg"
    client.delete(f"/api/scans/{key}")
    assert client.get(f"/api/scans/{key}").status_code == 404
    assert multiprocessing.active_children()
    time.sleep(3)
    assert server.reader is None and not multiprocessing.active_children()
    # and it wakes up again
    assert "No staves" in finish(client, send(client, ("blank.png", out.getvalue(), "image/png")))["error"]


def test_only_the_owner_and_known_websites(client, monkeypatch):
    def ask(**headers):
        return client.get("/api/scans/x", headers={k.replace("_", "-"): v for k, v in headers.items()}).status_code

    assert ask() == 404  # allowed in, but there is no such scan
    assert ask(origin="http://testserver") == 404
    assert ask(origin="https://evil.example") == 403
    monkeypatch.setattr(server, "SITES", ["https://me.github.io"])
    assert ask(origin="https://me.github.io") == 404
    monkeypatch.setattr(server, "OWNER", "me@example.com")
    assert ask() == ask(tailscale_user_login="you@example.com") == 403
    assert ask(tailscale_user_login="me@example.com") == 404


def test_the_choir_code(client, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "OWNER", "me@example.com")
    monkeypatch.setattr(server, "CODE", "abcde-fghjk")
    monkeypatch.setattr(server, "guesses", server.Guesses(most=20, seconds=600))
    page = tmp_path / "page.jpg"
    Image.new("RGB", (210, 297), "white").save(page)
    key = server.history.new_id()
    server.history.save(key, "Missa", [page], [{"title": "Santo", "pages": [0], "xml": "<a/>"}], digest="secret")

    def ask(path="/api/history", method="GET", **headers):
        return client.request(method, path, headers={k.replace("_", "-"): v for k, v in headers.items()})

    try:
        assert ask().status_code == ask(x_singeasy_code="abcde").status_code == 401
        listed = next(s for s in ask(x_singeasy_code="ABCDE fghjk").json() if s["id"] == key)
        assert listed["deletable"] is False and "digest" not in listed
        # Its link works by itself, for that PDF only
        assert ask(listed["pdf"]).content.startswith(b"%PDF-")
        assert ask(listed["pdf"][:-1]).status_code == 401
        assert ask(listed["pdf"].replace(key, server.history.new_id())).status_code == 401
        assert ask(f"/api/history/{key}/pages/0?" + listed["pdf"].split("?")[1]).status_code == 401
        # The choir doesn't delete, nor does somebody on the internet who claims to be the owner
        assert ask(f"/api/history/{key}", "DELETE", x_singeasy_code="abcdefghjk").status_code == 403
        assert ask(tailscale_user_login="me@example.com", tailscale_funnel_request="?1").status_code == 401
        assert next(s for s in ask(tailscale_user_login="me@example.com").json() if s["id"] == key)["deletable"] is True
        # Guessing ends soon, for that address only
        for _ in range(server.guesses.most):
            assert ask(x_singeasy_code="guess", x_forwarded_for="6.6.6.6").status_code == 401
        assert ask(x_singeasy_code="abcdefghjk", x_forwarded_for="6.6.6.6").status_code == 429
        assert ask(x_singeasy_code="abcdefghjk", x_forwarded_for="7.7.7.7").status_code == 200
    finally:
        server.history.delete(key)


def test_files_that_are_too_big_or_from_strangers_are_not_received(client, monkeypatch):
    received = []
    monkeypatch.setattr(server.history, "digest", lambda files: received.append(files) or "")
    monkeypatch.setattr(server, "MAX_BYTES", 1000 - (1 << 20))
    assert client.post("/api/scans", files=[("files", ("a.pdf", b"x" * 2000))]).status_code == 413
    assert client.post("/api/scans", content=iter([b"x"])).status_code == 411
    monkeypatch.setattr(server, "CODE", "abc")
    assert client.post("/api/scans", files=[("files", ("a.pdf", b"x"))]).status_code == 401
    assert not received


def test_the_same_files_are_read_once(client, tmp_path):
    page, sent = tmp_path / "page.jpg", tmp_path / "sent.pdf"
    page.write_bytes(b"picture")
    sent.write_bytes(b"%PDF-1.4 the same booklet")
    key = server.history.new_id()
    server.history.save(
        key, "Missa", [page], [{"title": "Santo", "pages": [0], "xml": "<a/>"}], digest=server.history.digest([sent])
    )
    try:
        s = client.get(f"/api/scans/{send(client, ('other name.pdf', sent.read_bytes(), 'application/pdf'))}").json()
        assert s["state"] == "known" and s["known"] == key
    finally:
        server.history.delete(key)
