"""Following creators on YouTube, Twitch and Kick: link parsing + polling for new
uploads and finished VODs. Streams that are still live are left alone until they end.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import feedparser
import requests
import yt_dlp

from .db import DB, utcnow

log = logging.getLogger("sources")
YDL = {"quiet": True, "no_warnings": True, "skip_download": True}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36", "Accept": "application/json"}


# ---------------------------------------------------------------- link parsing
def parse_url(url: str) -> tuple[str, str, str]:
    """-> (platform, ident, canonical_url). Raises ValueError for unsupported links."""
    url = url.strip()
    if not re.match(r"^https?://", url):
        url = "https://" + url
    u = urlparse(url)
    host = u.netloc.lower().removeprefix("www.").removeprefix("m.")
    parts = [p for p in u.path.split("/") if p]
    if host in ("youtube.com", "youtu.be") and parts:
        if parts[0].startswith("@"):
            return "youtube", parts[0], f"https://www.youtube.com/{parts[0]}"
        if parts[0] == "channel" and len(parts) > 1:
            return "youtube", parts[1], f"https://www.youtube.com/channel/{parts[1]}"
        if parts[0] in ("c", "user") and len(parts) > 1:
            return "youtube", f"{parts[0]}/{parts[1]}", f"https://www.youtube.com/{parts[0]}/{parts[1]}"
    if host == "twitch.tv" and parts:
        login = parts[0].lower()
        return "twitch", login, f"https://www.twitch.tv/{login}"
    if host == "kick.com" and parts:
        slug = parts[0].lower()
        return "kick", slug, f"https://kick.com/{slug}"
    raise ValueError("Paste a YouTube channel (youtube.com/@name), Twitch (twitch.tv/name) or Kick (kick.com/name) link")


def lookup_name(platform: str, url: str, ident: str) -> str:
    """Best-effort display name for a new follow."""
    if platform == "youtube":
        try:
            with yt_dlp.YoutubeDL({**YDL, "extract_flat": True, "playlist_items": "1"}) as ydl:
                info = ydl.extract_info(url + "/videos" if "/channel/" in url or "@" in url else url, download=False)
            return info.get("channel") or info.get("uploader") or ident.lstrip("@")
        except Exception:  # noqa: BLE001
            pass
    return ident.lstrip("@")


# ---------------------------------------------------------------- polling
def poll(cfg, db: DB, f) -> int:
    fn = {"youtube": _poll_youtube, "twitch": _poll_twitch, "kick": _poll_kick}[f["platform"]]
    try:
        n = fn(cfg, db, f)
    finally:
        db.x("UPDATE follows SET last_poll=?, initialized=1 WHERE id=?", utcnow(), f["id"])
    return n


def due_follows(db: DB) -> list:
    now = datetime.now(timezone.utc)
    out = []
    for f in db.q("SELECT * FROM follows WHERE active=1"):
        last = f["last_poll"]
        if not last or now - datetime.fromisoformat(last) >= timedelta(minutes=f["poll_minutes"]):
            out.append(f)
    return out


def _too_old(cfg, published: str | None) -> bool:
    if not published:
        return False
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(published.replace("Z", "+00:00"))
    except ValueError:
        return False
    return age > timedelta(days=float(cfg["follow_defaults"]["max_video_age_days"]))


def _allowed(cfg, f) -> bool:
    """Joining a creator's paid campaign is permission to clip them."""
    has_campaign = "campaign" in f.keys() and bool(f["campaign"])
    return bool(f["clipping_allowed"]) or has_campaign or not cfg.get("require_clipping_permission", False)


def _queue(cfg, db, f, platform, items) -> int:
    """items: newest first, [(vid, url, title, published)]."""
    backfill = int(cfg["follow_defaults"].get("backfill", 1))
    added = 0
    for i, (vid, url, title, published) in enumerate(items):
        skip = (not f["initialized"] and i >= backfill) or _too_old(cfg, published) or not _allowed(cfg, f)
        if db.add_video(platform, vid, f, url, title=title, published=published,
                        status="skipped" if skip else "new") and not skip:
            added += 1
            log.info("new %s video from %s: %s", platform, f["name"], title)
    return added


# YouTube --------------------------------------------------------------------
RSS = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
LINK_RE = re.compile(
    r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:[^\s]*&)?v=|live/|shorts/))([A-Za-z0-9_-]{11})([^\s]*)")
T_RE = re.compile(r"[?&#]t=(?:(\d+)h)?(?:(\d+)m)?(\d+)s?")


def youtube_channel_id(db, f) -> str | None:
    if f["channel_id"]:
        return f["channel_id"]
    if f["ident"].startswith("UC"):
        cid = f["ident"]
    else:
        with yt_dlp.YoutubeDL({**YDL, "extract_flat": True, "playlist_items": "1"}) as ydl:
            info = ydl.extract_info(f["url"] + "/videos", download=False)
        cid = info.get("channel_id") or info.get("id")
    if cid and cid.startswith("UC"):
        db.x("UPDATE follows SET channel_id=? WHERE id=?", cid, f["id"])
        return cid
    return None


def parse_timestamp(rest: str) -> float | None:
    m = T_RE.search(rest or "")
    if not m:
        return None
    h, mi, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + s


def find_source(description: str, own_id: str):
    for vid, rest in LINK_RE.findall(description or ""):
        if vid != own_id:
            return vid, parse_timestamp(rest)
    return None, None


def _poll_youtube(cfg, db, f) -> int:
    cid = youtube_channel_id(db, f)
    if not cid:
        raise RuntimeError(f"couldn't find YouTube channel for {f['url']}")
    feed = feedparser.parse(RSS.format(cid))
    items = []
    for e in feed.entries or []:
        vid = e.get("yt_videoid")
        if not vid:
            continue
        link = e.get("link", "")
        if f["kind"] == "clipper":
            if "/shorts/" in link:
                _clipper_short(cfg, db, f, vid, e.get("title"), e.get("published"))
            continue
        if f["kind"] == "repost":
            if f["clipping_allowed"]:  # only channels you've marked "I have permission to repost"
                items.append((vid, link or f"https://www.youtube.com/watch?v={vid}", e.get("title"),
                              e.get("published")))
            continue
        if "/shorts/" in link or not f["auto_edit"]:
            continue  # creator's own Shorts are already short-form
        items.append((vid, f"https://www.youtube.com/watch?v={vid}", e.get("title"), e.get("published")))
    return _queue(cfg, db, f, "youtube_repost" if f["kind"] == "repost" else "youtube", items)


def _clipper_short(cfg, db, f, short_id, title, published):
    """A clip channel posted a Short: find which original moment it points at and
    queue OUR OWN cut of that moment (their edit is never reposted)."""
    if db.one("SELECT 1 FROM signals WHERE short_id=?", short_id):
        return
    creator = db.follow(f["creator_follow_id"]) if f["creator_follow_id"] else None
    src = t = None
    if not _too_old(cfg, published) and f["initialized"]:
        try:
            with yt_dlp.YoutubeDL(YDL) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/shorts/{short_id}", download=False)
            src, t = find_source(info.get("description", ""), short_id)
        except Exception as e:  # noqa: BLE001
            log.warning("couldn't read short %s: %s", short_id, e)
    db.x("INSERT OR IGNORE INTO signals(short_id,follow_id,creator,title,source_key,source_seconds,created_at)"
         " VALUES(?,?,?,?,?,?,?)", short_id, f["id"], creator["name"] if creator else f["name"], title,
         f"youtube:{src}" if src else None, t, utcnow())
    if src and creator and _allowed(cfg, creator):
        db.add_video("youtube", src, creator, f"https://www.youtube.com/watch?v={src}",
                     hint_seconds=t if t is not None else -1, hint_title=title, published=published)
        log.info("clip channel %s pointed at %s @ %s", f["name"], src, t)


# Twitch ---------------------------------------------------------------------
def twitch_is_live(login: str) -> bool:
    try:
        with yt_dlp.YoutubeDL(YDL) as ydl:
            info = ydl.extract_info(f"https://www.twitch.tv/{login}", download=False)
        return bool(info.get("is_live", True))
    except yt_dlp.utils.DownloadError as e:
        if "not currently live" in str(e).lower() or "offline" in str(e).lower():
            return False
        raise


def _poll_twitch(cfg, db, f) -> int:
    live = twitch_is_live(f["ident"])
    db.x("UPDATE follows SET live_now=? WHERE id=?", int(live), f["id"])
    with yt_dlp.YoutubeDL({**YDL, "extract_flat": True, "playlistend": 6}) as ydl:
        info = ydl.extract_info(f"https://www.twitch.tv/{f['ident']}/videos?filter=archives&sort=time",
                                download=False)
    entries = list(info.get("entries") or [])
    if live and entries:
        entries = entries[1:]  # newest archive is the stream still in progress
    n = _twitch_clips(cfg, db, f) if f["fast_clips"] else 0
    if not f["auto_edit"]:
        return n
    items = []
    for e in entries:
        vid = str(e.get("id", "")).lstrip("v")
        ts = e.get("timestamp")
        pub = datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None
        items.append((vid, f"https://www.twitch.tv/videos/{vid}", e.get("title"), pub))
    return n + _queue(cfg, db, f, "twitch", items)


# Kick -----------------------------------------------------------------------
def _poll_kick(cfg, db, f) -> int:
    s = requests.Session()
    s.headers.update(UA)
    ch = s.get(f"https://kick.com/api/v2/channels/{f['ident']}", timeout=20)
    ch.raise_for_status()
    live = bool((ch.json() or {}).get("livestream"))
    db.x("UPDATE follows SET live_now=? WHERE id=?", int(live), f["id"])
    n = _kick_clips(cfg, db, f, s) if f["fast_clips"] else 0
    if not f["auto_edit"]:
        return n
    r = s.get(f"https://kick.com/api/v2/channels/{f['ident']}/videos", timeout=20)
    r.raise_for_status()
    items = []
    for v in r.json() or []:
        if v.get("is_live"):
            continue
        uuid = (v.get("video") or {}).get("uuid") or v.get("uuid")
        if not uuid:
            continue
        items.append((uuid, f"https://kick.com/video/{uuid}", v.get("session_title"),
                      (v.get("created_at") or "").replace(" ", "T") + ("" if "+" in (v.get("created_at") or "") else "+00:00")))
    return n + _queue(cfg, db, f, "kick", items)


# Fast clips: the platform's own viewer-made clips -----------------------------
def _queue_fast(cfg, db, f, platform, clips) -> int:
    """clips: [(id, url, title, views, created_iso)]. Takes the most-viewed fresh ones."""
    fc = cfg.get("fast_clips", {}) or {}
    min_views, per_poll = int(fc.get("min_views", 300)), int(fc.get("max_per_poll", 3))
    per_day = int(fc.get("max_per_creator_per_day", 6))
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
    today = db.one("SELECT COUNT(*) n FROM videos WHERE follow_id=? AND platform=? AND created_at>=? "
                   "AND status!='skipped'", f["id"], platform, since)["n"]
    added = 0
    for cid, url, title, views, created in sorted(clips, key=lambda c: -(c[3] or 0)):
        if added >= per_poll or today + added >= per_day:
            break
        if (views or 0) < min_views or _too_old_hours(created, fc.get("max_age_hours", 24)):
            continue
        skip = not f["initialized"] or not _allowed(cfg, f)  # first poll just records what exists
        if db.add_video(platform, cid, f, url, title=title, published=created,
                        status="skipped" if skip else "new") and not skip:
            added += 1
            log.info("fast clip from %s: %s (%s views)", f["name"], title, views)
    return added


def _too_old_hours(created: str | None, hours) -> bool:
    if not created:
        return False
    try:
        t = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except ValueError:
        return False
    return datetime.now(timezone.utc) - t > timedelta(hours=float(hours))


def _twitch_clips(cfg, db, f) -> int:
    with yt_dlp.YoutubeDL({**YDL, "extract_flat": True, "playlistend": 25}) as ydl:
        info = ydl.extract_info(f"https://www.twitch.tv/{f['ident']}/clips?filter=clips&range=24hr", download=False)
    out = []
    for e in info.get("entries") or []:
        ts = e.get("timestamp")
        out.append((str(e.get("id")), e.get("url") or f"https://clips.twitch.tv/{e.get('id')}", e.get("title"),
                    e.get("view_count"), datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None))
    return _queue_fast(cfg, db, f, "twitch_clip", out)


def _kick_clips(cfg, db, f, s) -> int:
    r = s.get(f"https://kick.com/api/v2/channels/{f['ident']}/clips", params={"sort": "view", "time": "day"},
              timeout=20)
    r.raise_for_status()
    data = r.json()
    out = []
    for c in (data.get("clips") if isinstance(data, dict) else data) or []:
        cid = c.get("id")
        if not cid:
            continue
        out.append((str(cid), c.get("clip_url") or c.get("video_url") or f"https://kick.com/{f['ident']}?clip={cid}",
                    c.get("title"), c.get("views") or c.get("view_count"), c.get("created_at")))
    return _queue_fast(cfg, db, f, "kick_clip", out)


def recent_signal_titles(db: DB, creator: str, limit: int = 15) -> list[str]:
    rows = db.q("SELECT title FROM signals WHERE creator=? ORDER BY created_at DESC LIMIT ?", creator, limit)
    return [r["title"] for r in rows if r["title"]]
