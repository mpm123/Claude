"""Which clip to post next, and when. Phases switch automatically by date."""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from .db import DB


def current_phase(cfg, now: datetime) -> dict:
    phases = sorted(cfg["schedule"]["phases"], key=lambda p: p["start"])
    today = now.date().isoformat()
    chosen = phases[0]
    for p in phases:
        if p["start"] <= today:
            chosen = p
    return chosen


def _local_day_start_utc(cfg, now: datetime) -> str:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc).isoformat(timespec="seconds")


def posts_today(cfg, db: DB, now: datetime, platform: str | None = None) -> int:
    since = _local_day_start_utc(cfg, now)
    if platform:
        return db.one("SELECT COUNT(*) n FROM posts WHERE status='ok' AND platform=? AND created_at>=?",
                      platform, since)["n"]
    from .posters import enabled_posters
    names = [p.name for p in enabled_posters(cfg) if p.counts_as_post] or ["outbox"]
    marks = ",".join("?" for _ in names)
    return db.one(f"SELECT COUNT(DISTINCT clip_id) n FROM posts WHERE status='ok' "
                  f"AND platform IN ({marks}) AND created_at>=?", *names, since)["n"]


def recent_errors(db: DB, hours: int = 6) -> int:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    return db.one("SELECT COUNT(*) n FROM posts WHERE status='error' AND created_at>=?", since)["n"]


def in_active_hours(phase: dict, now: datetime) -> bool:
    lo, hi = phase.get("active_hours", [0, 24])
    return lo <= now.hour < hi


def can_post_now(cfg, db: DB, now: datetime) -> tuple[bool, str]:
    phase = current_phase(cfg, now)
    pause = db.kv_get("pause_until")
    if pause and now < datetime.fromisoformat(pause):
        return False, f"paused until {pause}"
    if not in_active_hours(phase, now):
        return False, "outside active hours"
    if posts_today(cfg, db, now) >= phase["posts_per_day"]:
        return False, "daily cap reached"
    nxt = db.kv_get("next_post_at")
    if nxt and now < datetime.fromisoformat(nxt):
        return False, f"next slot {nxt}"
    return True, "ok"


def schedule_next(cfg, db: DB, now: datetime) -> datetime:
    """Pick an irregular next post time based on the phase and recent errors."""
    phase = current_phase(cfg, now)
    lo, hi = phase.get("active_hours", [0, 24])
    span_min = (hi - lo) * 60
    avg_gap = max(phase["min_gap_minutes"], span_min / max(1, phase["posts_per_day"]))
    gap = avg_gap * random.uniform(0.6, 1.25) + random.uniform(0, phase.get("jitter_minutes", 0))
    gap = max(gap, phase["min_gap_minutes"])
    errs = recent_errors(db)
    th = cfg["schedule"].get("error_slowdown_threshold", 3)
    if errs >= th:
        gap *= 2
    nxt = now + timedelta(minutes=gap, seconds=random.randint(0, 59))
    db.kv_set("next_post_at", nxt.isoformat(timespec="seconds"))
    return nxt


def next_clip(cfg, db: DB):
    """Finish the video we're in the middle of first; otherwise GTA 6 > priority > freshness.
    Within a video, clips go out in chronological order."""
    max_age = float(cfg.get("max_clip_age_days", 5))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age)).isoformat(timespec="seconds")
    db.x("UPDATE clips SET status='skipped' WHERE status='ready' AND created_at < ?", cutoff)

    row = db.one(
        "SELECT c.* FROM clips c WHERE c.status='ready' AND c.video_id IN "
        "(SELECT video_id FROM clips WHERE status='posted') ORDER BY c.start LIMIT 1")
    if row:
        return row
    vid = db.one(
        "SELECT video_id, MAX(is_gta6) g, MIN(priority) p, MAX(published) pub FROM clips "
        "WHERE status='ready' GROUP BY video_id ORDER BY g DESC, p ASC, pub DESC LIMIT 1")
    if not vid:
        return None
    return db.one("SELECT * FROM clips WHERE status='ready' AND video_id=? ORDER BY start LIMIT 1",
                  vid["video_id"])
