"""Turns one queued item into finished clips.

fast path  (twitch_clip / kick_clip / youtube_repost): download -> vertical -> caption text.
edit path  (uploads and VODs): find hot spots (chat, audio, comments) -> transcribe ->
           Claude picks moments (single or multi-part) -> render each part.
"""
from __future__ import annotations

import logging
import math
import shutil
from pathlib import Path

from . import campaigns, editor, media, picker, signals
from .db import DB
from .sources import recent_signal_titles

log = logging.getLogger("pipeline")
HINT_WINDOW = 180


def process(cfg, db: DB, row) -> int:
    key = row["key"]
    fast = row["platform"].endswith(("_clip", "_repost"))
    if not fast and not picker.available(cfg):
        db.set_video(key, "waiting", "needs the Claude API key (run: python -m clipper doctor)")
        return 0
    db.x("UPDATE videos SET status='processing', attempts=attempts+1 WHERE key=?", key)
    try:
        info = media.probe(row["url"])
    except media.NotReady as e:
        db.set_video(key, "waiting", f"not ready: {e}")
        return 0
    work = cfg.work_dir / "work" / key.replace(":", "_")
    try:
        if fast:
            n = _fast(cfg, db, row, info, work)
        else:
            n = _edit(cfg, db, row, info, work)
        if db.one("SELECT status FROM videos WHERE key=?", key)["status"] == "processing":
            db.set_video(key, "done", f"{n} clips")
        return n
    finally:
        if not cfg.get("keep_source_videos", False):
            shutil.rmtree(work, ignore_errors=True)


def _credit_url(row, t: float | None = None) -> str:
    url = row["url"]
    if t is None or row["platform"] not in ("youtube", "twitch"):
        return url
    if row["platform"] == "youtube":
        return f"https://www.youtube.com/watch?v={row['vid']}&t={int(t)}s"
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{url}?t={h}h{m}m{s}s"


def _campaign(db, row):
    return campaigns.rules(db.follow(row["follow_id"])) if row["follow_id"] else None


def _brief(r) -> str:
    if not r:
        return ""
    bits = [f"campaign: {r['name']}"]
    if r.get("hashtags"):
        bits.append(f"required hashtags: {r['hashtags']}")
    if r.get("mentions"):
        bits.append(f"required mentions: {r['mentions']}")
    if r.get("min_seconds") or r.get("max_seconds"):
        bits.append(f"length {r.get('min_seconds') or '?'}-{r.get('max_seconds') or '?'} s")
    return "; ".join(bits)


def _is_gta(cfg, *texts) -> bool:
    words = [w.lower() for w in cfg["clips"].get("gta6_keywords", [])]
    blob = " ".join(t or "" for t in texts).lower()
    return any(w in blob for w in words)


# ------------------------------------------------------------------ fast path
def _fallback_text(creator: str, title: str):
    t = (title or "").strip() or f"{creator} moment"
    tag = "#" + "".join(ch for ch in creator.lower() if ch.isalnum())
    return picker.PostText(hook="", yt_title=f"{t.lower()[:60]} ({creator})", description=t.lower(),
                           hashtags=[tag, "#gaming", "#shorts"], tiktok_caption=f"{t.lower()} {tag} #fyp",
                           ig_caption=f"{t.lower()} {tag} #reels")


def _fast(cfg, db, row, info, work: Path) -> int:
    duration = float(info.get("duration") or 0)
    if duration > 180:
        db.set_video(row["key"], "skipped", "longer than 3 min")
        return 0
    title = row["title"] or info.get("title", "")
    fc = cfg.get("fast_clips", {}) or {}
    camp = _campaign(db, row)
    if camp:
        lo, hi = campaigns.length_limits(camp, cfg)
        if duration and not lo <= duration <= hi:
            db.set_video(row["key"], "skipped", f"{duration:.0f}s is outside the campaign's {lo:.0f}-{hi:.0f}s")
            return 0
    src = media.download_video(row["url"], work)
    burn = bool(fc.get("captions")) or bool(camp and camp.get("captions_required"))
    segments = []
    if burn or row["platform"] != "youtube_repost":
        try:
            segments = media.transcribe(cfg, src)
        except Exception as e:  # noqa: BLE001
            log.warning("transcribe failed (continuing without): %s", e)
    try:
        text = picker.write_post_text(cfg, creator=row["creator"], title=title,
                                      transcript=media.transcript_text(segments)) or _fallback_text(row["creator"], title)
    except Exception as e:  # noqa: BLE001
        log.warning("caption writer unavailable (%s); using the clip title", e)
        text = _fallback_text(row["creator"], title)
    campaigns.apply_text(camp, text)

    out = cfg.work_dir / "clips" / f"{row['key'].replace(':', '_')}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    w, h = editor.video_size(src)
    if row["platform"] == "youtube_repost" and h > w:
        shutil.copy2(src, out)  # already vertical: post untouched
        editor.thumbnail(out)
    else:
        editor.render(src, out, start=0, end=duration or media.duration_of(src), segments=segments,
                      captions=burn, progress_bar=False, layout=cfg["clips"].get("layout", "blur"))
    views = info.get("view_count") or 0
    score = round(min(10.0, 2.5 + 1.5 * math.log10(max(views, 1))), 1) if views else 7.0
    db.add_clip(video_key=row["key"], follow_id=row["follow_id"], creator=row["creator"], priority=row["priority"],
                mode="repost" if row["platform"].endswith("_repost") else "fast",
                group_id=row["key"], start=0, end=duration, score=score, heat=0,
                is_gta6=int(_is_gta(cfg, title, info.get("game"), info.get("category"))),
                why=f"{views} views on {row['platform'].split('_')[0]}", hook="", yt_title=text.yt_title,
                description=text.description, hashtags=text.hashtags, tiktok_caption=text.tiktok_caption,
                ig_caption=text.ig_caption, source_url=row["url"], file=str(out),
                thumb=str(out.with_suffix(".jpg")), published=row["published"])
    log.info("fast clip ready: %s [%s]", text.yt_title, row["creator"])
    return 1


# ------------------------------------------------------------------ edit path
def _signals(cfg, row, info, media_file: Path, duration: float, work: Path, transcript=None):
    sc = cfg.get("signals", {}) or {}
    chat = comments = loud = None
    try:
        if sc.get("chat", True):
            if row["platform"] == "youtube" and info.get("was_live"):
                chat = signals.youtube_chat(row["url"], work)
            elif row["platform"] == "twitch":
                chat = signals.twitch_chat(row["vid"])
        if sc.get("comments", True) and row["platform"] == "youtube":
            comments = signals.comment_timestamps(row["url"], int(sc.get("max_comments", 400)))
        if sc.get("audio", True):
            loud = media.loudness_per_second(media_file)
    except Exception as e:  # noqa: BLE001
        log.warning("signal gathering partly failed: %s", e)
    heat = signals.Heat(duration, chat=chat, loud=loud, comments=comments, transcript=transcript)
    log.info("signals for %s: %s (%d chat msgs, %d comment stamps)", row["key"], ", ".join(heat.parts) or "none",
             len(chat or []), len(comments or []))
    return heat


def _edit(cfg, db, row, info, work: Path) -> int:
    c = cfg["clips"]
    duration = float(info.get("duration") or 0)
    title = row["title"] or info.get("title", "")
    hint = row["hint_seconds"]
    trend = recent_signal_titles(db, row["creator"])
    camp = _campaign(db, row)
    extra = {"length": campaigns.length_limits(camp, cfg), "brief": _brief(camp)}

    if hint is not None and hint >= 0:  # a clip channel pointed at a moment: grab around it
        sec = (max(0.0, hint - HINT_WINDOW), min(duration or hint + HINT_WINDOW, hint + HINT_WINDOW))
        src = media.download_video(row["url"], work, section=sec)
        segs = media.transcribe(cfg, src)
        heat = signals.Heat(sec[1] - sec[0], loud=media.loudness_per_second(src), transcript=segs)
        moments = picker.pick_moments(cfg, creator=row["creator"], title=title, duration=sec[1] - sec[0],
                                      transcript=media.transcript_text(segs, heat.at),
                                      hint=row["hint_title"], trend_titles=trend, max_clips=2, **extra)
        return _save(cfg, db, row, moments, title, heat, offset=sec[0], full_src=src)

    if duration <= c["short_video_minutes"] * 60:
        src = media.download_video(row["url"], work)
        segs = media.transcribe(cfg, src)
        if sum(len(s["text"]) for s in segs) < 200:
            db.set_video(row["key"], "skipped", "not enough talking to clip")
            return 0
        heat = _signals(cfg, row, info, src, duration, work, transcript=segs)
        moments = picker.pick_moments(cfg, creator=row["creator"], title=title, duration=duration,
                                      transcript=media.transcript_text(segs, heat.at), trend_titles=trend, **extra)
        return _save(cfg, db, row, moments, title, heat, offset=0, full_src=src)

    # Long VOD: audio first, find the hot spots, transcribe only those.
    audio = media.download_audio(row["url"], work)
    heat = _signals(cfg, row, info, audio, duration, work)
    wins = heat.windows(int(c.get("vod_windows", 14)))
    if not wins:
        db.set_video(row["key"], "skipped", "no hot spots found")
        return 0
    blocks = []
    def hms(t):
        return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{int(t % 60):02d}"
    for a, b, h, peak in wins:
        segs = media.transcribe(cfg, audio, a, b)
        blocks.append(f"--- hot spot {hms(a)}-{hms(b)}, peak at {hms(peak)} (heat {h:.1f}/10) ---\n"
                      + media.transcript_text(segs, heat.at))
    moments = picker.pick_moments(cfg, creator=row["creator"], title=title, duration=duration,
                                  transcript="\n\n".join(blocks), trend_titles=trend, **extra)
    return _save(cfg, db, row, moments, title, heat, offset=0, full_src=None, audio=audio, work=work, wins=wins)


def _save(cfg, db, row, moments, title, heat, *, offset: float, full_src: Path | None,
          audio: Path | None = None, work: Path | None = None, wins=None) -> int:
    """Render every part of every moment. Times in `moments` are in the analysed file's
    timeline; `offset` converts them to the original video's timeline."""
    c = cfg["clips"]
    camp = _campaign(db, row)
    made = 0
    for m in moments:
        campaigns.apply_text(camp, m)
        g_start = m.parts[0].start + offset
        group = f"{row['key']}:{int(g_start)}"
        if db.one("SELECT 1 FROM clips WHERE video_key=? AND ABS(start-?)<20", row["key"], g_start):
            continue
        n = len(m.parts)
        for i, p in enumerate(m.parts, 1):
            out = cfg.work_dir / "clips" / f"{row['key'].replace(':', '_')}_{int(p.start + offset)}_p{i}.mp4"
            if full_src is not None:
                src, s, e = full_src, p.start, p.end
                segs = media.transcribe(cfg, full_src)  # cached from the analysis step
            else:  # long VOD: fetch just this part's video
                sec = (max(0.0, p.start - 1), p.end + 1)
                src = media.download_video(row["url"], work / f"part_{int(p.start)}", section=sec)
                segs = [dict(sg, start=sg["start"] - sec[0], end=sg["end"] - sec[0],
                             words=[dict(w, start=w["start"] - sec[0], end=w["end"] - sec[0]) for w in sg["words"]])
                        for sg in media.transcribe(cfg, audio, *_window_for(p.start, p.end, wins))
                        ] if audio else []
                s, e = p.start - sec[0], p.end - sec[0]
            editor.render(src, out, start=s, end=e, segments=segs, hook=m.hook if i == 1 else "",
                          part=i, parts=n, layout=c.get("layout", "blur"), progress_bar=c.get("progress_bar", True))
            db.add_clip(video_key=row["key"], follow_id=row["follow_id"], creator=row["creator"],
                        priority=row["priority"], mode="edit", group_id=group, part=i, parts=n,
                        start=p.start + offset, end=p.end + offset, score=m.score,
                        heat=round(heat.between(p.start, p.end), 2),
                        is_gta6=int(m.is_gta6 or _is_gta(cfg, title)), why=m.why, hook=m.hook,
                        yt_title=m.yt_title + (f" (part {i})" if n > 1 else ""), description=m.description,
                        hashtags=m.hashtags, tiktok_caption=m.tiktok_caption + (f" pt {i}" if n > 1 else ""),
                        ig_caption=m.ig_caption + (f" (part {i})" if n > 1 else ""),
                        source_url=_credit_url(row, p.start + offset), file=str(out),
                        thumb=str(out.with_suffix(".jpg")), published=row["published"])
        made += 1
        log.info("clip ready: %s [%s] score %s, %d part(s)", m.yt_title, row["creator"], m.score, n)
    return made


def _window_for(s: float, e: float, wins) -> tuple[float, float]:
    """The hot-spot window (already transcribed, so cached) that contains this part."""
    for a, b, *_ in wins or []:
        if a <= s and e <= b:
            return a, b
    return max(0.0, s - 5), e + 5
