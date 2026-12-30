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


def test_x(monkeypatch):
    calls = []
    monkeypatch.setattr(bot.social, "fetch", lambda url: type("Result", (), {"json": lambda self: {
        "tweet": {"author": {"screen_name":"abc"}, "text":"Test", "media":{"all":[
            {"type":kind, "url":"https://video.twimg.com/test.mp4"} for kind in ("video","gif")]}}
    }})())
    monkeypatch.setattr(bot, "publish", lambda message, items, caption: calls.append((items, caption)))
    bot.process(dict(msg, caption="x.com/abc/status/123 twitter.com/abc/status/123"))
    assert len(calls) == 1 and len(calls[0][0]) == 2 and "@abc" in calls[0][1]
    assert not bot.social.X.search("evilx.com/abc/status/123")


@pytest.mark.parametrize("kind", ["photo", "video", "pdf", "text"])
def test_linkedin(monkeypatch, kind):
    from types import SimpleNamespace
    data = {"@type":"SocialMediaPosting", "articleBody":"Hello"}
    html = ""
    if kind == "photo":
        data["image"] = [{"url":"https://media.licdn.com/a.jpg"}]*2
    if kind == "video":
        html = """<video data-sources='[{"type":"video/mp4","src":"https://media.licdn.com/v.mp4"}]'></video>"""
    if kind == "pdf":
        html = '<a href="https://media.licdn.com/a.pdf"></a>'
    html += '<script type="application/ld+json">' + json.dumps(data) + '</script>'
    monkeypatch.setattr(bot.social,"fetch",lambda url: SimpleNamespace(content=html))
    monkeypatch.setattr(bot,"download",lambda url,path,video,external: path.write_bytes(b"%PDF-1"))
    calls = []
    monkeypatch.setattr(bot,"send",lambda message,method,*args,**data: calls.append(method))
    bot.process(dict(msg,caption="https://www.linkedin.com/posts/name_activity-1234567890123456789-test?utm_source=x"))
    assert calls == [{"photo":"sendMediaGroup","video":"sendVideo","pdf":"sendDocument","text":"sendMessage"}[kind]]


def test_instagram_first(monkeypatch):
    calls = []
    monkeypatch.setattr(bot, "media", lambda code: [(False,code)])
    monkeypatch.setattr(bot, "publish", lambda message, items: calls.append(items))
    monkeypatch.setattr(bot.social, "x_post", lambda key: (_ for _ in ()).throw(ValueError()))
    monkeypatch.setattr(bot,"send",lambda message,method,**kwargs: calls.append(method))
    bot.process(dict(msg,caption="x.com/a/status/123 "+msg["caption"]))
    assert calls == [[(False,"Ab_cd12")],"sendMessage"]


@pytest.mark.parametrize("url", ["http://pbs.twimg.com/test", "https://media.licdn.com.evil.org", "https://localhost"])
def test_untrusted_media(url):
    with pytest.raises(ValueError):
        bot.social.validate(url)


def test_short_post(monkeypatch):
    from types import SimpleNamespace
    calls = []

    def get(url, timeout, allow_redirects):
        assert not allow_redirects
        calls.append(url)
        if len(calls) == 1:
            return SimpleNamespace(status_code=302, headers={
                "Location": "https://www.linkedin.com/posts/demo_activity-1234567890123456789-abc?trk=test"})
        return SimpleNamespace(status_code=200, content=b'<script type="application/ld+json">{"@type":"SocialMediaPosting","articleBody":"Hello"}</script>')

    monkeypatch.setattr(bot.requests, "get", get)
    replies = []
    monkeypatch.setattr(bot, "send", lambda m, method, **kw: replies.append(kw["text"]))
    short = "https://lnkd.in/p/Ab9M-x-C"
    bot.process(dict(msg, caption=short+"?trk=123", caption_entities=[{"type":"text_link","url":short}]))
    assert calls == [short, "https://www.linkedin.com/posts/demo_activity-1234567890123456789-abc"]
    assert len(replies) == 1 and "Hello" in replies[0]


@pytest.mark.parametrize("target", ["https://example.org/posts/x", "https://www.linkedin.com.evil.org/posts/x", "http://127.0.0.1/posts/x"])
def test_short_target(monkeypatch, target):
    from types import SimpleNamespace
    monkeypatch.setattr(bot.requests, "get", lambda *a, **k: SimpleNamespace(status_code=302, headers={"Location":target}))
    with pytest.raises(ValueError):
        bot.social.short_post("Ab9M-x-C")
