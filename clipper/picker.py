"""Claude picks the best moments and writes the post text for each one."""
from __future__ import annotations

import logging

import anthropic
from pydantic import BaseModel, Field

log = logging.getLogger("picker")


class Part(BaseModel):
    start: float = Field(description="seconds, from the transcript timestamps")
    end: float = Field(description="seconds")


class Moment(BaseModel):
    parts: list[Part] = Field(description="1 part normally. 2-3 parts ONLY when the story truly needs "
                                          "more than one Short; parts are consecutive and each part "
                                          "ends on a cliffhanger")
    score: int = Field(description="1-10: would a stranger scrolling stop and watch to the end")
    is_gta6: bool = Field(description="GTA 6 gameplay or about GTA 6")
    why: str = Field(description="one short line: what happens")
    hook: str = Field(description="on-screen hook text, max 6 words")
    yt_title: str = Field(description="YouTube Shorts title, under 70 chars, names the creator")
    description: str = Field(description="1-2 casual lines, no hashtags, no credit line")
    hashtags: list[str] = Field(description="3-5 hashtags starting with #")
    tiktok_caption: str = Field(description="TikTok caption with hashtags, under 150 chars")
    ig_caption: str = Field(description="Instagram Reels caption with hashtags, under 200 chars")


class Picks(BaseModel):
    moments: list[Moment]


class PostText(BaseModel):
    hook: str
    yt_title: str
    description: str
    hashtags: list[str]
    tiktok_caption: str
    ig_caption: str


SYSTEM = """You pick short-form clips from gaming videos and live streams and write the post
text for each one. Follow the rules below exactly. The transcript is "[seconds] text"; lines
marked 🔥 / 🔥🔥 are where chat exploded, people laughed/screamed, or viewers commented that
timestamp: strong hints, but only pick a moment if it is actually good. Returning zero moments
for a boring video is correct. Clip boundaries must line up with transcript timestamps: start
right before the setup, end just after the payoff.
Post text must sound like a real person in the clip niche: short, casual, lowercase is fine,
no corporate or AI-sounding phrasing.

FORMAT RULES:
{rules}

WHAT HAS BEEN WORKING (learned from research and our own posts' results):
{learned}"""


def _client():
    return anthropic.Anthropic()


_avail: tuple[float, bool] = (0.0, False)


def available(cfg) -> bool:
    """Can we reach Claude? Cached for 10 minutes, so the edit path can wait instead of
    downloading a long VOD only to fail at the picking step."""
    import time
    global _avail
    if time.time() - _avail[0] < 600:
        return _avail[1]
    try:
        _client().models.retrieve(cfg["claude"]["model"])
        ok = True
    except anthropic.APIConnectionError:
        ok = True  # a network blip: let the normal retry logic handle it
    except Exception as e:  # noqa: BLE001  (no credentials, bad key, ...)
        log.warning("Claude unavailable, edited clips wait: %s", str(e)[:120])
        ok = False
    _avail = (time.time(), ok)
    return ok


def _parse(cfg, system: str, user: str, schema):
    resp = _client().beta.messages.parse(
        model=cfg["claude"]["model"], max_tokens=16000, system=system,
        messages=[{"role": "user", "content": user}], output_format=schema,
        output_config={"effort": cfg["claude"].get("effort", "medium")},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        log.warning("no usable output (stop_reason=%s)", resp.stop_reason)
        return None
    return resp.parsed_output


def system_prompt(cfg) -> str:
    return SYSTEM.format(rules=cfg.format_rules(), learned=cfg.learned_rules() or "(nothing yet)")


def pick_moments(cfg, *, creator: str, title: str, transcript: str, duration: float,
                 hint: str | None = None, trend_titles: list[str] | None = None,
                 max_clips: int | None = None, length: tuple[float, float] | None = None,
                 brief: str = "") -> list[Moment]:
    c = cfg["clips"]
    max_clips = max_clips or c["max_clips_per_video"]
    lo, hi = length or (float(c["min_seconds"]), float(c["max_seconds"]))
    lines = [f"Creator: {creator}", f"Title: {title}", f"Length: {duration:.0f} s",
             f"Return at most {max_clips} moments. Each part {lo:.0f}-{hi:.0f} s, "
             f"at most {c['max_parts']} parts per moment."]
    if brief:
        lines.append("This creator runs a paid clipping campaign; clips must follow its brief:\n" + brief)
    if hint:
        lines.append(f'A popular clip channel just posted this moment, titled "{hint}". Find it.')
    if trend_titles:
        lines.append("Recent clip-channel titles for this creator (what's hot; don't copy):\n- "
                     + "\n- ".join(trend_titles[:15]))
    lines.append("TRANSCRIPT:\n" + transcript)
    out = _parse(cfg, system_prompt(cfg), "\n\n".join(lines), Picks)
    if not out:
        return []
    good = []
    for m in out.moments:
        parts = []
        for p in m.parts[: c["max_parts"]]:
            p.start, p.end = max(0.0, p.start), min(duration, p.end)
            if p.end - p.start > hi:
                p.end = p.start + hi
            if p.end - p.start >= lo - 5:
                parts.append(p)
        if parts and m.score >= c["min_score"]:
            m.parts = parts
            good.append(m)
    good.sort(key=lambda m: m.parts[0].start)
    return good[:max_clips]


def write_post_text(cfg, *, creator: str, title: str, transcript: str = "") -> PostText | None:
    """For fast clips: just the caption/title/hashtags, no moment picking."""
    user = (f"Write the post text for this clip. Creator: {creator}. Original clip title: \"{title}\".\n"
            f"What's said in it:\n{transcript[:4000] or '(no transcript)'}")
    return _parse(cfg, system_prompt(cfg), user, PostText)
