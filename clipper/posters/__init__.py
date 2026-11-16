"""Posters take a finished clip (a row from the clips table) and publish it.

Each poster has `name` and `post(cfg, clip) -> str` (an id or path) and raises on failure.
"""
from __future__ import annotations

import json


def full_description(clip, cfg) -> str:
    creator = cfg.creator(clip["creator"])
    tags = json.loads(clip["hashtags"] or "[]")
    lines = [clip["description"] or "",
             "",
             f"🎥 {creator.get('credit', clip['creator'])}",
             f"original: https://www.youtube.com/watch?v={clip['video_id']}",
             "",
             " ".join(tags)]
    return "\n".join(lines).strip()


def enabled_posters(cfg):
    p = cfg["posting"]
    out = []
    if p.get("outbox_folder", {}).get("enabled"):
        from .outbox import OutboxPoster
        out.append(OutboxPoster())
    if p.get("youtube_api", {}).get("enabled"):
        from .youtube import YouTubePoster
        out.append(YouTubePoster())
    if p.get("tiktok_api", {}).get("enabled"):
        from .tiktok import TikTokPoster
        out.append(TikTokPoster())
    return out
