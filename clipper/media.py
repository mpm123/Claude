"""Downloading (yt-dlp), transcription (faster-whisper) and audio loudness."""
from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

import yt_dlp

log = logging.getLogger("media")


class NotReady(Exception):
    """Live / upcoming / still processing: try again later."""


def probe(url: str) -> dict:
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    if info.get("live_status") in ("is_live", "is_upcoming", "post_live") or info.get("is_live"):
        raise NotReady(info.get("live_status") or "live")
    return info


def _ydl_download(url: str, opts: dict) -> None:
    base = {"quiet": True, "no_warnings": True, "overwrites": True, "retries": 10,
            "fragment_retries": 20, "concurrent_fragment_downloads": 4}
    with yt_dlp.YoutubeDL({**base, **opts}) as ydl:
        ydl.download([url])


def _newest(out_dir: Path, stem: str) -> Path:
    files = [p for p in out_dir.glob(f"{stem}.*") if p.suffix not in (".json", ".part", ".ytdl")]
    if not files:
        raise RuntimeError(f"download produced no {stem} file")
    return max(files, key=lambda p: p.stat().st_mtime)


VIDEO_FMT = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"


def download_video(url: str, out_dir: Path, stem: str = "source",
                   section: tuple[float, float] | None = None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    opts = {"format": VIDEO_FMT, "merge_output_format": "mp4", "outtmpl": str(out_dir / f"{stem}.%(ext)s")}
    if section:
        from yt_dlp.utils import download_range_func
        opts["download_ranges"] = download_range_func(None, [section])
        opts["force_keyframes_at_cuts"] = True
    _ydl_download(url, opts)
    return _newest(out_dir, stem)


def download_audio(url: str, out_dir: Path) -> Path:
    """Audio only (much smaller than video): used to find the hot spots in long VODs."""
    out_dir.mkdir(parents=True, exist_ok=True)
    _ydl_download(url, {"format": "ba[abr<=96]/ba/worstaudio/b", "outtmpl": str(out_dir / "audio.%(ext)s")})
    return _newest(out_dir, "audio")


# ------------------------------------------------------------------ transcription
_model = None
_force_cpu = False


def _add_cuda_dlls() -> None:
    """Windows: faster-whisper (ctranslate2) needs cuBLAS/cuDNN for CUDA 12. They come from
    the nvidia-cublas-cu12 / nvidia-cudnn-cu12 pip wheels; put their DLL folders on the path."""
    import os
    import sys
    if sys.platform != "win32":
        return
    try:
        import nvidia
    except ImportError:
        return
    for root in getattr(nvidia, "__path__", []):
        for sub in ("cublas", "cudnn"):
            d = Path(root) / sub / "bin"
            if d.is_dir() and str(d) not in os.environ.get("PATH", ""):
                os.environ["PATH"] = f"{d}{os.pathsep}{os.environ.get('PATH', '')}"
                os.add_dll_directory(str(d))


def _whisper(cfg):
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        device = "cpu" if _force_cpu else cfg["whisper"].get("device", "auto")
        if device != "cpu":
            _add_cuda_dlls()
        _model = WhisperModel(cfg["whisper"]["model"], device=device,
                              compute_type="float16" if device == "cuda" else "int8")
    return _model


def _is_gpu_error(e: Exception) -> bool:
    s = str(e).lower()
    return any(k in s for k in ("cuda", "cublas", "cudnn", "gpu"))


def transcribe(cfg, media_file: Path, start: float = 0.0, end: float | None = None) -> list[dict]:
    """Segments [{start,end,text,words:[{start,end,word}]}] in the FILE's timeline.
    With start/end, only that range is transcribed (cached per range)."""
    tag = f".{int(start)}-{int(end)}" if end else ""
    cache = media_file.with_name(media_file.stem + tag + ".transcript.json")
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    src = media_file
    if end is not None:
        src = media_file.with_name(media_file.stem + tag + ".wav")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{end - start:.2f}",
                        "-i", str(media_file), "-ac", "1", "-ar", "16000", str(src)], check=True)
    def run():
        segments, _ = _whisper(cfg).transcribe(str(src), word_timestamps=True, vad_filter=True)
        return [{"start": round(s.start + start, 2), "end": round(s.end + start, 2), "text": s.text.strip(),
                 "words": [{"start": round(w.start + start, 2), "end": round(w.end + start, 2), "word": w.word}
                           for w in (s.words or [])]} for s in segments]
    global _model, _force_cpu
    try:
        out = run()
    except RuntimeError as e:
        if _force_cpu or not _is_gpu_error(e):
            raise
        log.warning("Whisper GPU failed (%s); switching to CPU for this session", e)
        _model, _force_cpu = None, True
        out = run()
    if src != media_file:
        src.unlink(missing_ok=True)
    cache.write_text(json.dumps(out), encoding="utf-8")
    return out


def transcript_text(segments: list[dict], heat_at=None) -> str:
    lines = []
    for s in segments:
        mark = ""
        if heat_at:
            h = heat_at(s["start"])
            mark = " 🔥🔥" if h >= 6 else " 🔥" if h >= 3 else ""
        lines.append(f"[{s['start']:.1f}]{mark} {s['text']}")
    return "\n".join(lines)


# ------------------------------------------------------------------ audio loudness
def loudness_per_second(media_file: Path) -> list[float]:
    """RMS loudness (dB) for every second of the file. Streams through ffmpeg, so
    an 80-hour VOD works without loading it all into memory."""
    import numpy as np
    proc = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-i", str(media_file), "-ac", "1", "-ar", "8000",
                             "-f", "s16le", "-"], stdout=subprocess.PIPE)
    out = []
    chunk = 8000 * 2 * 60  # one minute of samples
    while True:
        buf = proc.stdout.read(chunk)
        if not buf:
            break
        a = np.frombuffer(buf[: len(buf) // 2 * 2], dtype=np.int16).astype(np.float32)
        n = len(a) // 8000
        if n == 0:
            continue
        sec = a[: n * 8000].reshape(n, 8000)
        rms = np.sqrt((sec ** 2).mean(axis=1)) + 1e-3
        out.extend((20 * np.log10(rms / 32768)).round(2).tolist())
    proc.wait()
    return out


def duration_of(media_file: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json",
                        str(media_file)], capture_output=True, text=True, check=True)
    return float(json.loads(r.stdout)["format"]["duration"])
