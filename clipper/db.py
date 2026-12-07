"""SQLite storage. Each thread opens its own DB() (sqlite connections aren't thread-safe)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
-- Who we follow. kind: creator (clip their uploads/VODs) | clipper (a clip channel
-- whose Shorts point us at hot moments of `creator_follow_id`'s videos).
CREATE TABLE IF NOT EXISTS follows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,              -- youtube | twitch | kick
    ident TEXT NOT NULL,                 -- @handle / login / slug
    url TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'creator',   -- creator | clipper | repost
    fast_clips INTEGER NOT NULL DEFAULT 1,  -- grab the platform's own top clips (Twitch/Kick)
    auto_edit INTEGER NOT NULL DEFAULT 1,   -- cut our own clips from uploads/VODs
    creator_follow_id INTEGER,
    priority INTEGER NOT NULL DEFAULT 2,
    poll_minutes REAL NOT NULL DEFAULT 8,
    clipping_allowed INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    channel_id TEXT,
    last_poll TEXT,
    initialized INTEGER NOT NULL DEFAULT 0,
    live_now INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(platform, ident)
);
-- status: new -> processing -> done | skipped | failed | waiting (live / not ready)
CREATE TABLE IF NOT EXISTS videos (
    key TEXT PRIMARY KEY,                -- platform:id
    platform TEXT NOT NULL,
    vid TEXT NOT NULL,
    follow_id INTEGER,
    creator TEXT NOT NULL,
    priority INTEGER NOT NULL,
    url TEXT NOT NULL,
    title TEXT,
    published TEXT,
    hint_seconds REAL,
    hint_title TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    attempts INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS signals (
    short_id TEXT PRIMARY KEY,
    follow_id INTEGER,
    creator TEXT,
    title TEXT,
    source_key TEXT,
    source_seconds REAL,
    created_at TEXT NOT NULL
);
-- status: ready | approved | rejected | posted | previewed | failed | expired
CREATE TABLE IF NOT EXISTS clips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_key TEXT NOT NULL,
    follow_id INTEGER,
    creator TEXT NOT NULL,
    priority INTEGER NOT NULL,
    mode TEXT NOT NULL DEFAULT 'edit',   -- edit (our cut) | fast (platform clip) | repost
    group_id TEXT NOT NULL,
    part INTEGER NOT NULL DEFAULT 1,
    parts INTEGER NOT NULL DEFAULT 1,
    start REAL NOT NULL,
    end REAL NOT NULL,
    score REAL,
    heat REAL DEFAULT 0,
    is_gta6 INTEGER DEFAULT 0,
    why TEXT,
    hook TEXT,
    yt_title TEXT,
    description TEXT,
    hashtags TEXT,
    tiktok_caption TEXT,
    ig_caption TEXT,
    source_url TEXT,
    file TEXT,
    thumb TEXT,
    status TEXT NOT NULL DEFAULT 'ready',
    published TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS clips_status ON clips(status);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    clip_id INTEGER NOT NULL,
    platform TEXT NOT NULL,              -- youtube | tiktok | instagram | preview | outbox
    status TEXT NOT NULL,                -- ok | error
    external_id TEXT,
    error TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stats (
    post_id INTEGER PRIMARY KEY,
    views INTEGER, likes INTEGER, comments INTEGER,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""


MIGRATIONS = [
    ("follows", "campaign", "TEXT"),          # JSON: paid clipping campaign rules for this creator
    ("posts", "url", "TEXT"),                 # public link of the post
    ("posts", "submitted", "INTEGER NOT NULL DEFAULT 0"),  # link submitted to the campaign
]


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(str(path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        # upgrades for databases made by older versions
        for table, col, decl in MIGRATIONS:
            cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        self.conn.commit()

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

    # ------------------------------------------------------------------ follows
    def add_follow(self, platform, ident, url, name, kind="creator", priority=2, poll_minutes=8,
                   creator_follow_id=None, clipping_allowed=0, fast_clips=1, auto_edit=1) -> int:
        row = self.one("SELECT id FROM follows WHERE platform=? AND ident=?", platform, ident)
        if row:
            self.x("UPDATE follows SET active=1 WHERE id=?", row["id"])
            return row["id"]
        return self.x(
            "INSERT INTO follows(platform,ident,url,name,kind,creator_follow_id,priority,poll_minutes,"
            "clipping_allowed,fast_clips,auto_edit,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            platform, ident, url, name, kind, creator_follow_id, priority, poll_minutes,
            int(clipping_allowed), int(fast_clips), int(auto_edit), utcnow())

    def follow(self, fid):
        return self.one("SELECT * FROM follows WHERE id=?", fid)

    # ------------------------------------------------------------------ videos
    def add_video(self, platform, vid, follow, url, title=None, published=None,
                  hint_seconds=None, hint_title=None, status="new") -> bool:
        key = f"{platform}:{vid}"
        if self.one("SELECT 1 FROM videos WHERE key=?", key):
            if hint_seconds is not None:
                self.x("UPDATE videos SET hint_seconds=?, hint_title=?, "
                       "status=CASE WHEN status IN ('done','skipped') THEN 'new' ELSE status END, "
                       "attempts=0, updated_at=? WHERE key=? AND hint_seconds IS NULL",
                       hint_seconds, hint_title, utcnow(), key)
            return False
        now = utcnow()
        self.x("INSERT INTO videos(key,platform,vid,follow_id,creator,priority,url,title,published,"
               "hint_seconds,hint_title,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               key, platform, vid, follow["id"], follow["name"], follow["priority"], url, title,
               published or now, hint_seconds, hint_title, status, now, now)
        return True

    def set_video(self, key, status, note=None):
        self.x("UPDATE videos SET status=?, note=?, updated_at=? WHERE key=?", status, note, utcnow(), key)

    def next_video(self):
        return self.one(
            "SELECT * FROM videos WHERE status='new' AND attempts < 3 "
            "ORDER BY (platform LIKE '%\\_clip' ESCAPE '\\' OR platform LIKE '%\\_repost' ESCAPE '\\') DESC, "
            "(hint_seconds IS NOT NULL) DESC, priority ASC, published DESC LIMIT 1")

    # ------------------------------------------------------------------ clips/posts
    def add_clip(self, **kw) -> int:
        kw.setdefault("created_at", utcnow())
        if isinstance(kw.get("hashtags"), list):
            kw["hashtags"] = json.dumps(kw["hashtags"])
        cols = ",".join(kw)
        return self.x(f"INSERT INTO clips({cols}) VALUES({','.join('?' for _ in kw)})", *kw.values())

    def add_post(self, clip_id, platform, status, external_id=None, error=None, url=None):
        return self.x("INSERT INTO posts(clip_id,platform,status,external_id,error,url,created_at) "
                      "VALUES(?,?,?,?,?,?,?)", clip_id, platform, status, external_id, error, url, utcnow())
