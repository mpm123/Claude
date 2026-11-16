"""Download (yt-dlp) and transcribe (faster-whisper)."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import yt_dlp

log = logging.getLogger("media")


class NotReady(Exception):
    """Video is live / upcoming / still processing: try again later."""


def probe(url: str) -> dict:
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    if info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
        raise NotReady(info.get("live_status"))
    return info


def download(url: str, out_dir: Path, section: tuple[float, float] | None = None) -> Path:
    """Download best <=1080p mp4. With `section`, only that time range is fetched."""
    out_dir.mkdir(parents=True, exist_ok=True)
    opts = {
        "quiet": True,
        "no_warnings": True,
        "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
        "merge_output_format": "mp4",
        "outtmpl": str(out_dir / "source.%(ext)s"),
        "overwrites": True,
        "retries": 5,
        "fragment_retries": 10,
    }
    if section:
        from yt_dlp.utils import download_range_func
        opts["download_ranges"] = download_range_func(None, [section])
        opts["force_keyframes_at_cuts"] = True
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    files = sorted(out_dir.glob("source.*"), key=lambda p: p.stat().st_size, reverse=True)
    if not files:
        raise RuntimeError("download produced no file")
    return files[0]


_model = None


def transcribe(video: Path, model_name: str = "small", device: str = "auto") -> list[dict]:
    """Returns segments: [{start, end, text, words:[{start,end,word}]}]. Cached next to the video."""
    cache = video.with_suffix(".transcript.json")
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        compute = "int8" if device in ("cpu", "auto") else "float16"
        _model = WhisperModel(model_name, device=device, compute_type=compute)
    segments, _info = _model.transcribe(str(video), word_timestamps=True, vad_filter=True)
    out = []
    for s in segments:
        out.append({
            "start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip(),
            "words": [{"start": round(w.start, 2), "end": round(w.end, 2), "word": w.word}
                      for w in (s.words or [])],
        })
    cache.write_text(json.dumps(out), encoding="utf-8")
    return out


def transcript_for_prompt(segments: list[dict], offset: float = 0.0) -> str:
    lines = []
    for s in segments:
        t = s["start"] + offset
        lines.append(f"[{t:.1f}] {s['text']}")
    return "\n".join(lines)
