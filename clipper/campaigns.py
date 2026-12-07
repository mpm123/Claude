"""Paid clipping campaigns (Content Rewards, Vyro, a creator's own program).

Campaigns pay per 1,000 views, but only for posts that follow the brief and come from
accounts you've connected/verified with the campaign platform, and you submit each post
link yourself (reportedly within ~30 minutes of posting). Rules are stored per followed
creator (Follow tab -> campaign) and applied automatically:
  - required hashtags / @mentions / disclosure text are added to every caption
  - clip length is kept inside the campaign's min/max
  - only the platforms the campaign pays for are posted to
  - after each post you get a phone alert + a "Submit" row in the Campaigns tab
"""
from __future__ import annotations

import json

DEFAULT = {"name": "", "url": "", "cpm": "", "hashtags": "", "mentions": "", "disclosure": "",
           "min_seconds": "", "max_seconds": "", "platforms": ["youtube", "tiktok", "instagram"],
           "captions_required": True, "submit_minutes": 30}


def rules(follow) -> dict | None:
    """Campaign rules for a follow row, or None if it has no campaign."""
    if not follow or "campaign" not in follow.keys() or not follow["campaign"]:
        return None
    try:
        r = {**DEFAULT, **json.loads(follow["campaign"])}
    except ValueError:
        return None
    return r if r.get("name") else None


def from_form(data: dict) -> str | None:
    if not data.get("name", "").strip():
        return None
    plats = [p for p in ("youtube", "tiktok", "instagram") if data.get(f"p_{p}")]
    r = {**DEFAULT, **{k: data.get(k, "").strip() for k in ("name", "url", "cpm", "hashtags", "mentions",
                                                           "disclosure", "min_seconds", "max_seconds")},
         "platforms": plats or DEFAULT["platforms"], "captions_required": bool(data.get("captions_required")),
         "submit_minutes": int(data.get("submit_minutes") or 30)}
    return json.dumps(r)


def _tags(s: str, prefix: str) -> list[str]:
    out = []
    for t in s.replace(",", " ").split():
        t = t.strip()
        if t:
            out.append(t if t.startswith(prefix) else prefix + t)
    return out


def apply_text(r: dict | None, text) -> None:
    """Mutates a picker.Moment / picker.PostText so captions meet the brief."""
    if not r:
        return
    tags = _tags(r.get("hashtags", ""), "#")
    mentions = _tags(r.get("mentions", ""), "@")
    have = {t.lower() for t in text.hashtags}
    text.hashtags = list(text.hashtags) + [t for t in tags if t.lower() not in have]
    disc = r.get("disclosure", "").strip()
    for field in ("tiktok_caption", "ig_caption"):
        cur = getattr(text, field) or ""
        seen = {w.lower() for w in cur.split()}
        add = []
        for x in mentions + tags + disc.split():
            if x.lower() not in seen:
                seen.add(x.lower())
                add.append(x)
        setattr(text, field, f"{cur} {' '.join(add)}".strip())
    lead = " ".join(x for x in (disc, " ".join(mentions)) if x)
    if lead and lead.lower() not in (text.description or "").lower():
        text.description = f"{lead}\n{text.description}".strip()


def length_limits(r: dict | None, cfg) -> tuple[float, float]:
    c = cfg["clips"]
    lo, hi = float(c["min_seconds"]), float(c["max_seconds"])
    if r:
        try:
            lo = float(r["min_seconds"]) if r.get("min_seconds") else lo
            hi = float(r["max_seconds"]) if r.get("max_seconds") else hi
        except ValueError:
            pass
    return lo, hi


def platforms(r: dict | None) -> list[str] | None:
    return r.get("platforms") if r else None
