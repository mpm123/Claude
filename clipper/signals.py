"""Where are the hot moments? Combines chat spikes, laugh/hype words in chat,
"clip that", loud reactions in the audio, and YouTube comments that mention a
timestamp into one "heat" score per 5-second bucket.
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

import requests
import yt_dlp

log = logging.getLogger("signals")
BUCKET = 5.0
HYPE = re.compile(r"(lmao|lmfao|lol|kekw|omegalul|lul|icant|💀|😂|🤣|hahah|(?:^|\s)w+\s*$|clip ?(it|that)|"
                  r"no ?way|nah+|bro+|crazy|insane|pog|holy|wtf|💯|🔥)", re.I)
CLIP = re.compile(r"clip (it|that|this)", re.I)
TS_RE = re.compile(r"(?<![\d:])(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?![\d:])")


# ------------------------------------------------------------------ chat
def youtube_chat(url: str, out_dir: Path) -> list[tuple[float, str]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True,
                               "writesubtitles": True, "subtitleslangs": ["live_chat"],
                               "outtmpl": str(out_dir / "chat.%(ext)s")}) as ydl:
            ydl.download([url])
    except Exception as e:  # noqa: BLE001
        log.info("no YouTube chat replay: %s", e)
        return []
    files = list(out_dir.glob("chat*.live_chat.json"))
    if not files:
        return []
    msgs = []
    for line in files[0].read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            d = json.loads(line)
            act = d["replayChatItemAction"]
            t = int(act.get("videoOffsetTimeMsec", 0)) / 1000
            for a in act.get("actions", []):
                item = a.get("addChatItemAction", {}).get("item", {})
                r = item.get("liveChatTextMessageRenderer") or item.get("liveChatPaidMessageRenderer")
                if r:
                    text = "".join(x.get("text", x.get("emoji", {}).get("shortcuts", [""])[0])
                                   for x in r.get("message", {}).get("runs", []))
                    msgs.append((t, text))
        except (KeyError, ValueError, IndexError):
            continue
    return msgs


TWITCH_GQL = "https://gql.twitch.tv/gql"
TWITCH_CLIENT = "kimne78kx3ncx6brgo4mv6wki5h1ko"  # Twitch's public web client id
COMMENTS_HASH = "b70a3591ff0f4e0313d126c6a1502d79a1c02baebb288227c582044aa76adf6a"


def twitch_chat(video_id: str, max_pages: int = 1500) -> list[tuple[float, str]]:
    """Best effort: Twitch sometimes blocks this. If it does, audio + transcript still work."""
    msgs, cursor, s = [], None, requests.Session()
    s.headers.update({"Client-ID": TWITCH_CLIENT})
    for _ in range(max_pages):
        var = {"videoID": video_id, "cursor": cursor} if cursor else {"videoID": video_id, "contentOffsetSeconds": 0}
        body = [{"operationName": "VideoCommentsByOffsetOrCursor", "variables": var,
                 "extensions": {"persistedQuery": {"version": 1, "sha256Hash": COMMENTS_HASH}}}]
        try:
            r = s.post(TWITCH_GQL, json=body, timeout=20)
            comments = r.json()[0]["data"]["video"]["comments"]
        except Exception as e:  # noqa: BLE001
            if not msgs:
                log.info("Twitch chat replay unavailable: %s", e)
            break
        edges = comments.get("edges") or []
        for edge in edges:
            n = edge["node"]
            text = "".join(fr.get("text", "") for fr in n.get("message", {}).get("fragments", []))
            msgs.append((float(n.get("contentOffsetSeconds", 0)), text))
        if not comments.get("pageInfo", {}).get("hasNextPage") or not edges:
            break
        cursor = edges[-1].get("cursor")
        time.sleep(0.05)
    return msgs


def comment_timestamps(url: str, max_comments: int) -> list[float]:
    """Times people mention in comments ('3:41 💀'), a strong 'this part' signal."""
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True, "getcomments": True,
                               "extractor_args": {"youtube": {"max_comments": [str(max_comments)],
                                                              "comment_sort": ["top"]}}}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        log.info("comments unavailable: %s", e)
        return []
    out = []
    for c in info.get("comments") or []:
        weight = 1 + min(5, (c.get("like_count") or 0) // 50)
        for h, m, s in TS_RE.findall(c.get("text", "")):
            out.extend([int(h or 0) * 3600 + int(m) * 60 + int(s)] * weight)
    return out


# ------------------------------------------------------------------ heat
class Heat:
    def __init__(self, duration: float, chat=None, loud=None, comments=None, transcript=None):
        import numpy as np
        self.np = np
        n = max(1, int(duration // BUCKET) + 1)
        self.n = n
        heat = np.zeros(n)
        self.parts = {}
        if chat:
            rate, hype, clip = np.zeros(n), np.zeros(n), np.zeros(n)
            for t, text in chat:
                i = min(n - 1, int(t // BUCKET))
                rate[i] += 1
                if HYPE.search(text):
                    hype[i] += 1
                if CLIP.search(text):
                    clip[i] += 1
            heat += 1.0 * self._z(rate) + 1.2 * self._z(hype) + 0.8 * np.clip(clip, 0, 3)
            self.parts["chat"] = True
        if loud:
            per = np.full(n, -90.0)
            arr = np.array(loud)
            for i in range(n):
                seg = arr[int(i * BUCKET): int((i + 1) * BUCKET)]
                if len(seg):
                    per[i] = seg.max()
            heat += 0.9 * np.clip(self._z(per, window=60), -1, None)
            self.parts["audio"] = True
        if comments:
            cm = np.zeros(n)
            for t in comments:
                if 0 <= t < duration:
                    # people timestamp the start; the moment is just after
                    for k in range(0, 4):
                        cm[min(n - 1, int(t // BUCKET) + k)] += 1
            heat += 1.5 * np.clip(cm, 0, 6) / 2
            self.parts["comments"] = True
        if transcript:
            for s in transcript:
                if CLIP.search(s["text"]):
                    i = min(n - 1, int(s["start"] // BUCKET))
                    heat[max(0, i - 6): i + 1] += 1.5  # the moment is just before "clip that"
        # 0-10 scale: the hottest moment is 10 when it's a real spike; quiet videos stay low.
        self.heat = np.clip(10 * heat / max(float(heat.max()), 8.0), 0, 10)

    def _z(self, x, window: int = 120):
        """z-score against a rolling median so a busy stream doesn't drown the spikes."""
        np = self.np
        if len(x) < 3:
            return np.zeros_like(x)
        from numpy.lib.stride_tricks import sliding_window_view
        w = min(window, len(x))
        pad = np.pad(x, (w // 2, w - 1 - w // 2), mode="edge")
        med = np.median(sliding_window_view(pad, w), axis=1)
        mad = np.median(np.abs(sliding_window_view(pad, w) - med[:, None]), axis=1) + 1e-6
        return np.clip((x - med) / (1.4826 * mad + 0.5), -3, 8)

    def at(self, t: float) -> float:
        i = int(t // BUCKET)
        if 0 <= i < self.n:
            lo, hi = max(0, i - 1), min(self.n, i + 2)
            return float(self.heat[lo:hi].max())
        return 0.0

    def between(self, a: float, b: float) -> float:
        lo, hi = int(a // BUCKET), max(int(a // BUCKET) + 1, int(b // BUCKET))
        seg = self.heat[lo:hi]
        return float(seg.max()) if len(seg) else 0.0

    def windows(self, k: int, before: float = 150, after: float = 90, min_gap: float = 240):
        """Top-k hot spots as (start, end, peak_heat, peak_time), non-overlapping, in time order."""
        order = self.np.argsort(-self.heat)
        picked = []
        for i in order:
            t = i * BUCKET
            if self.heat[i] <= 1.5 or len(picked) >= k:
                break
            if all(abs(t - p) >= min_gap for p, _ in picked):
                picked.append((t, float(self.heat[i])))
        dur = self.n * BUCKET
        return sorted((max(0, t - before), min(dur, t + after), h, t) for t, h in picked)
