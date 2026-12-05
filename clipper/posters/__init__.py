"""Posting "bot": uploads finished clips to connected accounts through each platform's
official API. A platform counts as connected once its token file exists.
"""
from __future__ import annotations

import json
import os
import shutil

from ..config import ROOT

APPS_FILE = ROOT / "secrets" / "apps.json"


def app_secret(name: str) -> str:
    """App keys (TikTok client key, Instagram app id, ...) from env or secrets/apps.json."""
    if os.environ.get(name):
        return os.environ[name]
    if APPS_FILE.exists():
        return json.loads(APPS_FILE.read_text(encoding="utf-8")).get(name, "")
    return ""


def set_app_secrets(values: dict) -> None:
    APPS_FILE.parent.mkdir(parents=True, exist_ok=True)
    cur = json.loads(APPS_FILE.read_text(encoding="utf-8")) if APPS_FILE.exists() else {}
    cur.update({k: v.strip() for k, v in values.items() if v and v.strip()})
    APPS_FILE.write_text(json.dumps(cur, indent=2), encoding="utf-8")


def hashtags(clip) -> list[str]:
    try:
        return json.loads(clip["hashtags"] or "[]")
    except ValueError:
        return []


def credit_lines(clip) -> str:
    return f"🎥 {clip['creator']}\noriginal: {clip['source_url']}"


def full_description(clip) -> str:
    return f"{clip['description'] or ''}\n\n{credit_lines(clip)}\n\n{' '.join(hashtags(clip))}".strip()


def all_posters():
    from .instagram import InstagramPoster
    from .tiktok import TikTokPoster
    from .youtube import YouTubePoster
    return [YouTubePoster(), TikTokPoster(), InstagramPoster()]


def connected_posters(cfg):
    return [p for p in all_posters() if p.connected(cfg)]


def outbox_copy(cfg, clip) -> None:
    out = cfg.work_dir / "outbox"
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{clip['id']:05d}_{''.join(ch for ch in clip['creator'] if ch.isalnum())}"
    shutil.copy2(clip["file"], out / f"{stem}.mp4")
    (out / f"{stem}.txt").write_text(
        f"YOUTUBE TITLE:\n{clip['yt_title']}\n\nYOUTUBE DESCRIPTION:\n{full_description(clip)}\n\n"
        f"TIKTOK:\n{clip['tiktok_caption']}\n\nINSTAGRAM:\n{clip['ig_caption']}\n{credit_lines(clip)}\n",
        encoding="utf-8")
