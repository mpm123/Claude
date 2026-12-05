"""Views tracking, self-learning from our own results, and niche research.

Both learning jobs write sections of learned_rules.md, which the moment picker and
caption writer read on every clip.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

import yt_dlp
from pydantic import BaseModel

from .db import DB, utcnow

log = logging.getLogger("analytics")


# ------------------------------------------------------------------ views
def refresh_stats(cfg, db: DB) -> int:
    from .posters import connected_posters
    since = (datetime.now(timezone.utc) - timedelta(days=21)).isoformat(timespec="seconds")
    n = 0
    for poster in connected_posters(cfg):
        rows = db.q("SELECT id, external_id FROM posts WHERE platform=? AND status='ok' AND external_id IS NOT NULL "
                    "AND created_at>=?", poster.name, since)
        if not rows:
            continue
        mod = __import__(f"clipper.posters.{poster.name}", fromlist=["views"])
        try:
            got = mod.views(cfg, [r["external_id"] for r in rows])
        except Exception as e:  # noqa: BLE001
            log.warning("couldn't fetch %s views: %s", poster.name, e)
            continue
        for r in rows:
            if r["external_id"] in got:
                db.x("INSERT INTO stats(post_id,views,fetched_at) VALUES(?,?,?) ON CONFLICT(post_id) "
                     "DO UPDATE SET views=excluded.views, fetched_at=excluded.fetched_at",
                     r["id"], got[r["external_id"]], utcnow())
                n += 1
    return n


def clip_views(db: DB, days: int = 30) -> list:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    return db.q("SELECT c.*, SUM(s.views) views FROM clips c JOIN posts p ON p.clip_id=c.id JOIN stats s "
                "ON s.post_id=p.id WHERE p.created_at>=? GROUP BY c.id ORDER BY views DESC", since)


# ------------------------------------------------------------------ learned rules file
def _write_section(cfg, name: str, body: str) -> None:
    p = cfg.learned_rules_path()
    text = p.read_text(encoding="utf-8") if p.exists() else "# Learned rules\n\nWritten by the bot. Safe to edit.\n"
    start, end = f"<!-- {name} -->", f"<!-- /{name} -->"
    block = f"{start}\n## {name} (updated {datetime.now().date()})\n{body.strip()}\n{end}"
    if start in text and end in text:
        text = re.sub(re.escape(start) + r".*?" + re.escape(end), lambda _m: block, text, flags=re.S)
    else:
        text = text.rstrip() + "\n\n" + block + "\n"
    p.write_text(text, encoding="utf-8")


class Rules(BaseModel):
    rules: list[str]


def _ask_rules(cfg, prompt: str) -> list[str]:
    from .picker import _parse
    out = _parse(cfg, "You analyse short-form video performance for a gaming/streamer clip channel and "
                      "turn it into short, concrete, testable rules (hooks, length, moment types, titles, "
                      "captions, hashtags, posting times). No generic advice; every rule must come from the data.",
                 prompt, Rules)
    return out.rules if out else []


def learn_from_results(cfg, db: DB) -> bool:
    rows = clip_views(db)
    if len(rows) < 10:
        log.info("learning: need 10+ posts with view counts (have %d)", len(rows))
        return False
    def fmt(r):
        return (f"{r['views']} views | {r['creator']} | {r['mode']} | {r['end'] - r['start']:.0f}s | "
                f"score {r['score']} heat {r['heat']} | hook: {r['hook']} | title: {r['yt_title']} | "
                f"tags: {r['hashtags']} | posted {r['created_at'][:16]}")
    k = min(12, len(rows) // 2)
    prompt = ("Our best performing clips:\n" + "\n".join(fmt(r) for r in rows[:k]) +
              "\n\nOur worst performing clips:\n" + "\n".join(fmt(r) for r in rows[-k:]) +
              "\n\nWrite 5-10 rules for what to do more of and less of.")
    rules = _ask_rules(cfg, prompt)
    if rules:
        _write_section(cfg, "From our own results", "\n".join(f"- {r}" for r in rules))
    return bool(rules)


def research(cfg, db: DB, extra_queries: list[str] | None = None, per_query: int = 12) -> bool:
    """Study top Shorts in the niche: clip channels we follow + searches for our creators."""
    queries = list(extra_queries or [])
    for f in db.q("SELECT name FROM follows WHERE active=1 AND kind='creator'"):
        queries.append(f"{f['name']} clips #shorts")
    queries.append("gta 6 funny moments #shorts")
    shorts = []
    ydl_flat = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": True}
    for f in db.q("SELECT url FROM follows WHERE active=1 AND kind='clipper' AND platform='youtube'"):
        try:
            with yt_dlp.YoutubeDL({**ydl_flat, "playlistend": 40}) as ydl:
                info = ydl.extract_info(f["url"] + "/shorts", download=False)
            shorts += [e for e in info.get("entries") or []]
        except Exception as e:  # noqa: BLE001
            log.warning("research: %s: %s", f["url"], e)
    for q in queries:
        try:
            with yt_dlp.YoutubeDL(ydl_flat) as ydl:
                info = ydl.extract_info(f"ytsearch{per_query * 2}:{q}", download=False)
            shorts += [e for e in info.get("entries") or [] if (e.get("duration") or 61) <= 180]
        except Exception as e:  # noqa: BLE001
            log.warning("research: %s: %s", q, e)
    seen, top = set(), []
    for e in sorted(shorts, key=lambda e: -(e.get("view_count") or 0)):
        if e.get("id") in seen:
            continue
        seen.add(e.get("id"))
        top.append(e)
        if len(top) >= 40:
            break
    if not top:
        log.warning("research: found nothing (is YouTube reachable?)")
        return False
    details = []
    for e in top[:25]:
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
                d = ydl.extract_info(f"https://www.youtube.com/shorts/{e['id']}", download=False)
            tags = re.findall(r"#\w+", (d.get("title") or "") + " " + (d.get("description") or ""))
            details.append(f"{d.get('view_count')} views | {d.get('duration')}s | {d.get('channel')} | "
                           f"title: {d.get('title')} | hashtags: {' '.join(tags[:8])} | "
                           f"uploaded {d.get('upload_date')} ts {d.get('timestamp')}")
        except Exception:  # noqa: BLE001
            continue
    tag_count = Counter(t.lower() for line in details for t in re.findall(r"#\w+", line))
    prompt = ("Top-performing Shorts in our niche right now:\n" + "\n".join(details) +
              f"\n\nMost used hashtags: {tag_count.most_common(20)}\n\nWrite 6-12 rules about length, "
              "title style, hook wording, hashtags and posting times that our clips should copy.")
    rules = _ask_rules(cfg, prompt)
    if rules:
        _write_section(cfg, "From niche research", "\n".join(f"- {r}" for r in rules))
        db.kv_set("last_research", utcnow())
    return bool(rules)


# ------------------------------------------------------------------ summary
def daily_summary(cfg, db: DB) -> str:
    from . import scheduler
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
    posts = db.q("SELECT platform, status FROM posts WHERE created_at>=?", since)
    ok = Counter(p["platform"] for p in posts if p["status"] == "ok")
    errs = sum(1 for p in posts if p["status"] == "error")
    made = db.one("SELECT COUNT(*) n FROM clips WHERE created_at>=?", since)["n"]
    waiting = db.one("SELECT COUNT(*) n FROM clips WHERE status IN ('ready','approved')")["n"]
    st = scheduler.status(cfg, db)
    lines = [f"mode: {st['mode']} | ramp step {st['step']} ({st['per_day']}/day) {st['ramp_note']}",
             f"clips made (24h): {made}, waiting: {waiting}",
             "posts (24h): " + (", ".join(f"{k} {v}" for k, v in ok.items()) or "none"),
             f"upload errors: {errs}"]
    best = clip_views(db, days=1)
    if best:
        lines.append(f"top clip: {best[0]['yt_title']} ({best[0]['views']} views)")
    return "\n".join(lines)
