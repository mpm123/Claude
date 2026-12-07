"""Decides what gets posted and when.

- Ramp-up: per-day cap grows step by step (2 -> 5 -> 10 -> 20 by default), and only
  moves up when views per post held up.
- Each slot posts the strongest eligible clip (score, chat/audio heat, GTA 6, creator
  priority, freshness, your approval).
- Multi-part clips: once part 1 is out, the next part follows 20-45 minutes later.
- preview mode records what WOULD be posted; live mode posts to connected accounts.
"""
from __future__ import annotations

import logging
import random
from datetime import datetime, timedelta, timezone

from . import alerts, campaigns
from .db import DB, utcnow
from .posters import connected_posters, outbox_copy

log = logging.getLogger("scheduler")


def _mode(cfg) -> str:
    return cfg["posting"].get("mode", "preview")


def _k(cfg, name: str) -> str:
    return f"{_mode(cfg)}:{name}"


# ------------------------------------------------------------------ ramp
def avg_views(db: DB, since: str, until: str | None = None) -> float | None:
    rows = db.q("SELECT s.views FROM stats s JOIN posts p ON p.id=s.post_id WHERE p.created_at>=? "
                "AND p.created_at<? AND s.views IS NOT NULL", since, until or "9999")
    return sum(r["views"] for r in rows) / len(rows) if rows else None


def ramp(cfg, db: DB, now: datetime) -> dict:
    """{'step', 'per_day', 'entered', 'note'}; advances the step when it's due."""
    steps = cfg["posting"]["ramp"]
    st = db.kv_get(_k(cfg, "ramp"))
    if not st:
        return {"step": 0, "per_day": steps[0]["per_day"], "entered": None, "note": "starts at first post"}
    i, entered = st["step"], datetime.fromisoformat(st["entered"])
    note = ""
    if i < len(steps) - 1 and now - entered >= timedelta(days=steps[i].get("days", 7)):
        ok = True
        if cfg["posting"].get("ramp_requires_growth") and _mode(cfg) == "live" and st.get("prev_entered"):
            cur = avg_views(db, entered.astimezone(timezone.utc).isoformat())
            prev = avg_views(db, st["prev_entered"], entered.astimezone(timezone.utc).isoformat())
            if cur is not None and prev and cur < prev * (1 - cfg["posting"].get("ramp_max_drop", 0.25)):
                ok = False
                note = f"holding: views/post fell {cur:.0f} vs {prev:.0f}"
        if ok:
            st = {"step": i + 1, "entered": now.isoformat(timespec="seconds"),
                  "prev_entered": entered.astimezone(timezone.utc).isoformat()}
            db.kv_set(_k(cfg, "ramp"), st)
            alerts.send(cfg, "posting ramp up", f"now {steps[i + 1]['per_day']} posts/day")
            i = i + 1
    return {"step": st["step"], "per_day": steps[st["step"]]["per_day"], "entered": st["entered"], "note": note}


def _start_ramp(cfg, db, now):
    if not db.kv_get(_k(cfg, "ramp")):
        db.kv_set(_k(cfg, "ramp"), {"step": 0, "entered": now.isoformat(timespec="seconds")})


# ------------------------------------------------------------------ counting
def _day_start_utc(now: datetime) -> str:
    return now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat(timespec="seconds")


def posted_today(cfg, db: DB, now: datetime) -> int:
    plat = "preview" if _mode(cfg) == "preview" else "live"
    sql = ("SELECT COUNT(DISTINCT p.clip_id) n FROM posts p JOIN clips c ON c.id=p.clip_id WHERE p.status='ok' "
           "AND c.part=1 AND p.created_at>=? AND " + ("p.platform='preview'" if plat == "preview" else
                                                      "p.platform IN ('youtube','tiktok','instagram')"))
    return db.one(sql, _day_start_utc(now))["n"]


def posted_today_on(db: DB, now: datetime, platform: str) -> int:
    return db.one("SELECT COUNT(*) n FROM posts WHERE status='ok' AND platform=? AND created_at>=?",
                  platform, _day_start_utc(now))["n"]


def recent_errors(db: DB, hours: int = 6) -> int:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    return db.one("SELECT COUNT(*) n FROM posts WHERE status='error' AND created_at>=?", since)["n"]


# ------------------------------------------------------------------ choosing
def rank(c, now_utc: datetime) -> float:
    try:
        age_h = (now_utc - datetime.fromisoformat(c["created_at"])).total_seconds() / 3600
    except (TypeError, ValueError):
        age_h = 0
    return ((c["score"] or 0) * 10 + (c["heat"] or 0) * 3 + c["is_gta6"] * 15 + (6 - 3 * c["priority"])
            + (20 if c["status"] == "approved" else 0) + (5 if c["mode"] == "fast" else 0) - age_h * 0.8)


def candidates(cfg, db: DB) -> list:
    max_age = float(cfg["posting"].get("max_clip_age_days", 4))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age)).isoformat(timespec="seconds")
    db.x("UPDATE clips SET status='expired' WHERE status IN ('ready','approved') AND created_at < ?", cutoff)
    statuses = ("approved",) if cfg["posting"].get("require_approval", True) else ("ready", "approved")
    rows = db.q(f"SELECT * FROM clips WHERE part=1 AND status IN ({','.join('?' * len(statuses))})", *statuses)
    now = datetime.now(timezone.utc)
    return sorted(rows, key=lambda c: -rank(c, now))


def next_part_due(db: DB, now_utc: datetime):
    """A later part whose previous part is out and whose gap has passed."""
    for c in db.q("SELECT * FROM clips WHERE part>1 AND status IN ('ready','approved') ORDER BY part"):
        prev = db.one("SELECT c.status, MAX(p.created_at) t FROM clips c LEFT JOIN posts p ON p.clip_id=c.id "
                      "AND p.status='ok' WHERE c.group_id=? AND c.part=?", c["group_id"], c["part"] - 1)
        if prev and prev["status"] in ("posted", "previewed") and prev["t"]:
            due = db.kv_get(f"part_due:{c['id']}")
            if not due:
                due = (datetime.fromisoformat(prev["t"]) + timedelta(
                    minutes=random.uniform(*db_part_gap()))).isoformat(timespec="seconds")
                db.kv_set(f"part_due:{c['id']}", due)
            if now_utc >= datetime.fromisoformat(due):
                return c
    return None


_PART_GAP = (20, 45)


def db_part_gap():
    return _PART_GAP


# ------------------------------------------------------------------ posting
def can_post(cfg, db: DB, now: datetime) -> tuple[bool, str]:
    p = cfg["posting"]
    pause = db.kv_get("pause_until")
    if pause and now < datetime.fromisoformat(pause):
        return False, f"paused until {pause}"
    lo, hi = p.get("active_hours", [0, 24])
    if not lo <= now.hour < hi:
        return False, "outside posting hours"
    if posted_today(cfg, db, now) >= ramp(cfg, db, now)["per_day"]:
        return False, "today's limit reached"
    nxt = db.kv_get(_k(cfg, "next_post_at"))
    if nxt and now < datetime.fromisoformat(nxt):
        return False, f"next slot {datetime.fromisoformat(nxt).strftime('%H:%M')}"
    return True, "ok"


def _schedule_next(cfg, db: DB, now: datetime) -> datetime:
    p = cfg["posting"]
    lo, hi = p.get("active_hours", [0, 24])
    per_day = ramp(cfg, db, now)["per_day"]
    avg = max(p.get("min_gap_minutes", 25), (hi - lo) * 60 / max(1, per_day))
    gap = max(p.get("min_gap_minutes", 25), avg * random.uniform(0.55, 1.3))
    if recent_errors(db) >= p.get("error_slowdown_threshold", 3):
        gap *= 2
    nxt = now + timedelta(minutes=gap, seconds=random.randint(0, 59))
    db.kv_set(_k(cfg, "next_post_at"), nxt.isoformat(timespec="seconds"))
    return nxt


def publish(cfg, db: DB, clip) -> bool:
    """Send one clip (one part) out. Returns True if it went out somewhere."""
    now = cfg.now()
    if _mode(cfg) == "preview":
        db.add_post(clip["id"], "preview", "ok")
        db.x("UPDATE clips SET status='previewed' WHERE id=?", clip["id"])
        _start_ramp(cfg, db, now)
        log.info("[preview] would post #%s: %s", clip["id"], clip["yt_title"])
        return True
    posters = connected_posters(cfg)
    if not posters:
        log.warning("live mode but no accounts connected; nothing posted")
        return False
    camp = campaigns.rules(db.follow(clip["follow_id"])) if clip["follow_id"] else None
    allowed = campaigns.platforms(camp)
    if allowed:  # a campaign creator: only the platforms the campaign pays for
        posters = [p for p in posters if p.name in allowed]
        if not posters:
            log.warning("#%s skipped: campaign pays only for %s and none of those is connected", clip["id"], allowed)
            db.x("UPDATE clips SET status='failed' WHERE group_id=?", clip["group_id"])  # don't block the queue
            return False
    any_ok = False
    for poster in posters:
        if poster.name == "youtube" and posted_today_on(db, now, "youtube") >= cfg["posting"]["youtube"].get("daily_upload_cap", 6):
            continue
        try:
            ext = poster.post(cfg, clip)
            try:
                url = poster.post_url(cfg, ext)
            except Exception:  # noqa: BLE001
                url = None
            db.add_post(clip["id"], poster.name, "ok", external_id=ext, url=url)
            any_ok = True
            log.info("posted #%s to %s (%s)", clip["id"], poster.name, url or ext)
            if camp:
                where = url or f"{poster.name} drafts: post it from the app, then submit the link"
                alerts.send(cfg, f"SUBMIT to {camp['name']} now",
                            f"{clip['yt_title']}\n{where}\n{camp.get('url', '')}\n"
                            f"(submit within {camp.get('submit_minutes', 30)} min)", urgent=True)
        except Exception as e:  # noqa: BLE001
            msg = f"{type(e).__name__}: {e}"
            db.add_post(clip["id"], poster.name, "error", error=msg[:2000])
            log.error("%s upload failed: %s", poster.name, msg)
            urgent = any(k in msg.lower() for k in ("forbidden", "suspend", "strike", "terminat", "limit",
                                                    "quota", "spam", "policy", "block", "restrict"))
            alerts.send(cfg, f"{poster.name} upload failed", f"{clip['yt_title']}\n{msg[:500]}", urgent=urgent)
    if any_ok:
        db.x("UPDATE clips SET status='posted' WHERE id=?", clip["id"])
        _start_ramp(cfg, db, now)
        if cfg["posting"].get("outbox", True):
            outbox_copy(cfg, clip)
    elif db.one("SELECT COUNT(*) n FROM posts WHERE clip_id=? AND status='error'", clip["id"])["n"] >= 3:
        db.x("UPDATE clips SET status='failed' WHERE id=?", clip["id"])
    th = cfg["posting"].get("error_slowdown_threshold", 3)
    if recent_errors(db) >= th * 2 and not db.kv_get("pause_until"):
        until = (now + timedelta(hours=6)).isoformat(timespec="seconds")
        db.kv_set("pause_until", until)
        alerts.send(cfg, "posting paused 6h", f"Too many upload errors; paused until {until}.", urgent=True)
    return any_ok


def tick(cfg, db: DB) -> None:
    """Called every ~30 s by the main loop."""
    global _PART_GAP
    _PART_GAP = tuple(cfg["posting"].get("part_gap_minutes", [20, 45]))
    now = cfg.now()
    pause = db.kv_get("pause_until")
    if pause and now >= datetime.fromisoformat(pause):
        db.x("DELETE FROM kv WHERE key='pause_until'")
    part = next_part_due(db, datetime.now(timezone.utc))
    if part and not (pause and now < datetime.fromisoformat(pause)):
        publish(cfg, db, part)  # finish the story; parts don't wait for a normal slot
        return
    ok, _why = can_post(cfg, db, now)
    if not ok:
        return
    cands = candidates(cfg, db)
    if not cands:
        return
    if not publish(cfg, db, cands[0]):
        return  # nothing went out (e.g. live mode with no accounts): keep the slot open
    nxt = _schedule_next(cfg, db, now)
    log.info("next post slot %s (%s/day)", nxt.strftime("%a %H:%M"), ramp(cfg, db, now)["per_day"])


def post_now(cfg, db: DB, clip_id: int) -> bool:
    clip = db.one("SELECT * FROM clips WHERE id=?", clip_id)
    return publish(cfg, db, clip) if clip else False


def status(cfg, db: DB) -> dict:
    now = cfg.now()
    r = ramp(cfg, db, now)
    ok, why = can_post(cfg, db, now)
    return {"mode": _mode(cfg), "per_day": r["per_day"], "step": r["step"] + 1, "ramp_note": r["note"],
            "posted_today": posted_today(cfg, db, now), "can_post": ok, "why": why,
            "next_post_at": db.kv_get(_k(cfg, "next_post_at")), "now": utcnow()}
