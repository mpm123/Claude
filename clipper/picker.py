"""Asks Claude for the best moments in a transcript and writes each clip's
hook, title, description and hashtags in the same call."""
from __future__ import annotations

import logging

import anthropic
from pydantic import BaseModel, Field

log = logging.getLogger("picker")


class Moment(BaseModel):
    start: float = Field(description="clip start, seconds, taken from the transcript timestamps")
    end: float = Field(description="clip end, seconds")
    score: int = Field(description="1-10: would a stranger scrolling stop and watch to the end")
    is_gta6: bool = Field(description="true if this moment is GTA 6 gameplay or about GTA 6")
    why: str = Field(description="one short line: what happens")
    hook: str = Field(description="on-screen hook text, max 6 words, per the rules")
    yt_title: str = Field(description="YouTube Shorts title, under 70 chars, credits creator")
    description: str = Field(description="1-2 casual lines, no hashtags, no credit line")
    hashtags: list[str] = Field(description="3-5 hashtags, each starting with #")
    tiktok_caption: str = Field(description="TikTok caption incl. hashtags, under 150 chars")


class Picks(BaseModel):
    moments: list[Moment]


SYSTEM = """You pick short-form clips from gaming videos and streams for a GTA 6 clip channel
and write the post text for each one. Follow the format rules exactly. You will be given a
timestamped transcript ([seconds] text). Choose only genuinely great moments: it is normal
and good to return zero or one moment for a boring video. Timestamps you return must line up
with the transcript so the clip starts right before the setup and ends just after the payoff.
Write post text like a real person in the GTA/streamer clip niche: short, casual, lowercase is
fine, no corporate or AI-sounding phrasing.

FORMAT RULES:
{rules}"""


def pick_moments(cfg, *, creator: str, credit: str, title: str, transcript: str,
                 duration: float, hint: str | None, trend_titles: list[str]) -> list[Moment]:
    c = cfg["clips"]
    parts = [
        f"Creator: {creator} (credit as {credit})",
        f"Video title: {title}",
        f"Video length: {duration:.0f} s",
        f"Return at most {c['max_clips_per_video']} moments, each {c['min_seconds']}-{c['max_seconds']} s long.",
    ]
    if hint:
        parts.append("A popular clipping channel just posted a Short of a moment in this section titled "
                     f"\"{hint}\". Find that moment (and only add others if they're just as strong).")
    if trend_titles:
        parts.append("Recent titles from clipping channels for this creator (shows what's hot; "
                     "do NOT copy them):\n- " + "\n- ".join(trend_titles[:15]))
    parts.append("TRANSCRIPT:\n" + transcript)

    client = anthropic.Anthropic()
    try:
        resp = client.beta.messages.parse(
            model=cfg["claude"]["model"],
            max_tokens=16000,
            system=SYSTEM.format(rules=cfg.format_rules()),
            messages=[{"role": "user", "content": "\n\n".join(parts)}],
            output_format=Picks,
            output_config={"effort": cfg["claude"].get("effort", "medium")},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.BadRequestError as e:
        # e.g. transcript too long; caller marks the video failed
        raise RuntimeError(f"Claude rejected request: {e}") from e
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        log.warning("no usable output (stop_reason=%s)", resp.stop_reason)
        return []

    out = []
    for m in resp.parsed_output.moments:
        m.start = max(0.0, m.start)
        m.end = min(duration, m.end)
        length = m.end - m.start
        if length < c["min_seconds"] - 5:
            continue
        if length > c["max_seconds"]:
            m.end = m.start + c["max_seconds"]
        if m.score < c["min_score"]:
            continue
        out.append(m)
    out.sort(key=lambda m: m.start)  # post in chronological order
    return out[: c["max_clips_per_video"]]
