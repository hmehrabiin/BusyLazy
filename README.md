<img src="public/avatar.png" width="82" align="right" alt="BusyLazy sloth">

# BusyLazy

An **open-source Telegram bot** for Instagram, X and LinkedIn. [MIT license](LICENSE) · [Website](https://busylazy.vercel.app) · [Privacy](https://busylazy.vercel.app/privacy.html)

**Stay lazy. I'll stay busy.** [Open @busylazybot](https://t.me/busylazybot)

![BusyLazy welcome banner](public/busylazy.gif)

Share a public Instagram, X or LinkedIn post in a Telegram group. BusyLazy replies to that message with the photos or videos, including mixed carousels in batches of ten. No mention or command required.

## Content disclaimer

BusyLazy only retrieves content from links you share. We don't create or endorse that content and aren't responsible for it. You're responsible for what you share.

## Using the bot

Add the bot to a group that allows sending media. It also works in private chats. Use direct post links in messages or captions. Up to three links are processed per message, with Instagram first, then X and LinkedIn.

| Source | Supported public content |
| --- | --- |
| Instagram | Direct posts and Reels, including albums |
| X / Twitter | Status links, text, photos, MP4 video and GIFs delivered as video |
| LinkedIn | Direct posts, lnkd.in/p/ short links and activity URLs with public structured data, photos, MP4 sources and direct public PDF links |

X post IDs are sent to FxTwitter and, on failure, VxTwitter without chat details. LinkedIn pages are read without cookies or credentials. Public availability varies. Login walls, other short links, embedded document viewers and protected posts are unsupported. LinkedIn replies omit the repeated source link and continue long posts in a second message. If the text exceeds both messages, the second carries the full post as a text file. Long X posts are excerpted with a source link. No social API keys are required.

| Command | Purpose |
| --- | --- |
| /start | Meet BusyLazy |
| /help | See supported links |
| /privacy | Read the data handling notice |
| /version | Show the installed version |
| /source | Find the open-source code |

## How it works

Telegram sends updates to a Python FastAPI webhook on Vercel. The handler checks Telegram's secret header, acknowledges the update and processes it in a background task. Instaloader looks up public media without signing in. The bot uploads temporary files to Telegram and removes each batch on success or error. Telegram keeps the replies according to chat settings.

Group privacy mode must be disabled via BotFather for ordinary messages. This exposes group messages to the bot. BusyLazy has no database, message archive or persistent media cache. Hosting and platform providers may keep operational logs. Only share content you have permission to redistribute.

## Automatic fallback

BusyLazy tries each source once until it gets usable content. A failed media download also triggers the next source.

- Instagram uses Instaloader → yt-dlp for MP4 video → Open Graph preview.
- X uses FxTwitter → VxTwitter → yt-dlp for MP4 video.
- LinkedIn uses JSON-LD → public HTML → Open Graph → public embed for recognized activity, share or ugcPost IDs. Short links must first resolve to a trusted post.

Previews may contain only one image. Login walls and platform outages can affect multiple sources. Once a batch has been sent or Telegram delivery is uncertain, the bot stops retrying that post to avoid duplicates.

## Versioning

For each release, update `version.py` and [CHANGELOG.md](CHANGELOG.md), then tag the merged commit as `vMAJOR.MINOR.PATCH`. Increment major for incompatible changes, minor for features and patch for fixes.

## Deployment

1. Create a Telegram bot, enable groups and disable group privacy before adding it. For a fork, replace the bot username in api/index.py.
2. Import the repository into Vercel with the Other preset. Set sensitive production variables BOT_TOKEN and WEBHOOK_SECRET (generate a random hex string with openssl rand -hex 32).
3. Deploy and register the production HTTPS URL ending in /api using Telegram setWebhook with secret_token matching WEBHOOK_SECRET and allowed_updates set to ["message"]. Verify with getWebhookInfo. Never commit credentials.
4. Send /start, then a public post you own. Check both the reply target and media.

## Limits and testing

Instagram may require login or reject hosting IPs. Private posts, Stories and share redirects are unsupported. Upload limits are 10 MB per photo and 50 MB per video. There is no transcoding, durable queue or background retry after the current job ends. Slow jobs can exceed the 120-second function budget.

Run tests with Python 3.13 in a virtual environment. Tests simulate network traffic.

    python -m pip install -r requirements.txt pytest httpx
    python -m pytest -q
