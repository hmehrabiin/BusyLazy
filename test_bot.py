import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from api import index as bot

msg = {"chat": {"id": -2}, "message_id": 41, "caption": "https://instagram.com/reel/Ab_cd12/?igsh=x"}


def test_links():
    assert bot.codes(msg) == ["Ab_cd12"]
    assert bot.codes({"text": "fakeinstagram.com/p/123456"}) == []
    assert bot.codes({"entities": [{"type":"text_link","url":"https://www.instagram.com/p/abcdef/"}]}) == ["abcdef"]


def test_hook(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", "test")
    client = TestClient(bot.app)
    assert client.post("/api", json={}).status_code == 403
    seen = []
    monkeypatch.setattr(bot, "process", seen.append)
    for is_bot in [True, False]:
        client.post("/api", headers={"X-Telegram-Bot-Api-Secret-Token":"test"},
                    json={"message": dict(msg, **{"from":{"is_bot":is_bot}})})
    assert len(seen) == 1


@pytest.mark.parametrize("fail", [True, False])
def test_album(monkeypatch, fail):
    paths, calls = [], []
    def download(url, path, video):
        paths.append(path)
        path.write_bytes(b"test")

    def post(url, data, files, timeout):
        calls.append((url.split("/")[-1], data, len(files)))
        return type("Response", (), {"ok": not fail, "json": lambda self: {"ok": True}})()

    monkeypatch.setenv("BOT_TOKEN", "test")
    monkeypatch.setattr(bot, "download", download)
    monkeypatch.setattr(bot, "media", lambda code: [(True,"x"), (False,"y")]*5+[(True,"z")])
    monkeypatch.setattr(bot.requests, "post", post)
    bot.process(msg)
    assert calls[0][0] == "sendMediaGroup" and calls[0][2] == 10
    assert json.loads(calls[0][1]["reply_parameters"])["message_id"] == 41
    assert paths and all(not p.parent.exists() for p in paths)
    if not fail:
        assert calls[1][0] == "sendVideo"
