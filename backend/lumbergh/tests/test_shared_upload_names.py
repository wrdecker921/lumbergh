"""Uploads never land on each other, and their names are safe to paste as a path."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    from lumbergh.main import app

    return TestClient(app)


@pytest.fixture
def shared_dir(temp_dir, monkeypatch):
    d = temp_dir / "shared"
    d.mkdir()
    monkeypatch.setattr("lumbergh.routers.shared.SHARED_DIR", d)
    return d


def _upload(client, name: str, content: bytes) -> str:
    r = client.post("/api/shared/upload", files={"file": (name, content, "image/png")})
    assert r.status_code == 200
    return r.json()["name"]


def test_pictures_uploaded_in_the_same_second_are_both_kept(client, shared_dir):
    contents = [b"one", b"two", b"three"]
    names = [_upload(client, "image.png", c) for c in contents]
    assert [(shared_dir / n).read_bytes() for n in names] == contents


@pytest.mark.parametrize(
    ("sent", "suffix"),
    [("a.PNG", ".png"), ("a.p n;g", ".png"), ("a.$(x)", ".x"), ("a.;", ".png"), ("a", ".png")],
)
def test_the_extension_keeps_only_letters_and_numbers(client, shared_dir, sent, suffix):
    name = _upload(client, sent, b"x")
    assert name.endswith(suffix)
    assert name.count(".") == 1
    assert (shared_dir / name).exists()
