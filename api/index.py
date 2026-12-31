import hmac
import json
import os
import re
import tempfile
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit

import social
from version import __version__
import instaloader
import requests
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

app = FastAPI(version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
LINK = re.compile(
    r"(?<![\w./@-])(?:https?://)?(?:(?:www|m)\.)?instagram\.com/"
    r"(?:[\w.]+/)?(?:p|reels?|tv)/([a-z0-9_-]{5,32})(?![a-z0-9_-])", re.I
)
DISCLAIMER = ("BusyLazy only retrieves content from links you share. We don't create or endorse "
              "that content and aren't responsible for it. You're responsible for what you share.")
PRIVACY = ("I receive group messages to detect supported links. I don't keep a message "
           "database or media archive. Temporary files are removed after processing. "
           "Replies stay in Telegram. X post IDs go to FxTwitter and may go to VxTwitter. Telegram, LinkedIn, X, Instagram and Vercel may process request data.") + "\n\n" + DISCLAIMER
COMMANDS = {
    "/version": f"BusyLazy v{__version__}",
    "/start": "Stay lazy. I'll stay busy. 🦥 Send a public Instagram, X or LinkedIn link here or add me to a group.\n\n" + DISCLAIMER,
    "/help": "Share a public Instagram, X or LinkedIn post. I'll reply with photos and videos. "
             "Use direct links, up to 3 per message. Only share media you have permission to repost.\n\n" + DISCLAIMER,
    "/privacy": PRIVACY,
    "/source": "BusyLazy is open source under the MIT license. https://github.com/hmehrabiin/BusyLazy",
}


@app.get("/")
@app.get("/privacy")
def info():
    return {"bot": "@busylazybot", "privacy": PRIVACY}


def content(message):
    parts = [message.get("text") or message.get("caption") or ""]
    for entity in message.get("entities") or message.get("caption_entities") or []:
        if entity.get("type") == "text_link":
            parts.append(entity["url"])
    return " ".join(parts)


def codes(message):
    return list(dict.fromkeys(LINK.findall(content(message))))[:3]


def media(code):
    with instaloader.Instaloader(quiet=True, sleep=False, max_connection_attempts=1,
                                  request_timeout=8) as loader:
        post = instaloader.Post.from_shortcode(loader.context, code)
        if post.typename == "GraphSidecar":
            for node in post.get_sidecar_nodes():
                yield node.is_video, node.video_url if node.is_video else node.display_url
        else:
            yield post.is_video, post.video_url if post.is_video else post.url


def download(url, path, video, *, external=False):
    parsed = urlsplit(url)
    if external:
        social.validate(url)
    elif parsed.scheme != "https" or not (parsed.hostname or "").endswith(
            (".cdninstagram.com", ".fbcdn.net", ".instagram.com")):
        raise ValueError()
    with requests.get(url, stream=True, timeout=10, allow_redirects=False) as response:
        if response.status_code != 200 or response.headers.get("Content-Type", "").lower().startswith("text/html"):
            raise ValueError()
        with path.open("wb") as target:
            for chunk in response.iter_content(65536):
                if target.tell() + len(chunk) > (50 if video else 10) * 1000000:
                    raise OverflowError()
                target.write(chunk)
            if not target.tell():
                raise ValueError("Empty file")


class DeliveryError(Exception):
    """Telegram may already have received the message."""


def send(message, method, files=None, **data):
    try:
        _send(message, method, files, **data)
    except Exception as error:
        raise DeliveryError() from error


def _send(message, method, files, **data):
    data.update(chat_id=message["chat"]["id"],
                reply_parameters=json.dumps({"message_id": message["message_id"]}))
    if message.get("is_topic_message"):
        data["message_thread_id"] = message["message_thread_id"]
    response = requests.post("https://api.telegram.org/bot" + os.environ["BOT_TOKEN"] + "/" + method,
                             data=data, files=files, timeout=30)
    if not response.ok or not response.json()["ok"]:
        raise RuntimeError()


def publish(message, items, caption=None):
    with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
        files, album = {}, []
        for i, (video, url) in enumerate(items):
            kind = "document" if video == "pdf" else "video" if video else "photo"
            key = kind if len(items) == 1 else f"item{i}"
            extension = {"document": ".pdf", "video": ".mp4", "photo": ".jpg"}[kind]
            path = Path(folder) / (key + extension)
            if caption is None:
                download(url, path, video)
            else:
                download(url, path, video, external=True)
                if kind == "document":
                    with path.open("rb") as pdf:
                        if pdf.read(5) != b"%PDF-":
                            raise ValueError("Invalid PDF")
            files[key] = stack.enter_context(path.open("rb"))
            album.append({"type": kind, "media": "attach://" + key})
        if len(items) == 1:
            send(message, "send" + kind.title(), files, **({"caption": caption} if caption else {}))
        else:
            if caption:
                album[0]["caption"] = caption
            send(message, "sendMediaGroup", files, media=json.dumps(album))


def sources(name, key, short):
    if name == "Instagram":
        yield "Instaloader", lambda: list(media(key))
        yield "yt-dlp", lambda: social.videos(f"https://www.instagram.com/p/{key}/")[3]
        yield "Open Graph", lambda: social.instagram_preview(key)
    elif name == "X":
        yield "FxTwitter", lambda: social.x_post(key)
        yield "VxTwitter", lambda: social.vx_post(key)
        yield "yt-dlp", lambda: social.videos(f"https://x.com/i/status/{key}")
    else:
        yield from social.linkedin_sources(social.short_path(key) if short else key)


def deliver(message, name, key, short=False):
    sent = False
    oversized = False
    media_expected = False
    text_fallback = None

    def batch(*args, **kwargs):
        nonlocal sent
        publish(*args, **kwargs)
        sent = True

    for source, resolve in sources(name, key, short):
        try:
            result = resolve()
            if name == "Instagram":
                if not result:
                    raise ValueError("No media")
                for start in range(0, len(result), 10):
                    batch(message, result[start:start + 10])
            else:
                if not result[3]:
                    if not result[1].strip():
                        raise ValueError("Empty post")
                    if media_expected:
                        text_fallback = text_fallback or result
                        continue
                media_expected = True
                social.reply(message, result, batch, send)
            return
        except DeliveryError:
            raise
        except Exception as error:
            if sent:
                raise DeliveryError("Partial album") from error
            oversized |= isinstance(error, OverflowError)
            print(name, source, "failed:", type(error).__name__)
    if text_fallback:
        return social.reply(message, text_fallback, batch, send)
    if oversized:
        raise OverflowError()
    raise ValueError("No usable source")


def process(message):
    try:
        command = (message.get("text", "").strip().split() or [""])[0].lower()
        command = command.removesuffix("@busylazybot")
        if command in COMMANDS:
            return send(message, "sendMessage", text=COMMANDS[command])
        remaining = 3
        for name, pattern in (("Instagram", LINK), ("X", social.X),
                              ("LinkedIn", social.LINKEDIN), ("LinkedIn", social.SHORT_LINKEDIN)):
            for key in list(dict.fromkeys(pattern.findall(content(message))))[:remaining]:
                remaining -= 1
                try:
                    deliver(message, name, key, pattern is social.SHORT_LINKEDIN)
                except DeliveryError:
                    print(name, "Telegram delivery uncertain")
                except OverflowError:
                    send(message, "sendMessage", text="This post contains a file too large for Telegram.")
                except Exception as error:
                    print(name, "failed:", type(error).__name__)
                    send(message, "sendMessage", text=f"I couldn't retrieve this {name} post. Try a public link later.")
    except Exception as error:
        print("Reply failed:", type(error).__name__)


@app.post("/api")
async def webhook(request: Request, tasks: BackgroundTasks):
    secret = os.getenv("WEBHOOK_SECRET")
    if not secret or not hmac.compare_digest(
            request.headers.get("x-telegram-bot-api-secret-token", "").encode(), secret.encode()):
        raise HTTPException(403)
    message = (await request.json()).get("message")
    if message and not message.get("from", {}).get("is_bot"):
        tasks.add_task(process, message)
    return {"ok": True}
