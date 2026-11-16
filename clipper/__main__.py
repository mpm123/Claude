"""GTA 6 Auto-Clipper.

  python -m clipper run              run forever (poll, clip, post, alert)
  python -m clipper test URL         end-to-end test: clip one video and post its best clip now
  python -m clipper post-now         post the next ready clip immediately (ignores pacing)
  python -m clipper status           queue / clips / posts overview
  python -m clipper discover         find clipping channels for each creator
  python -m clipper auth-youtube     one-time YouTube sign-in
  python -m clipper auth-tiktok      one-time TikTok sign-in
  python -m clipper summary          send the daily summary now
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import platform
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone

from . import alerts, config, pacing, pipeline, watcher
from .db import DB, utcnow
from .posters import enabled_posters

log = logging.getLogger("clipper")
STOP = threading.Event()


def setup_logging(cfg):
    logdir = cfg.work_dir / "logs"
    logdir.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)-8s %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = logging.handlers.RotatingFileHandler(logdir / "clipper.log", maxBytes=5_000_000, backupCount=5,
                                              encoding="utf-8")
    fh.setFormatter(fmt)
    eh = logging.handlers.RotatingFileHandler(logdir / "errors.log", maxBytes=2_000_000, backupCount=3,
                                              encoding="utf-8")
    eh.setLevel(logging.WARNING)
    eh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    for h in (fh, eh, sh):
        root.addHandler(h)
    for noisy in ("googleapiclient", "httpx", "urllib3", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def keep_awake():
    """Stop the computer sleeping while this process runs."""
    system = platform.system()
    if system == "Windows":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)  # CONTINUOUS | SYSTEM_REQUIRED
    elif system == "Darwin":
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])


# --------------------------------------------------------------------------- posting
def post_clip(cfg, db: DB, clip) -> bool:
    now = cfg.now()
    any_ok = False
    real = [p for p in enabled_posters(cfg) if p.counts_as_post]
    for poster in enabled_posters(cfg):
        if poster.name == "youtube":
            cap = cfg["posting"]["youtube_api"].get("daily_upload_cap", 6)
            if pacing.posts_today(cfg, db, now, "youtube") >= cap:
                log.info("youtube daily upload cap (%s) reached; skipping youtube for this clip", cap)
                continue
        try:
            ext = poster.post(cfg, clip)
            db.add_post(clip["id"], poster.name, "ok", external_id=ext)
            if poster.counts_as_post or not real:
                any_ok = True
            log.info("posted clip %s to %s (%s)", clip["id"], poster.name, ext)
        except Exception as e:  # noqa: BLE001
            msg = f"{type(e).__name__}: {e}"
            db.add_post(clip["id"], poster.name, "error", error=msg[:2000])
            log.error("post to %s failed: %s", poster.name, msg)
            urgent = any(k in msg.lower() for k in ("forbidden", "suspend", "strike", "terminated",
                                                    "limitexceeded", "quota", "spam", "policy"))
            alerts.send(cfg, f"{poster.name} upload failed", f"{clip['yt_title']}\n{msg[:500]}", urgent=urgent)
    if any_ok:
        db.x("UPDATE clips SET status='posted' WHERE id=?", clip["id"])
    else:
        fails = db.one("SELECT COUNT(*) n FROM posts WHERE clip_id=? AND status='error'", clip["id"])["n"]
        if fails >= 3:
            db.x("UPDATE clips SET status='failed' WHERE id=?", clip["id"])
    th = cfg["schedule"].get("error_slowdown_threshold", 3)
    if pacing.recent_errors(db) >= th * 2 and not db.kv_get("pause_until_alerted") == utcnow()[:13]:
        until = (cfg.now() + timedelta(hours=6)).isoformat(timespec="seconds")
        db.kv_set("pause_until", until)
        db.kv_set("pause_until_alerted", utcnow()[:13])
        alerts.send(cfg, "posting paused 6h", f"Too many upload errors. Paused until {until}. "
                    "Check data/logs/errors.log.", urgent=True)
    return any_ok


def try_post(cfg, db: DB):
    now = cfg.now()
    ok, why = pacing.can_post_now(cfg, db, now)
    if not ok:
        return
    clip = pacing.next_clip(cfg, db)
    if not clip:
        return
    post_clip(cfg, db, clip)
    nxt = pacing.schedule_next(cfg, db, now)
    log.info("next post slot: %s (phase %s)", nxt.strftime("%a %H:%M"), pacing.current_phase(cfg, now)["name"])


# --------------------------------------------------------------------------- summary
def daily_summary(cfg, db: DB) -> str:
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
    posts = db.q("SELECT p.platform, p.status, p.external_id, c.yt_title FROM posts p JOIN clips c "
                 "ON c.id=p.clip_id WHERE p.created_at>=?", since)
    ok = Counter(p["platform"] for p in posts if p["status"] == "ok")
    errs = sum(1 for p in posts if p["status"] == "error")
    ready = db.one("SELECT COUNT(*) n FROM clips WHERE status='ready'")["n"]
    lines = [f"posts (24h): " + (", ".join(f"{k} {v}" for k, v in ok.items()) or "none"),
             f"upload errors: {errs}", f"clips waiting: {ready}",
             f"phase: {pacing.current_phase(cfg, cfg.now())['name']}"]
    yt_ids = {p["external_id"]: p["yt_title"] for p in posts if p["platform"] == "youtube" and p["status"] == "ok"}
    if yt_ids:
        try:
            from .posters.youtube import stats
            views = stats(cfg, list(yt_ids))
            if views:
                top = max(views, key=views.get)
                lines.append(f"views on today's posts: {sum(views.values())}")
                lines.append(f"top clip: {yt_ids[top]} ({views[top]} views) https://youtube.com/shorts/{top}")
        except Exception as e:  # noqa: BLE001
            lines.append(f"(couldn't fetch views: {e})")
    return "\n".join(lines)


# --------------------------------------------------------------------------- loops
def worker_loop(cfg):
    db = DB(cfg.work_dir / "clipper.db")
    while not STOP.is_set():
        row = db.next_video()
        if not row:
            STOP.wait(20)
            continue
        try:
            log.info("processing %s: %s (%s)", row["video_id"], row["title"], row["creator"])
            pipeline.process_video(cfg, db, row)
        except Exception as e:  # noqa: BLE001
            log.error("processing %s failed: %s\n%s", row["video_id"], e, traceback.format_exc())
            attempts = db.one("SELECT attempts FROM videos WHERE video_id=?", row["video_id"])["attempts"]
            db.set_video(row["video_id"], "failed" if attempts >= 3 else "new", str(e)[:500])
            if attempts >= 3:
                alerts.send(cfg, "video failed", f"{row['title']}\n{str(e)[:400]}")


def run(cfg):
    keep_awake()
    db = DB(cfg.work_dir / "clipper.db")
    alerts.send(cfg, "clipper started", f"phase: {pacing.current_phase(cfg, cfg.now())['name']}, "
                f"{len(cfg.channels)} channels watched")
    w = threading.Thread(target=worker_loop, args=(cfg,), daemon=True, name="worker")
    w.start()
    while not STOP.is_set():
        for ch in watcher.due_channels(cfg, db):
            try:
                watcher.poll_channel(cfg, db, ch)
            except Exception as e:  # noqa: BLE001
                log.warning("poll %s failed: %s", ch.handle, e)
        # re-open videos that were live/processing on YouTube's side
        retry = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat(timespec="seconds")
        db.x("UPDATE videos SET status='new' WHERE status='waiting' AND updated_at < ?", retry)
        try:
            try_post(cfg, db)
        except Exception as e:  # noqa: BLE001
            log.error("posting step failed: %s\n%s", e, traceback.format_exc())
        now = cfg.now()
        if now.hour == cfg["alerts"].get("daily_summary_hour", 22) and db.kv_get("summary_date") != now.date().isoformat():
            db.kv_set("summary_date", now.date().isoformat())
            alerts.send(cfg, "daily summary", daily_summary(cfg, db))
        if not w.is_alive():
            raise RuntimeError("worker thread died")
        STOP.wait(30)


# --------------------------------------------------------------------------- commands
def cmd_test(cfg, url: str):
    """Clip one video and post its first clip right away."""
    db = DB(cfg.work_dir / "clipper.db")
    import yt_dlp
    with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    vid = info["id"]
    handle = "@" + (info.get("uploader_id") or "").lstrip("@")
    creator = next((c.creator for c in cfg.channels if c.handle.lower() == handle.lower()), None)
    creator = creator or cfg["creators"][0]["name"]
    db.add_video(vid, creator, 1, info.get("webpage_url", url), title=info.get("title"),
                 published=utcnow(), status="new")
    db.x("UPDATE videos SET status='new', attempts=0 WHERE video_id=?", vid)
    n = pipeline.process_video(cfg, db, db.one("SELECT * FROM videos WHERE video_id=?", vid))
    print(f"{n} clips made")
    clip = db.one("SELECT * FROM clips WHERE video_id=? AND status='ready' ORDER BY start LIMIT 1", vid)
    if clip:
        print("posting:", clip["yt_title"], clip["file"])
        print("ok" if post_clip(cfg, db, clip) else "FAILED (see data/logs/errors.log)")


def cmd_status(cfg):
    db = DB(cfg.work_dir / "clipper.db")
    now = cfg.now()
    print("phase:", pacing.current_phase(cfg, now)["name"], "| can post:", pacing.can_post_now(cfg, db, now))
    for title, sql in [("videos", "SELECT status, COUNT(*) n FROM videos GROUP BY status"),
                       ("clips", "SELECT status, COUNT(*) n FROM clips GROUP BY status"),
                       ("posts", "SELECT platform||' '||status AS status, COUNT(*) n FROM posts GROUP BY 1")]:
        print(f"{title}: " + ", ".join(f"{r['status']} {r['n']}" for r in db.q(sql)))
    print("\nnext up:")
    for r in db.q("SELECT id, creator, is_gta6, score, yt_title FROM clips WHERE status='ready' "
                  "ORDER BY is_gta6 DESC, priority, start LIMIT 10"):
        print(f"  #{r['id']} [{r['creator']}] {'GTA6 ' if r['is_gta6'] else ''}{r['score']}/10 {r['yt_title']}")


def cmd_discover(cfg):
    """Search YouTube for each creator's clip/Shorts channels and print candidates."""
    import yt_dlp
    for c in cfg["creators"]:
        counts: Counter = Counter()
        names = {}
        for q in (f"{c['name']} clips", f"{c['name']} shorts", f"{c['name']} funny moments"):
            with yt_dlp.YoutubeDL({"quiet": True, "extract_flat": True, "skip_download": True}) as ydl:
                res = ydl.extract_info(f"ytsearch25:{q}", download=False)
            for e in res.get("entries") or []:
                cid, name = e.get("channel_id"), e.get("channel") or e.get("uploader")
                if cid and name:
                    counts[cid] += 1
                    names[cid] = name
        print(f"\n== {c['name']} ==")
        for cid, n in counts.most_common(8):
            print(f"  {n:2d} hits  {names[cid]:40s} https://www.youtube.com/channel/{cid}")
    print("\nAdd the real clip channels to config.yaml under that creator, e.g.\n"
          "  - {handle: \"@SomeClipChannel\", channel_id: \"UC...\", mode: signal, poll_minutes: 2.5}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="clipper", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["run", "test", "post-now", "status", "discover",
                                        "auth-youtube", "auth-tiktok", "summary"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--config")
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    setup_logging(cfg)

    if a.command == "run":
        try:
            run(cfg)
        except KeyboardInterrupt:
            STOP.set()
        except Exception as e:  # noqa: BLE001
            log.critical("crashed: %s\n%s", e, traceback.format_exc())
            alerts.send(cfg, "clipper CRASHED (auto-restarting)", f"{type(e).__name__}: {e}", urgent=True)
            sys.exit(1)
    elif a.command == "test":
        if not a.arg:
            sys.exit("usage: python -m clipper test <youtube url>")
        cmd_test(cfg, a.arg)
    elif a.command == "post-now":
        db = DB(cfg.work_dir / "clipper.db")
        clip = pacing.next_clip(cfg, db)
        print(post_clip(cfg, db, clip) if clip else "no clip ready")
    elif a.command == "status":
        cmd_status(cfg)
    elif a.command == "discover":
        cmd_discover(cfg)
    elif a.command == "auth-youtube":
        from .posters.youtube import service
        ch = service(cfg, interactive=True).channels().list(part="snippet", mine=True).execute()
        print("YouTube authorized for:", [i["snippet"]["title"] for i in ch.get("items", [])])
    elif a.command == "auth-tiktok":
        from .posters.tiktok import authorize_interactive
        authorize_interactive(cfg)
    elif a.command == "summary":
        text = daily_summary(cfg, DB(cfg.work_dir / "clipper.db"))
        print(text)
        alerts.send(cfg, "daily summary", text)


if __name__ == "__main__":
    main()
