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
