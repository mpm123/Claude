"""SQLite storage: what we've seen, the clips we made, and what we posted.

Every thread opens its own connection (sqlite connections aren't thread-safe).
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS channel_ids (
    handle TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS channel_state (
    handle TEXT PRIMARY KEY,
    last_poll TEXT,
    initialized INTEGER DEFAULT 0
);
-- Every video we've noticed. status: new -> processing -> done | skipped | failed | waiting
CREATE TABLE IF NOT EXISTS videos (
    video_id TEXT PRIMARY KEY,
    creator TEXT NOT NULL,
    priority INTEGER NOT NULL,
    source_channel TEXT,
    title TEXT,
    url TEXT NOT NULL,
    published TEXT,
    hint_seconds REAL,         -- set when a clipping channel pointed at a moment
    hint_title TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    attempts INTEGER DEFAULT 0,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
-- Shorts from clipping channels: used only as signals, never reposted.
CREATE TABLE IF NOT EXISTS signals (
    short_id TEXT PRIMARY KEY,
    creator TEXT NOT NULL,
    channel TEXT,
    title TEXT,
    source_video_id TEXT,
    source_seconds REAL,
    created_at TEXT NOT NULL
);
-- status: ready -> posted | failed | skipped
CREATE TABLE IF NOT EXISTS clips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id TEXT NOT NULL,
    creator TEXT NOT NULL,
    priority INTEGER NOT NULL,
    start REAL NOT NULL,
    end REAL NOT NULL,
    score REAL,
    is_gta6 INTEGER DEFAULT 0,
    hook TEXT,
    yt_title TEXT,
    description TEXT,
    hashtags TEXT,             -- json list
    tiktok_caption TEXT,
    file TEXT,
    status TEXT NOT NULL DEFAULT 'ready',
    published TEXT,            -- source video publish time (freshness)
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    clip_id INTEGER NOT NULL,
    platform TEXT NOT NULL,
    status TEXT NOT NULL,      -- ok | error
    external_id TEXT,
    error TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(str(path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # -- generic -------------------------------------------------------------
    def q(self, sql: str, *args) -> list[sqlite3.Row]:
        return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, *args) -> sqlite3.Row | None:
        return self.conn.execute(sql, args).fetchone()

    def x(self, sql: str, *args) -> int:
        cur = self.conn.execute(sql, args)
        self.conn.commit()
        return cur.lastrowid

    def kv_get(self, key: str, default=None):
        row = self.one("SELECT value FROM kv WHERE key=?", key)
        return json.loads(row["value"]) if row else default

    def kv_set(self, key: str, value) -> None:
        self.x("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               key, json.dumps(value))

    # -- videos --------------------------------------------------------------
    def add_video(self, video_id, creator, priority, url, title=None, published=None,
                  source_channel=None, hint_seconds=None, hint_title=None, status="new") -> bool:
        """Returns True if this is a new video."""
        if self.one("SELECT 1 FROM videos WHERE video_id=?", video_id):
            if hint_seconds is not None:
                # A clipper pointed at a video we already know: remember the hint
                # and re-open it if we finished it without that moment.
                self.x("UPDATE videos SET hint_seconds=?, hint_title=?, "
                       "status=CASE WHEN status IN ('done','skipped') THEN 'new' ELSE status END, "
                       "updated_at=? WHERE video_id=? AND hint_seconds IS NULL",
                       hint_seconds, hint_title, utcnow(), video_id)
            return False
        now = utcnow()
        self.x("INSERT INTO videos(video_id,creator,priority,source_channel,title,url,published,"
               "hint_seconds,hint_title,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               video_id, creator, priority, source_channel, title, url, published,
               hint_seconds, hint_title, status, now, now)
        return True

    def set_video(self, video_id, status, note=None):
        self.x("UPDATE videos SET status=?, note=?, updated_at=? WHERE video_id=?",
               status, note, utcnow(), video_id)

    def next_video(self):
        """Hinted (clipper-signalled) videos first, then GTA-ish priority/freshness."""
        return self.one(
            "SELECT * FROM videos WHERE status='new' AND attempts < 3 "
            "ORDER BY (hint_seconds IS NOT NULL) DESC, priority ASC, published DESC LIMIT 1")

    # -- clips ---------------------------------------------------------------
    def add_clip(self, **kw) -> int:
        kw.setdefault("created_at", utcnow())
        if isinstance(kw.get("hashtags"), list):
            kw["hashtags"] = json.dumps(kw["hashtags"])
        cols = ",".join(kw)
        qs = ",".join("?" for _ in kw)
        return self.x(f"INSERT INTO clips({cols}) VALUES({qs})", *kw.values())

    def add_post(self, clip_id, platform, status, external_id=None, error=None):
        self.x("INSERT INTO posts(clip_id,platform,status,external_id,error,created_at) VALUES(?,?,?,?,?,?)",
               clip_id, platform, status, external_id, error, utcnow())
