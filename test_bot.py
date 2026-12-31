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
    monkeypatch.setattr(bot.social, "vx_post", lambda key: None)
    monkeypatch.setattr(bot.social, "videos", lambda link: None)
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
        bot.social.short_path("Ab9M-x-C")


def test_instagram_recovery(monkeypatch):
    from types import SimpleNamespace
    calls = []
    def broken(*args):
        calls.append("video")
        raise TimeoutError()
    monkeypatch.setattr(bot, "media", lambda code: [])
    monkeypatch.setattr(bot.social, "videos", broken)
    monkeypatch.setattr(bot.social, "fetch", lambda url: SimpleNamespace(
        content='<meta property="og:image" content="https://a.cdninstagram.com/p.jpg">'))
    monkeypatch.setattr(bot, "publish", lambda m, items: calls.append(items))
    bot.process(msg)
    assert calls == ["video", [(False, "https://a.cdninstagram.com/p.jpg")]]


def test_x_download_recovery(monkeypatch):
    from types import SimpleNamespace
    calls = []
    def fetch(url):
        if "fxtwitter" in url:
            return SimpleNamespace(json=lambda: {"tweet": {"author": {"screen_name": "abc"},
                "media": {"all": [{"type": "photo", "url": "https://pbs.twimg.com/expired"}]}}})
        assert "vxtwitter" in url
        return SimpleNamespace(json=lambda: {"user_screen_name": "abc",
            "media_extended": [{"type": "image", "url": "https://pbs.twimg.com/new"}]})
    def publish(m, items, caption):
        calls.append(items[0][1])
        if len(calls) == 1:
            raise TimeoutError()
    monkeypatch.setattr(bot.social, "fetch", fetch)
    monkeypatch.setattr(bot, "publish", publish)
    bot.deliver(msg, "X", "123")
    assert calls == ["https://pbs.twimg.com/expired", "https://pbs.twimg.com/new"]


@pytest.mark.parametrize("embed", [False, True])
def test_linkedin_recovery(monkeypatch, embed):
    from types import SimpleNamespace
    calls = []
    def fetch(url):
        calls.append(url)
        if embed:
            if "/embed/" not in url:
                raise bot.requests.Timeout()
            return SimpleNamespace(content='<article><img class="feed-images__image" data-delayed-url="https://media.licdn.com/a"></article>')
        return SimpleNamespace(content='<meta property="og:url" content="https://www.linkedin.com/posts/demo"><meta property="og:image" content="https://media.licdn.com/a">')
    monkeypatch.setattr(bot.social, "fetch", fetch)
    monkeypatch.setattr(bot, "publish", lambda m, items, caption: calls.append(items))
    bot.deliver(msg, "LinkedIn", "posts/demo_activity-1234567890123456789-a")
    assert len(calls) == 2 + embed
    assert calls[-1] == [(False, "https://media.licdn.com/a")]


def test_partial_album_stops(monkeypatch):
    calls = []
    def publish(m, items):
        calls.append(len(items))
        if len(calls) == 2:
            raise TimeoutError()
    monkeypatch.setattr(bot, "publish", publish)
    monkeypatch.setattr(bot, "media", lambda code: [(False, "url")] * 11)
    monkeypatch.setattr(bot.social, "videos", lambda link: pytest.fail("replayed album"))
    with pytest.raises(bot.DeliveryError):
        bot.deliver(msg, "Instagram", "Ab_cd12")
    assert calls == [10, 1]


def test_video_fallback(monkeypatch):
    from yt_dlp import YoutubeDL
    url = "https://video.twimg.com/test.mp4"
    monkeypatch.setattr(YoutubeDL, "extract_info", lambda self, link, download: {
        "entries": [{"formats": [{"ext": "mp4", "protocol": "https", "url": url}]}]})
    monkeypatch.setattr(bot.social, "fetch", lambda url: None)
    calls = []
    monkeypatch.setattr(bot, "publish", lambda m, items, caption: calls.append(items))
    bot.deliver(msg, "X", "123")
    assert calls == [[(True, url)]]


def test_version(monkeypatch):
    calls = []
    monkeypatch.setattr(bot, "send", lambda m, method, text: calls.append(text))
    bot.process(dict(msg, text="/version"))
    assert calls == ["BusyLazy v" + bot.app.version]
    assert "## " + bot.app.version in Path("CHANGELOG.md").read_text()


def test_linkedin_expired_media_tries_embed_before_text(monkeypatch):
    from types import SimpleNamespace
    def fetch(url):
        if "/embed/" in url:
            return SimpleNamespace(content='<video src="https://media.licdn.com/fresh.mp4"></video>')
        return SimpleNamespace(content='''<script type="application/ld+json">{"@type":"SocialMediaPosting",
            "image":{"url":"https://media.licdn.com/expired"}}</script>
            <article><p class="commentary">Caption</p></article>''')
    calls = []
    def publish(m, items, caption):
        calls.append(items[0][1])
        if len(calls) == 1:
            raise ValueError()
    monkeypatch.setattr(bot.social, "fetch", fetch)
    monkeypatch.setattr(bot, "publish", publish)
    monkeypatch.setattr(bot, "send", lambda *a, **k: pytest.fail("premature text reply"))
    bot.deliver(msg, "LinkedIn", "feed/update/urn:li:activity:1234567890123456789")
    assert calls == ["https://media.licdn.com/expired", "https://media.licdn.com/fresh.mp4"]


@pytest.mark.parametrize("media,limit", [(True, 1024), (False, 4096)])
@pytest.mark.parametrize("extra", [0, 1, 4096, 4097])
def test_linkedin_full_reply(media, limit, extra):
    title = "Ali\n\n" + "ب" * (limit + extra - 5)
    items = [(False, "photo")] if media else []
    calls = []
    def record(message, method, **kwargs):
        calls.append((method, kwargs))
    bot.social.reply(msg, ("Ali", title[5:], "https://www.linkedin.com/posts/test", items), record, record)
    assert len(calls) == (2 if extra else 1)
    assert calls[0][0] == (items if media else "sendMessage")
    assert calls[0][1]["caption" if media else "text"] == title[:limit]
    if extra > 4096:
        assert calls[1][1]["files"]["document"][1].decode() == title
    elif extra:
        assert calls[1][1]["text"] == title[limit:]


def test_linkedin_expanded_body(monkeypatch):
    from types import SimpleNamespace
    page = """<script type="application/ld+json">{"@type":"SocialMediaPosting",
        "author":{"name":"Ali"},"articleBody":"Intro… Read more","image":"photo"}</script>
        <article><p class="commentary">Intro<br>Full post</p></article>"""
    monkeypatch.setattr(bot.social, "fetch", lambda url: SimpleNamespace(content=page))
    calls = []
    monkeypatch.setattr(bot, "publish", lambda m, items, caption: calls.append((items, caption)))
    bot.deliver(msg, "LinkedIn", "posts/test")
    assert calls == [([(False, "photo")], "Ali\n\nIntro\nFull post")]


def test_linkedin_split_between_persian_words():
    first = "نویسنده\n\n" + "متن " * 250 + "پایان"
    rest = "ادامه‌ی نوشته در پیام دوم"
    assert bot.social.linkedin_parts(first + "\n" + rest, 1024) == (first, rest)
