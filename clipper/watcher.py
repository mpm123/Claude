"""Polls each watched channel's RSS feed for new uploads (no API key needed).

videos mode  -> new uploads go into the processing queue.
signal mode  -> new Shorts from clipping channels are read for a link to the
                ORIGINAL video + timestamp. We then cut our own clip of that
                moment from the original. The clipper's own edit is never reposted.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone

import feedparser
import yt_dlp

from .config import Channel, Config
from .db import DB, utcnow

log = logging.getLogger("watcher")

RSS = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
YDL_QUIET = {"quiet": True, "no_warnings": True, "skip_download": True}

# youtu.be/ID?t=90, youtube.com/watch?v=ID&t=1h2m3s, youtube.com/live/ID?t=123
LINK_RE = re.compile(
    r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:[^\s]*&)?v=|live/|shorts/))([A-Za-z0-9_-]{11})([^\s]*)")
T_RE = re.compile(r"[?&#]t=(?:(\d+)h)?(?:(\d+)m)?(\d+)s?")


def resolve_channel_id(db: DB, handle: str) -> str | None:
    row = db.one("SELECT channel_id FROM channel_ids WHERE handle=?", handle)
    if row:
        return row["channel_id"]
    url = f"https://www.youtube.com/{handle}/videos"
    try:
        with yt_dlp.YoutubeDL({**YDL_QUIET, "extract_flat": True, "playlist_items": "1"}) as ydl:
            info = ydl.extract_info(url, download=False)
        cid = info.get("channel_id") or info.get("id")
    except Exception as e:  # noqa: BLE001
        log.warning("could not resolve %s: %s", handle, e)
        return None
    if cid and cid.startswith("UC"):
        db.x("INSERT OR REPLACE INTO channel_ids(handle,channel_id) VALUES(?,?)", handle, cid)
        return cid
    return None


def parse_timestamp(rest: str) -> float | None:
    m = T_RE.search(rest)
    if not m:
        return None
    h, mi, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + s


def find_source(description: str, own_id: str):
    """Return (video_id, seconds) of the first linked YouTube video that isn't the Short itself."""
    for vid, rest in LINK_RE.findall(description or ""):
        if vid != own_id:
            return vid, parse_timestamp(rest)
    return None, None


def poll_channel(cfg: Config, db: DB, ch: Channel) -> int:
    """Poll one channel. Returns number of new items queued."""
    cid = ch.channel_id or resolve_channel_id(db, ch.handle)
    if not cid:
        return 0
    feed = feedparser.parse(RSS.format(cid))
    entries = feed.entries or []
    state = db.one("SELECT * FROM channel_state WHERE handle=?", ch.handle)
    first_run = not state or not state["initialized"]
    backfill = int(cfg.get("backfill_per_channel", 2))
    max_age = timedelta(days=float(cfg.get("max_video_age_days", 3)))
    added = 0

    for i, e in enumerate(entries):
        vid = e.get("yt_videoid")
        if not vid:
            continue
        link = e.get("link", f"https://www.youtube.com/watch?v={vid}")
        published = e.get("published")
        is_short = "/shorts/" in link
        try:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(published)
        except Exception:  # noqa: BLE001
            age = timedelta(0)
        # On the very first poll only take the newest few, so we don't flood.
        skip_old = (first_run and i >= backfill) or age > max_age

        if ch.mode == "signal":
            if not is_short or db.one("SELECT 1 FROM signals WHERE short_id=?", vid):
                continue
            src_id = src_t = None
            if not skip_old:
                src_id, src_t = _source_for_short(vid)
            db.x("INSERT OR IGNORE INTO signals(short_id,creator,channel,title,source_video_id,source_seconds,created_at)"
                 " VALUES(?,?,?,?,?,?,?)", vid, ch.creator, ch.handle, e.get("title"), src_id, src_t, utcnow())
            if src_id and cfg.creator_allowed(ch.creator):
                db.add_video(src_id, ch.creator, ch.priority, f"https://www.youtube.com/watch?v={src_id}",
                             source_channel=ch.handle, hint_seconds=src_t if src_t is not None else -1,
                             hint_title=e.get("title"), published=published)
                added += 1
                log.info("signal %s -> source %s @ %s (%s)", vid, src_id, src_t, e.get("title"))
        else:
            if is_short:
                continue  # creator's own Shorts are already short-form; skip
            status = "skipped" if skip_old or not cfg.creator_allowed(ch.creator) else "new"
            if db.add_video(vid, ch.creator, ch.priority, link, title=e.get("title"),
                            published=published, source_channel=ch.handle, status=status) and status == "new":
                added += 1
                log.info("new video %s: %s (%s)", vid, e.get("title"), ch.creator)

    db.x("INSERT INTO channel_state(handle,last_poll,initialized) VALUES(?,?,1) "
         "ON CONFLICT(handle) DO UPDATE SET last_poll=excluded.last_poll, initialized=1", ch.handle, utcnow())
    return added


def _source_for_short(short_id: str):
    try:
        with yt_dlp.YoutubeDL(YDL_QUIET) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/shorts/{short_id}", download=False)
        return find_source(info.get("description", ""), short_id)
    except Exception as e:  # noqa: BLE001
        log.warning("could not read short %s: %s", short_id, e)
        return None, None


def due_channels(cfg: Config, db: DB) -> list[Channel]:
    now = datetime.now(timezone.utc)
    out = []
    for ch in cfg.channels:
        row = db.one("SELECT last_poll FROM channel_state WHERE handle=?", ch.handle)
        if not row or not row["last_poll"]:
            out.append(ch)
            continue
        last = datetime.fromisoformat(row["last_poll"])
        if now - last >= timedelta(minutes=ch.poll_minutes):
            out.append(ch)
    return out


def recent_signal_titles(db: DB, creator: str, limit: int = 15) -> list[str]:
    rows = db.q("SELECT title FROM signals WHERE creator=? ORDER BY created_at DESC LIMIT ?", creator, limit)
    return [r["title"] for r in rows if r["title"]]
