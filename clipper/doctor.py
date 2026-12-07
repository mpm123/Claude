"""python -m clipper doctor: checks every piece the pipeline needs, with a fix for each problem."""
from __future__ import annotations

import importlib
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime
from pathlib import Path

OK, WARN, BAD = "✅", "⚠️ ", "❌"


def _p(sym, what, fix=""):
    line = f"{sym} {what}"
    if fix and sym != OK:
        line += f"\n     → {fix}"
    print(line, flush=True)
    return sym


def run(cfg) -> int:
    results = []
    add = results.append
    print("Auto-Clipper doctor\n")

    # Python + packages
    v = sys.version_info
    add(_p(OK if v >= (3, 10) else BAD, f"Python {v.major}.{v.minor}", "install Python 3.11+ from python.org"))
    for mod, pkg in [("anthropic", "anthropic"), ("yt_dlp", "yt-dlp"), ("faster_whisper", "faster-whisper"),
                     ("numpy", "numpy"), ("feedparser", "feedparser"), ("googleapiclient", "google-api-python-client"),
                     ("google_auth_oauthlib", "google-auth-oauthlib")]:
        try:
            importlib.import_module(mod)
            add(_p(OK, f"package {pkg}"))
        except ImportError:
            add(_p(BAD, f"package {pkg} missing", "python -m pip install -r requirements.txt"))
    try:
        import yt_dlp
        ver = yt_dlp.version.__version__
        age = (date.today() - datetime.strptime(ver[:10], "%Y.%m.%d").date()).days
        add(_p(OK if age < 45 else WARN, f"yt-dlp {ver} ({age} days old)",
               "" if age < 45 else "YouTube/Twitch change often: python -m pip install -U yt-dlp"))
    except Exception:  # noqa: BLE001
        pass

    # ffmpeg
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        add(_p(OK if " ass " in filters else BAD, "ffmpeg with subtitle burn-in (libass)",
               "" if " ass " in filters else "install a full ffmpeg build: winget install Gyan.FFmpeg"))
    else:
        add(_p(BAD, "ffmpeg not found", "winget install Gyan.FFmpeg  (then open a new terminal)"))

    # Claude
    try:
        import anthropic
        anthropic.Anthropic().models.retrieve(cfg["claude"]["model"])
        add(_p(OK, f"Claude API key works ({cfg['claude']['model']})"))
    except Exception as e:  # noqa: BLE001
        add(_p(BAD, f"Claude API: {type(e).__name__}: {str(e)[:100]}",
               'create a key at console.anthropic.com, then: setx ANTHROPIC_API_KEY "sk-ant-..." and open a new terminal'))

    # Whisper
    try:
        t = time.time()
        from . import media
        model = media._whisper(cfg)
        with tempfile.TemporaryDirectory() as d:
            wav = Path(d) / "t.wav"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anoisesrc=d=3:a=0.05",
                            "-ar", "16000", "-ac", "1", str(wav)], check=True)
            segs, _ = model.transcribe(str(wav), vad_filter=False)  # runs the model for real (GPU libs load here)
            list(segs)
        dev = getattr(getattr(model, "model", None), "device", cfg["whisper"].get("device", "auto"))
        add(_p(OK, f"Whisper '{cfg['whisper']['model']}' transcribes on {dev} ({time.time() - t:.0f}s)"))
    except Exception as e:  # noqa: BLE001
        fix = ("python -m pip install nvidia-cublas-cu12 \"nvidia-cudnn-cu12>=9,<10\"  (NVIDIA GPU), "
               "or set whisper.device: cpu in config.yaml")
        add(_p(BAD, f"Whisper failed: {str(e)[:150]}", fix))

    # Network / sources
    import feedparser
    import requests
    feed = feedparser.parse("https://www.youtube.com/feeds/videos.xml?channel_id=UCX6OQ3DkcsbYNE6H8uQQuVA")
    add(_p(OK if feed.entries else BAD, "YouTube feeds reachable", "check your internet connection / firewall"))
    try:
        import yt_dlp
        class _Null:
            def debug(self, *a): pass
            warning = error = info = debug
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "playlistend": 1,
                               "logger": _Null()}) as ydl:
            ydl.extract_info("https://www.twitch.tv/twitch/videos?filter=archives&sort=time", download=False)
        add(_p(OK, "Twitch reachable"))
    except Exception as e:  # noqa: BLE001
        add(_p(WARN, f"Twitch check failed: {str(e)[:120]}", "python -m pip install -U yt-dlp"))
    try:
        r = requests.get("https://kick.com/api/v2/channels/xqc", timeout=15, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0", "Accept": "application/json"})
        add(_p(OK if r.ok else WARN, f"Kick API ({r.status_code})",
               "" if r.ok else "Kick sometimes blocks automated requests; Kick follows may fail, the rest still works"))
    except Exception as e:  # noqa: BLE001
        add(_p(WARN, f"Kick API: {e}"))

    # Render test
    try:
        from . import editor
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "src.mp4"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
                            "-f", "lavfi", "-i", "sine=frequency=440", "-t", "6", "-c:v", "libx264", "-preset",
                            "ultrafast", "-c:a", "aac", str(src)], check=True)
            segs = [{"start": 1, "end": 2, "text": "test", "words": [{"start": 1, "end": 2, "word": " test"}]}]
            t = time.time()
            out = editor.render(src, Path(d) / "out" / "c.mp4", start=0, end=5, segments=segs, hook="test hook")
            ok = editor.video_size(out) == (1080, 1920)
            add(_p(OK if ok else BAD, f"test render 1080x1920 ({time.time() - t:.1f}s for 5s of video)"))
    except Exception as e:  # noqa: BLE001
        add(_p(BAD, f"render failed: {str(e)[:300]}", "reinstall ffmpeg (full build)"))

    # Accounts / settings
    from .db import DB
    from .posters import all_posters
    from .web import apply_saved_settings
    db = DB(cfg.db_path)
    apply_saved_settings(cfg, db)
    con = [p.name for p in all_posters() if p.connected(cfg)]
    mode = cfg["posting"].get("mode")
    add(_p(OK if con or mode == "preview" else BAD, f"posting mode: {mode}; connected: {', '.join(con) or 'none'}",
           "" if con or mode == "preview" else "connect accounts in the dashboard Accounts tab, or switch to preview"))
    follows = db.one("SELECT COUNT(*) n FROM follows WHERE active=1")["n"]
    camps = db.one("SELECT COUNT(*) n FROM follows WHERE active=1 AND campaign IS NOT NULL")["n"]
    add(_p(OK if follows else WARN, f"{follows} followed channels, {camps} with a paid campaign",
           "" if follows else "follow channels in the dashboard"))
    add(_p(OK if cfg["alerts"].get("ntfy_topic") else WARN, "phone alerts",
           "" if cfg["alerts"].get("ntfy_topic") else "install the ntfy app and set alerts.ntfy_topic in config.yaml "
                                                       "(needed for 'submit now' campaign alerts)"))
    free = shutil.disk_usage(cfg.work_dir).free / 1e9
    add(_p(OK if free > 30 else WARN, f"{free:.0f} GB free disk", "" if free > 30 else "long VODs need space; free up 30 GB+"))

    bad = results.count(BAD)
    print(f"\n{'All good.' if not bad else f'{bad} problem(s) to fix above.'} "
          f"Next: python -m clipper test <a VOD or clip link>")
    return 1 if bad else 0
