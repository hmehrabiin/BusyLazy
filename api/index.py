import hmac
import json
import os
import re
import tempfile
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit

import social
import instaloader
import requests
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
LINK = re.compile(
    r"(?<![\w./@-])(?:https?://)?(?:(?:www|m)\.)?instagram\.com/"
    r"(?:[\w.]+/)?(?:p|reels?|tv)/([a-z0-9_-]{5,32})(?![a-z0-9_-])", re.I
)
DISCLAIMER = ("BusyLazy only retrieves content from links you share. We don't create or endorse "
              "that content and aren't responsible for it. You're responsible for what you share.")
PRIVACY = ("I receive group messages to detect Instagram links. I don't keep a message "
           "database or media archive. Temporary files are removed after processing. "
           "Replies stay in Telegram. X post IDs go to FxTwitter. Telegram, LinkedIn, X, Instagram and Vercel may process request data.") + "\n\n" + DISCLAIMER
COMMANDS = {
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
        if response.status_code != 200:
            raise ValueError()
        with path.open("wb") as target:
            for chunk in response.iter_content(65536):
                if target.tell() + len(chunk) > (50 if video else 10) * 1000000:
                    raise OverflowError()
                target.write(chunk)


def send(message, method, files=None, **data):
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


def process(message):
    try:
        command = (message.get("text", "").strip().split() or [""])[0].lower()
        command = command.removesuffix("@busylazybot")
        if command in COMMANDS:
            return send(message, "sendMessage", text=COMMANDS[command])
        instagram = codes(message)
        for code in instagram:
            try:
                items = list(media(code))
                if not items:
                    raise ValueError()
                for start in range(0, len(items), 10):
                    publish(message, items[start:start + 10])
            except OverflowError:
                send(message, "sendMessage", text="This post contains a file too large for Telegram.")
            except Exception as error:
                print("Media processing failed:", type(error).__name__)
                send(message, "sendMessage", text="I couldn't fetch or send this post. Try a public link later.")
        remaining = 3 - len(instagram)
        for name, pattern, resolve in (
            ("X", social.X, social.x_post),
            ("LinkedIn", social.LINKEDIN, social.linkedin_post),
            ("LinkedIn", social.SHORT_LINKEDIN, social.short_post),
        ):
            for key in list(dict.fromkeys(pattern.findall(content(message))))[:remaining]:
                remaining -= 1
                try:
                    social.reply(message, resolve(key), publish, send)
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
