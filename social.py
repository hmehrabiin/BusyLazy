"""Public post metadata. Never request arbitrary links supplied in chat."""
import json
import re
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

X = re.compile(
    r"(?<![\w./@-])(?:https?://)?(?:(?:www|mobile|m)\.)?(?:x|twitter)\.com/"
    r"(?:i/web|[\w]{1,15})/status(?:es)?/(\d{1,20})(?![\w-])", re.I
)


def fetch(url):
    response = requests.get(url, timeout=10, allow_redirects=False)
    if response.status_code != 200:
        raise ValueError("Unavailable post")
    return response


def x_post(post_id):
    tweet = fetch(f"https://api.fxtwitter.com/status/{post_id}").json()["tweet"]
    author = tweet["author"]["screen_name"]
    link = f"https://x.com/{author}/status/{post_id}"
    items = []
    for entry in (tweet.get("media") or {}).get("all", []):
        if entry["type"] in ("photo", "video", "gif"):
            items.append((entry["type"] != "photo", entry["url"]))
    return f"@{author}", tweet.get("text") or "", link, items


def validate(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.username or parsed.port or
            not (parsed.hostname or "").endswith((".twimg.com", ".licdn.com"))):
        raise ValueError("Unexpected media host")


def linkedin_parts(text, limit):
    if len(text) <= limit:
        return text, ""
    # Leave enough room for the continuation even near the two-message limit.
    start = max(limit // 2, len(text) - 4096)
    cut = text.rfind("\n", max(start, limit - 150), limit + 1)
    if cut < 0:
        cut = text.rfind(" ", start, limit + 1)
    if cut < 0:
        cut = limit
    return text[:cut].rstrip(), text[cut:].lstrip()


def reply(message, post, publish, send):
    author, body, link, items = post
    title = f"{author}\n\n{body}".strip()
    if urlsplit(link).hostname == "www.linkedin.com":
        first, rest = linkedin_parts(title, 1024 if items else 4096)
        if items:
            for i in range(0, len(items), 10):
                publish(message, items[i:i+10], caption=first if not i else "")
        else:
            send(message, "sendMessage", text=first, disable_web_page_preview=True)
        if len(rest) > 4096:
            send(message, "sendDocument", files={"document": ("post.txt", title.encode(), "text/plain")})
        elif rest:
            send(message, "sendMessage", text=rest, disable_web_page_preview=True)
        return
    if not items:
        send(message, "sendMessage", text=f"{title[:1800]}\n\n{link}", disable_web_page_preview=True)
        return
    caption = f"{title[:420]}{'…' if len(title) > 420 else ''}\n\n{link}"
    for i in range(0, len(items), 10):
        publish(message, items[i:i+10], caption=caption if not i else "")


LINKEDIN = re.compile(
    r"(?<![\w./@-])(?:https?://)?(?:(?:www|[a-z]{2})\.)?linkedin\.com/"
    r"(posts/[\w%-]{1,400}|feed/update/urn:li:(?:activity|share|ugcPost):\d{10,22})", re.I
)


def linkedin_post(page, link):
    for tag in page.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(tag.get_text())
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("@type") == "SocialMediaPosting":
            break
    else:
        raise ValueError("No public post")

    author = (data.get("author") or {}).get("name", "LinkedIn")
    body = data.get("articleBody") or ""
    _, html_body, _, html_items = linkedin_html(page, link)
    prefix = re.sub(r"(?:…|\.{3})?\s*(?:read more|see more)?$", "", body.strip(), flags=re.I)
    if len(html_body) > len(prefix) and " ".join(html_body.split()).startswith(" ".join(prefix.split())):
        body = html_body
    body = body or data.get("headline") or ""
    items = []
    video = page.select_one("video[data-sources]")
    if video:
        sources = json.loads(video["data-sources"])
        options = [s for s in sources if s.get("src") and "mp4" in s.get("type", "video/mp4")]
        if options:
            items.append((True, max(options, key=lambda s: int(s.get("height") or 0))["src"]))
    if not items:
        for kind, field in (("video", "contentUrl"), ("image", "url")):
            entries = data.get(kind) or []
            for entry in entries if isinstance(entries, list) else [entries]:
                url = entry.get(field) if isinstance(entry, dict) else entry
                if url:
                    items.append((kind == "video", url))
            if items:
                break
    pdf = page.select_one('a[href*=".licdn.com/"][href*=".pdf"]')
    if pdf and re.search(r"\.pdf(?:\?|$)", pdf["href"], re.I):
        items = [("pdf", pdf["href"])]
    if not items:
        items = html_items
    if not body and not items:
        raise ValueError("Empty post")
    return author, body, link, items


SHORT_LINKEDIN = re.compile(
    r"(?<![\w./@-])(?:https?://)?lnkd\.in/p/([a-z0-9_-]{4,64})/?(?![\w/-])", re.I
)


def short_path(token):
    response = requests.get(f"https://lnkd.in/p/{token}", timeout=8, allow_redirects=False)
    if response.status_code not in (301, 302, 303, 307, 308):
        raise ValueError("Unavailable LinkedIn short link")
    target = urlsplit(response.headers.get("Location", ""))
    clean = target._replace(query="", fragment="").geturl().rstrip("/")
    match = LINKEDIN.fullmatch(clean)
    if target.scheme != "https" or not match:
        raise ValueError("Expected a direct LinkedIn post")
    return match[1]


def vx_post(post_id):
    tweet = fetch(f"https://api.vxtwitter.com/i/status/{post_id}").json()
    author = tweet["user_screen_name"]
    items = [(m["type"] not in ("image", "photo"), m["url"])
             for m in tweet.get("media_extended") or []]
    return f"@{author}", tweet.get("text") or "", f"https://x.com/i/status/{post_id}", items


def videos(link):
    from yt_dlp import YoutubeDL

    options = {"quiet": True, "no_warnings": True, "cachedir": False,
               "socket_timeout": 5, "retries": 0, "extractor_retries": 0,
               "format": "best[ext=mp4][protocol=https]", "extract_flat": True}
    with YoutubeDL(options) as loader:
        result = loader.extract_info(link, download=False)
        items = []
        for entry in result.get("entries", [result]):
            if entry.get("_type") in ("url", "url_transparent"):
                raise ValueError("External video")
            formats = entry.get("formats") or [entry]
            url = next(f["url"] for f in reversed(formats)
                       if f.get("ext") == "mp4" and f.get("protocol") == "https"
                       and f.get("acodec") != "none" and f.get("vcodec") != "none")
            items.append((True, url))
        if not items:
            raise ValueError("No MP4")
        return result.get("uploader") or "", result.get("description") or "", link, items


def preview(page, link):
    def meta(name):
        tag = page.find("meta", property="og:" + name)
        return tag.get("content", "").strip() if tag else ""

    video = meta("video:secure_url") or meta("video:url") or meta("video")
    image = meta("image")
    items = [(True, video)] if video else [(False, image)] if image else []
    if "linkedin.com/" in link:
        if not re.search(r"linkedin\.com/(posts/|feed/update/|embed/feed/update/)", meta("url") or link):
            raise ValueError("Unrelated page")
        if not meta("url") and not page.select_one("article, .main-feed-activity-card") and not (
                items and "/feedshare-" in items[0][1]):
            raise ValueError("Missing public post")
        return "LinkedIn", meta("description"), link, items
    return "", "", link, items


def linkedin_html(page, link):
    card = page.select_one(".main-feed-activity-card, article, .feed-shared-update-v2") or page
    body = card.select_one(".attributed-text-segment-list__content, .commentary, .feed-shared-text")
    items = []
    for tag in card.select("video, video source"):
        sources = [{"src": tag.get("src")}] if tag.get("src") else []
        try:
            sources.extend(json.loads(tag.get("data-sources", "[]")))
        except (ValueError, TypeError):
            pass
        for source in sources:
            if isinstance(source, dict) and source.get("src") and "mp4" in source.get("type", "mp4"):
                items = [(True, source["src"])]
                break
        if items:
            break
    if not items:
        for img in card.select("img.feed-images__image, .feed-images img, .update-components-image img"):
            url = img.get("data-delayed-url") or img.get("src")
            if url and (False, url) not in items:
                items.append((False, url))
    pdf = card.select_one('a[href*=".licdn.com/"][href*=".pdf"]')
    if pdf and re.search(r"\.pdf(?:\?|$)", pdf["href"], re.I):
        items = [("pdf", pdf["href"])]
    if body:
        for br in body.find_all("br"):
            br.replace_with("\n")
    return "LinkedIn", body.get_text().strip() if body else "", link, items


def linkedin_sources(path):
    link = "https://www.linkedin.com/" + path + ("/" if path.startswith("feed/") else "")
    try:
        page = BeautifulSoup(fetch(link).content, "html.parser")
    except (requests.RequestException, ValueError):
        pass
    else:
        yield "JSON-LD", lambda: linkedin_post(page, link)
        yield "HTML", lambda: linkedin_html(page, link)
        yield "Open Graph", lambda: preview(page, link)
    match = re.search(r"(activity|share|ugcPost)[:-](\d{10,22})(?!\d)", path)
    if match:
        embed = f"https://www.linkedin.com/embed/feed/update/urn:li:{match[1]}:{match[2]}"
        yield "LinkedIn embed", lambda: linkedin_html(BeautifulSoup(fetch(embed).content, "html.parser"), link)


def instagram_preview(code):
    link = f"https://www.instagram.com/p/{code}/"
    page = BeautifulSoup(fetch(link).content, "html.parser")
    return preview(page, link)[3]
