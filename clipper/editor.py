"""ffmpeg rendering: vertical 1080x1920, word-by-word highlighted captions, hook
title, part badges, progress bar, thumbnail."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Arial Black,88,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,2,60,60,520,1
Style: Hook,Arial Black,66,&H00FFFFFF,&H00FFFFFF,&H00000000,&HC0000000,-1,0,0,0,100,100,0,0,3,18,0,8,70,70,230,1
Style: Badge,Arial Black,44,&H00000000,&H00000000,&H0000D4FF,&H0000D4FF,-1,0,0,0,100,100,0,0,3,10,0,9,40,50,90,1
Style: Next,Arial Black,64,&H0000D4FF,&H0000D4FF,&H00000000,&HC0000000,-1,0,0,0,100,100,0,0,1,6,0,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
HIGHLIGHT = "&H0000D4FF&"  # ASS colours are BGR: this is a bright yellow


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(text: str) -> str:
    return re.sub(r"[{}\\\n]", " ", text).strip()


def caption_chunks(segments: list[dict], start: float, end: float, max_words: int = 3):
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
    return chunks


def write_ass(path: Path, segments, start, end, *, hook="", part=1, parts=1, captions=True):
    dur = end - start
    ev = [ASS_HEADER]
    if hook:
        ev.append(f"Dialogue: 2,{_ts(0)},{_ts(min(3.0, dur))},Hook,,0,0,0,,{_clean(hook)}\n")
    if parts > 1:
        ev.append(f"Dialogue: 2,{_ts(0)},{_ts(dur)},Badge,,0,0,0,,PART {part}/{parts}\n")
        if part < parts:
            ev.append(f"Dialogue: 3,{_ts(max(0, dur - 2.5))},{_ts(dur)},Next,,0,0,0,,"
                      f"PART {part + 1} ON MY PAGE\n")
    if captions:
        chunks = caption_chunks(segments, start, end)
        for ci, ch in enumerate(chunks):
            chunk_end = ch[-1]["end"]
            if ci + 1 < len(chunks) and chunks[ci + 1][0]["start"] - chunk_end < 0.4:
                chunk_end = chunks[ci + 1][0]["start"]
            words = [_clean(w["word"]).upper() for w in ch]
            for wi, w in enumerate(ch):
                s = w["start"]
                e = ch[wi + 1]["start"] if wi + 1 < len(ch) else chunk_end
                text = " ".join(f"{{\\c{HIGHLIGHT}}}{t}{{\\c&H00FFFFFF&}}" if k == wi else t
                                for k, t in enumerate(words))
                pop = "{\\fscx85\\fscy85\\t(0,70,\\fscx100\\fscy100)}" if wi == 0 else ""
                ev.append(f"Dialogue: 0,{_ts(s - start)},{_ts(max(e, s + 0.15) - start)},Cap,,0,0,0,,{pop}{text}\n")
    path.write_text("".join(ev), encoding="utf-8")


def video_size(path: Path) -> tuple[int, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    st = json.loads(out)["streams"][0]
    return int(st["width"]), int(st["height"])


X264 = ["-c:v", "libx264", "-preset", os.environ.get("CLIPPER_X264_PRESET", "medium"), "-crf", "20"]
NVENC = ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "23", "-b:v", "0", "-maxrate", "12M",
         "-bufsize", "24M", "-bf", "2"]
_encoder: list[str] | None = None


def encoder() -> list[str]:
    """NVIDIA GPU encoder when it works on this PC (much faster), else x264.
    Force one with CLIPPER_ENCODER=x264 or nvenc."""
    global _encoder
    if _encoder is None:
        want = os.environ.get("CLIPPER_ENCODER", "auto").lower()
        _encoder = X264
        if want in ("auto", "nvenc"):
            ok = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                 "color=black:s=256x256:d=0.2", *NVENC, "-f", "null", "-"], capture_output=True)
            if ok.returncode == 0:
                _encoder = NVENC
    return _encoder


def render(source: Path, out: Path, *, start: float, end: float, segments: list[dict] | None = None,
           hook: str = "", part: int = 1, parts: int = 1, layout: str = "blur",
           captions: bool = True, progress_bar: bool = True) -> Path:
    """`start`/`end` are seconds in `source`'s timeline; `segments` must use the same timeline."""
    out.parent.mkdir(parents=True, exist_ok=True)
    dur = end - start
    ass = out.with_suffix(".ass")
    write_ass(ass, segments or [], start, end, hook=hook, part=part, parts=parts,
              captions=captions and bool(segments))
    w, h = video_size(source)
    fill = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
    if h >= w or layout == "fill":
        chain = f"[0:v]{fill},setsar=1[base]"
    else:
        # blur at quarter size then scale up: looks the same as a full-size blur, ~10x cheaper
        bg = "scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=6:2,scale=1080:1920"
        chain = (f"[0:v]split[a][b];[a]{bg}[bg];[b]crop=iw*0.72:ih,scale=1080:-2[fg];"
                 f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[base]")
    if progress_bar:
        chain += (f";color=c=0xFFD400:s=1080x12:d={dur:.2f}[pb];"
                  f"[base][pb]overlay=x='-w+w*t/{dur:.2f}':y=H-12:shortest=1[base2]")
        last = "base2"
    else:
        last = "base"
    chain += f";[{last}]ass={ass.name}[v]"
    def cmd(enc):
        return ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-ss", f"{start:.2f}", "-t", f"{dur:.2f}", "-i", str(source.resolve()),
                "-filter_complex", chain, "-map", "[v]", "-map", "0:a?",
                *enc, "-r", "30", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "160k", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
                "-movflags", "+faststart", out.name]
    # run inside the output folder so ass= needs no path escaping (Windows drive letters)
    enc = encoder()
    r = subprocess.run(cmd(enc), cwd=out.parent, capture_output=True, text=True)
    if r.returncode != 0 and enc is not X264:  # GPU busy/unavailable: fall back to the CPU encoder
        r = subprocess.run(cmd(X264), cwd=out.parent, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-1500:]}")
    thumbnail(out)
    return out


def thumbnail(video: Path, at: float = 1.5) -> Path:
    jpg = video.with_suffix(".jpg")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at}", "-i", str(video), "-frames:v", "1",
                    "-vf", "scale=360:-2", str(jpg)], capture_output=True)
    return jpg
