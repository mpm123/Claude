"""Copies each finished clip + its captions into data/outbox/ for posting by hand
(e.g. synced to your phone with Google Drive / Dropbox / OneDrive)."""
from __future__ import annotations

import shutil
from pathlib import Path

from . import full_description


class OutboxPoster:
    name = "outbox"
    counts_as_post = False  # doesn't count toward pacing/daily caps

    def post(self, cfg, clip) -> str:
        out = cfg.work_dir / "outbox"
        out.mkdir(parents=True, exist_ok=True)
        stem = f"{clip['id']:05d}_{clip['creator'].replace(' ', '')}"
        dst = out / f"{stem}.mp4"
        shutil.copy2(clip["file"], dst)
        (out / f"{stem}.txt").write_text(
            f"YOUTUBE TITLE:\n{clip['yt_title']}\n\nYOUTUBE DESCRIPTION:\n{full_description(clip, cfg)}\n\n"
            f"TIKTOK CAPTION:\n{clip['tiktok_caption']}\n", encoding="utf-8")
        return str(dst)
