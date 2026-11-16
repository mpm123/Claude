"""ffmpeg: cut, make vertical 1080x1920, burn in word captions + hook title."""
from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path

log = logging.getLogger("editor")

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Arial Black,88,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,2,60,60,520,1
Style: Hook,Arial Black,68,&H00FFFFFF,&H00FFFFFF,&H00000000,&HC0000000,-1,0,0,0,100,100,0,0,3,18,0,8,70,70,230,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(text: str) -> str:
    return text.replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def caption_chunks(segments: list[dict], start: float, end: float, max_words: int = 3):
    """Group whisper words inside [start, end] into 1-3 word on-screen chunks."""
    words = [w for s in segments for w in s.get("words", []) if w["end"] > start and w["start"] < end]
    chunks, cur = [], []
    for w in words:
        if cur and (len(cur) >= max_words or w["start"] - cur[-1]["end"] > 0.6):
            chunks.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.!?,]$", w["word"].strip()):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    out = []
    for i, ch in enumerate(chunks):
        s = ch[0]["start"] - start
        e = ch[-1]["end"] - start
        if i + 1 < len(chunks):  # hold until the next chunk if the gap is small
            nxt = chunks[i + 1][0]["start"] - start
            if nxt - e < 0.4:
                e = nxt
        text = " ".join(w["word"].strip() for w in ch)
        out.append((max(0, s), max(e, s + 0.25), text))
    return out


def write_ass(path: Path, segments, start, end, hook: str, hook_seconds: float = 3.0):
    lines = [ASS_HEADER]
    if hook:
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(hook_seconds)},Hook,,0,0,0,,{_clean(hook)}\n")
    for s, e, text in caption_chunks(segments, start, end):
        text = _clean(text)
        # Pop-in effect: grow from 80% to 100% over 80 ms.
        lines.append(f"Dialogue: 0,{_ts(s)},{_ts(e)},Cap,,0,0,0,,"
                     f"{{\\fscx80\\fscy80\\t(0,80,\\fscx100\\fscy100)}}{text.upper()}\n")
    path.write_text("".join(lines), encoding="utf-8")


def video_size(path: Path) -> tuple[int, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
         "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    st = json.loads(out)["streams"][0]
    return int(st["width"]), int(st["height"])


def render(source: Path, out: Path, *, start: float, end: float, segments: list[dict], hook: str,
           layout: str = "blur") -> Path:
    """Render a vertical Short. `start`/`end` are seconds in `source`'s timeline;
    `segments` must be in the same timeline."""
    out.parent.mkdir(parents=True, exist_ok=True)
    ass = out.with_suffix(".ass")
    write_ass(ass, segments, start, end, hook)
    w, h = video_size(source)
    fill = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
    if h >= w or layout == "fill":
        vf = f"[0:v]{fill},setsar=1,ass={ass.name}[v]"
    else:
        # Blurred full-frame background + zoomed centre of the gameplay in the middle.
        vf = (f"[0:v]split[a][b];[a]{fill},boxblur=20:2[bg];"
              f"[b]crop=iw*0.72:ih,scale=1080:-2[fg];"
              f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,ass={ass.name}[v]")
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.2f}", "-t", f"{end - start:.2f}", "-i", str(source.resolve()),
        "-filter_complex", vf, "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-r", "30", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-movflags", "+faststart", out.name,
    ]
    # Run inside the output folder so the ass= path needs no escaping (Windows drive letters).
    r = subprocess.run(cmd, cwd=out.parent, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-1500:]}")
    return out
