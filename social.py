"""Public post metadata. Never request arbitrary links supplied in chat."""
import re
from urllib.parse import urlsplit

import requests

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


def reply(message, post, publish, send):
    author, body, link, items = post
    title = f"{author}\n\n{body}".strip()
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


def linkedin_post(path):
    import json
    from bs4 import BeautifulSoup

    link = "https://www.linkedin.com/" + path
    if path.startswith("feed/"):
        link += "/"
    page = BeautifulSoup(fetch(link).content, "html.parser")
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
    body = data.get("articleBody") or data.get("headline") or ""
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
    if not body and not items:
        raise ValueError("Empty post")
    return author, body, link, items


SHORT_LINKEDIN = re.compile(
    r"(?<![\w./@-])(?:https?://)?lnkd\.in/p/([a-z0-9_-]{4,64})/?(?![\w/-])", re.I
)


def short_post(token):
    response = requests.get(f"https://lnkd.in/p/{token}", timeout=8, allow_redirects=False)
    if response.status_code not in (301, 302, 303, 307, 308):
        raise ValueError("Unavailable LinkedIn short link")
    target = urlsplit(response.headers.get("Location", ""))
    clean = target._replace(query="", fragment="").geturl().rstrip("/")
    match = LINKEDIN.fullmatch(clean)
    if target.scheme != "https" or not match:
        raise ValueError("Expected a direct LinkedIn post")
    return linkedin_post(match[1])
