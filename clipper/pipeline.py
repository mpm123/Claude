"""Turns one queued video into finished clips: download -> transcribe -> pick -> render."""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

from . import editor, media, picker
from .db import DB
from .watcher import recent_signal_titles

log = logging.getLogger("pipeline")
HINT_WINDOW = 180  # seconds either side of a clipper's timestamp


def process_video(cfg, db: DB, row) -> int:
    """Returns number of clips made. Updates the video's status."""
    vid = row["video_id"]
    db.x("UPDATE videos SET status='processing', attempts=attempts+1 WHERE video_id=?", vid)
    try:
        info = media.probe(row["url"])
    except media.NotReady as e:
        db.set_video(vid, "waiting", f"not ready: {e}")
        return 0
    duration = float(info.get("duration") or 0)
    title = row["title"] or info.get("title", "")
    creator = cfg.creator(row["creator"])
    max_len = cfg["clips"]["max_video_minutes"] * 60

    section = None
    hint = row["hint_seconds"]
    if hint is not None and hint >= 0:
        section = (max(0.0, hint - HINT_WINDOW), min(duration or hint + HINT_WINDOW, hint + HINT_WINDOW))
    elif duration > max_len:
        db.set_video(vid, "vod_later", f"{duration / 3600:.1f} h long: left for the VOD sweep phase")
        return 0

    work = cfg.work_dir / "videos" / (f"{vid}_{int(section[0])}" if section else vid)
    src = media.download(row["url"], work, section=section)
    segments = media.transcribe(src, cfg["whisper"]["model"], cfg["whisper"].get("device", "auto"))
    if sum(len(s["text"]) for s in segments) < 200:
        db.set_video(vid, "skipped", "not enough speech to clip")
        _cleanup(cfg, work)
        return 0
    file_duration = (section[1] - section[0]) if section else duration

    moments = picker.pick_moments(
        cfg, creator=row["creator"], credit=creator.get("credit", row["creator"]), title=title,
        transcript=media.transcript_for_prompt(segments), duration=file_duration,
        hint=row["hint_title"] if hint is not None else None,
        trend_titles=recent_signal_titles(db, row["creator"]))

    gta_words = [w.lower() for w in cfg["clips"].get("gta6_keywords", [])]
    title_gta = any(w in title.lower() for w in gta_words)
    made = 0
    for i, m in enumerate(moments):
        exists = db.one("SELECT 1 FROM clips WHERE video_id=? AND ABS(start-?)<20 AND ABS(end-?)<20",
                        vid, m.start + (section[0] if section else 0), m.end + (section[0] if section else 0))
        if exists:
            continue
        out = cfg.work_dir / "clips" / f"{vid}_{int(m.start + (section[0] if section else 0))}.mp4"
        editor.render(src, out, start=m.start, end=m.end, segments=segments, hook=m.hook,
                      layout=cfg["clips"].get("layout", "blur"))
        db.add_clip(video_id=vid, creator=row["creator"], priority=row["priority"],
                    start=m.start + (section[0] if section else 0), end=m.end + (section[0] if section else 0),
                    score=m.score, is_gta6=int(m.is_gta6 or title_gta), hook=m.hook, yt_title=m.yt_title,
                    description=m.description, hashtags=m.hashtags, tiktok_caption=m.tiktok_caption,
                    file=str(out), published=row["published"])
        made += 1
        log.info("clip ready: %s [%s] %.0f-%.0fs score %s", m.yt_title, row["creator"], m.start, m.end, m.score)
    db.set_video(vid, "done", f"{made} clips")
    _cleanup(cfg, work)
    return made


def _cleanup(cfg, work: Path):
    if cfg.get("keep_source_videos", False):
        return
    for f in work.glob("source.*"):
        if not f.name.endswith(".json"):
            f.unlink(missing_ok=True)
