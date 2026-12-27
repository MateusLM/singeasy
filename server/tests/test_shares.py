import pytest
from fastapi.testclient import TestClient

import app as server
import shares

CODE = {"X-Singeasy-Code": "abc"}
SONG = {"title": "Santo", "xml": "<score-partwise/>", "settings": {"tempo": 80}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(shares, "HOME", tmp_path / "shared")
    monkeypatch.setattr(server, "OWNER", "me@example.com")
    monkeypatch.setattr(server, "CODE", "abc")
    monkeypatch.setattr(server, "guesses", server.Guesses(most=20, seconds=600))
    return TestClient(server.app)


def test_a_link_opens_that_song_and_nothing_else(client):
    assert client.post("/api/shared", json=SONG).status_code == 401  # only the choir shares
    key = client.post("/api/shared", json=SONG, headers=CODE).json()["id"]
    assert client.get(f"/api/shared/{key}").json() == SONG
    # an old code in the browser is no obstacle
    assert client.get(f"/api/shared/{key}", headers={"X-Singeasy-Code": "old"}).status_code == 200
    for path in ("/api/history", "/api/shared", f"/api/shared/{key}/x"):
        assert client.get(path).status_code == 401
    assert client.get(f"/api/shared/{key}", headers={"Origin": "https://evil.example"}).status_code == 403


def test_the_same_song_keeps_its_link(client):
    key = client.post("/api/shared", json=SONG, headers=CODE).json()["id"]
    assert client.post("/api/shared", json=SONG, headers=CODE).json()["id"] == key
    assert client.post("/api/shared", json={**SONG, "title": "Glória"}, headers=CODE).json()["id"] != key


def test_a_link_can_be_taken_back(client):
    key = client.post("/api/shared", json=SONG, headers=CODE).json()["id"]
    assert client.delete(f"/api/shared/{key}").status_code == 401
    assert client.delete(f"/api/shared/{key}", headers=CODE).status_code == 200
    assert client.get(f"/api/shared/{key}").status_code == 404
    assert client.delete(f"/api/shared/{key}", headers=CODE).status_code == 404


@pytest.mark.parametrize("key", ["x", "*" * 16, "..%2f..%2fscan", "a" * 16])
def test_only_real_links(client, key):
    client.post("/api/shared", json=SONG, headers=CODE)
    assert client.get(f"/api/shared/{key}").status_code in (401, 404)


def test_only_music(client):
    assert client.post("/api/shared", json={**SONG, "xml": "hello"}, headers=CODE).status_code == 422
