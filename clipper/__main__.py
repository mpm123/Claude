"""Auto-Clipper.

  python -m clipper run            everything: dashboard (http://localhost:8765), following,
                                   clipping, scheduling/posting, alerts, learning
  python -m clipper test URL       clip one video / VOD / Twitch clip right now and show the result
  python -m clipper follow URL     follow a channel from the command line
  python -m clipper doctor         check that everything is installed and working
  python -m clipper status         queue / clips / posting overview
  python -m clipper research       study top Shorts in your niche -> learned_rules.md
  python -m clipper learn          learn from your own posts' views -> learned_rules.md
  python -m clipper summary        send the daily summary now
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
import traceback
from datetime import datetime, timedelta, timezone

from . import alerts, analytics, config, picker, pipeline, scheduler, sources, web
from .db import DB, utcnow

log = logging.getLogger("clipper")
STOP = threading.Event()


def setup_logging(cfg):
    logdir = cfg.work_dir / "logs"
    logdir.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)-9s %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for path, level in ((logdir / "clipper.log", logging.INFO), (logdir / "errors.log", logging.WARNING)):
        h = logging.handlers.RotatingFileHandler(path, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
        h.setLevel(level)
        h.setFormatter(fmt)
        root.addHandler(h)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.addHandler(sh)
    for noisy in ("googleapiclient", "httpx", "urllib3", "faster_whisper", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def keep_awake():
    if platform.system() == "Windows":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    elif platform.system() == "Darwin":
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])


def seed_follows(cfg, db: DB):
    if db.kv_get("seeded"):
        return
    for s in cfg.get("seed_follows") or []:
        try:
            plat, ident, url = sources.parse_url(s["url"])
            db.add_follow(plat, ident, url, s.get("name") or ident, priority=int(s.get("priority", 2)),
                          poll_minutes=float(cfg["follow_defaults"]["poll_minutes"]))
        except ValueError as e:
            log.warning("seed %s: %s", s, e)
    db.kv_set("seeded", True)


# ------------------------------------------------------------------ loops
def worker_loop(cfg):
    db = DB(cfg.db_path)
    while not STOP.is_set():
        row = db.next_video()
        if not row:
            STOP.wait(15)
            continue
        try:
            log.info("processing %s: %s (%s)", row["key"], row["title"] or row["url"], row["creator"])
            pipeline.process(cfg, db, row)
        except Exception as e:  # noqa: BLE001
            log.error("processing %s failed: %s\n%s", row["key"], e, traceback.format_exc())
            att = db.one("SELECT attempts FROM videos WHERE key=?", row["key"])["attempts"]
            db.set_video(row["key"], "failed" if att >= 3 else "new", str(e)[:500])
            if att >= 3:
                alerts.send(cfg, "video failed", f"{row['title']}\n{str(e)[:400]}")


def every(db: DB, name: str, hours: float) -> bool:
    last = db.kv_get(f"job:{name}")
    if last and datetime.now(timezone.utc) - datetime.fromisoformat(last) < timedelta(hours=hours):
        return False
    db.kv_set(f"job:{name}", utcnow())
    return True


def background_jobs(cfg, db: DB):
    if every(db, "stats", 3):
        analytics.refresh_stats(cfg, db)
    # weekly jobs only "count" once they can really run (Claude reachable; 10+ posts with views)
    if not picker.available(cfg):
        pass
    elif len(analytics.clip_views(db)) >= 10 and every(db, "learn", 24 * 7):
        try:
            analytics.learn_from_results(cfg, db)
        except Exception as e:  # noqa: BLE001
            log.warning("learning failed: %s", e)
    if picker.available(cfg) and every(db, "research", 24 * 7):
        try:
            analytics.research(cfg, db)
        except Exception as e:  # noqa: BLE001
            log.warning("research failed: %s", e)
    now = cfg.now()
    if now.hour == cfg["alerts"].get("daily_summary_hour", 22) and db.kv_get("summary_date") != str(now.date()):
        db.kv_set("summary_date", str(now.date()))
        alerts.send(cfg, "daily summary", analytics.daily_summary(cfg, db))


def jobs_loop(cfg):
    db = DB(cfg.db_path)
    while not STOP.is_set():
        try:
            background_jobs(cfg, db)
        except Exception as e:  # noqa: BLE001
            log.warning("background job failed: %s", e)
        STOP.wait(300)


def run(cfg):
    keep_awake()
    db = DB(cfg.db_path)
    seed_follows(cfg, db)
    web.apply_saved_settings(cfg, db)
    web.serve(cfg)
    threads = [threading.Thread(target=worker_loop, args=(cfg,), daemon=True, name="worker"),
               threading.Thread(target=jobs_loop, args=(cfg,), daemon=True, name="jobs")]
    for t in threads:
        t.start()
    alerts.send(cfg, "clipper started", f"mode {cfg['posting'].get('mode')}; dashboard http://localhost:"
                f"{cfg.get('dashboard', {}).get('port', 8765)}")
    while not STOP.is_set():
        for f in sources.due_follows(db):
            try:
                sources.poll(cfg, db, f)
            except Exception as e:  # noqa: BLE001
                log.warning("checking %s (%s) failed: %s", f["name"], f["platform"], e)
        retry = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat(timespec="seconds")
        db.x("UPDATE videos SET status='new' WHERE status='waiting' AND updated_at < ?", retry)
        try:
            scheduler.tick(cfg, db)
        except Exception as e:  # noqa: BLE001
            log.error("posting step failed: %s\n%s", e, traceback.format_exc())
        try:
            web.retry_deletes(db)  # discarded clips whose file was still open
        except Exception as e:  # noqa: BLE001
            log.warning("cleanup failed: %s", e)
        if not all(t.is_alive() for t in threads):
            raise RuntimeError("a worker thread died")
        STOP.wait(30)


# ------------------------------------------------------------------ commands
def cmd_test(cfg, url: str):
    """Clip one link right now (no following needed)."""
    import yt_dlp
    db = DB(cfg.db_path)
    with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    host = url.lower()
    if "clips.twitch.tv" in host or "/clip/" in host:
        plat = "twitch_clip"
    elif "kick.com" in host and "clip" in host:
        plat = "kick_clip"
    elif "twitch.tv" in host:
        plat = "twitch"
    elif "kick.com" in host:
        plat = "kick"
    else:
        plat = "youtube"
    # channel = the streamer; on Twitch/Kick clips "uploader" is the viewer who made the clip
    name = info.get("channel") or info.get("uploader") or "test"
    fid = db.add_follow("test", name.lower(), url, name, priority=1, clipping_allowed=1)
    db.x("UPDATE follows SET active=0 WHERE id=?", fid)
    vid = str(info["id"]).lstrip("v") if plat == "twitch" else str(info["id"])
    db.add_video(plat, vid, db.follow(fid), info.get("webpage_url", url), title=info.get("title"))
    db.x("UPDATE videos SET status='new', attempts=0 WHERE key=?", f"{plat}:{vid}")
    n = pipeline.process(cfg, db, db.one("SELECT * FROM videos WHERE key=?", f"{plat}:{vid}"))
    print(f"\n{n} clip(s) made. See them in the dashboard (python -m clipper run) or in {cfg.work_dir / 'clips'}")
    for c in db.q("SELECT * FROM clips WHERE video_key=?", f"{plat}:{vid}"):
        print(f"  #{c['id']} part {c['part']}/{c['parts']} score {c['score']}: {c['yt_title']}\n      {c['file']}")


def cmd_status(cfg):
    db = DB(cfg.db_path)
    web.apply_saved_settings(cfg, db)
    st = scheduler.status(cfg, db)
    print(f"mode {st['mode']} | ramp step {st['step']} ({st['per_day']}/day) | today {st['posted_today']} | {st['why']}")
    for title, sql in [("follows", "SELECT platform||' '||kind AS s, COUNT(*) n FROM follows WHERE active=1 GROUP BY 1"),
                       ("videos", "SELECT status AS s, COUNT(*) n FROM videos GROUP BY status"),
                       ("clips", "SELECT mode||' '||status AS s, COUNT(*) n FROM clips GROUP BY 1"),
                       ("posts", "SELECT platform||' '||status AS s, COUNT(*) n FROM posts GROUP BY 1")]:
        print(f"{title}: " + (", ".join(f"{r['s']} {r['n']}" for r in db.q(sql)) or "-"))
    print("\nstrongest waiting clips:")
    for c in scheduler.candidates(cfg, db)[:10]:
        print(f"  #{c['id']} [{c['creator']}] {c['mode']} score {c['score']} heat {c['heat']}: {c['yt_title']}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="clipper", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["run", "doctor", "test", "follow", "status", "research", "learn", "summary"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--config")
    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    setup_logging(cfg)
    db = DB(cfg.db_path)
    if a.command == "run":
        try:
            run(cfg)
        except KeyboardInterrupt:
            STOP.set()
        except Exception as e:  # noqa: BLE001
            log.critical("crashed: %s\n%s", e, traceback.format_exc())
            alerts.send(cfg, "clipper CRASHED (restarting)", f"{type(e).__name__}: {e}", urgent=True)
            sys.exit(1)
    elif a.command == "doctor":
        from . import doctor
        sys.exit(doctor.run(cfg))
    elif a.command == "test":
        if not a.arg:
            sys.exit("usage: python -m clipper test <link>")
        cmd_test(cfg, a.arg)
    elif a.command == "follow":
        plat, ident, url = sources.parse_url(a.arg or "")
        db.add_follow(plat, ident, url, sources.lookup_name(plat, url, ident))
        print("following", url)
    elif a.command == "status":
        cmd_status(cfg)
    elif a.command == "research":
        print("updated learned_rules.md" if analytics.research(cfg, db) else "nothing found")
    elif a.command == "learn":
        print("updated learned_rules.md" if analytics.learn_from_results(cfg, db) else "not enough data yet")
    elif a.command == "summary":
        text = analytics.daily_summary(cfg, db)
        print(text)
        alerts.send(cfg, "daily summary", text)


if __name__ == "__main__":
    main()
