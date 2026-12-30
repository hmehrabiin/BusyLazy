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
            not (parsed.hostname or "").endswith(".twimg.com")):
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
