"""TikTok Content Posting API.

mode: draft  -> uploads to your TikTok inbox (scope video.upload); you get a notification
                in the TikTok app and tap to post. Works before TikTok audits the app.
mode: direct -> posts directly (scope video.publish). Until TikTok audits your app,
                direct posts are forced to private ("SELF_ONLY").

One-time setup: python -m clipper auth-tiktok
Needs env vars TIKTOK_CLIENT_KEY and TIKTOK_CLIENT_SECRET from developers.tiktok.com.
"""
from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

import requests

from ..config import ROOT

API = "https://open.tiktokapis.com/v2"


def _token_path(cfg) -> Path:
    return ROOT / cfg["posting"]["tiktok_api"]["token_file"]


def _save(cfg, tok: dict):
    tok["obtained_at"] = int(time.time())
    p = _token_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(tok), encoding="utf-8")


def access_token(cfg) -> str:
    p = _token_path(cfg)
    if not p.exists():
        raise RuntimeError("TikTok not authorized: run  python -m clipper auth-tiktok")
    tok = json.loads(p.read_text(encoding="utf-8"))
    if time.time() > tok["obtained_at"] + tok.get("expires_in", 0) - 300:
        r = requests.post(f"{API}/oauth/token/", data={
            "client_key": os.environ["TIKTOK_CLIENT_KEY"],
            "client_secret": os.environ["TIKTOK_CLIENT_SECRET"],
            "grant_type": "refresh_token",
            "refresh_token": tok["refresh_token"],
        }, timeout=30)
        r.raise_for_status()
        tok = r.json()
        if "access_token" not in tok:
            raise RuntimeError(f"TikTok token refresh failed: {tok}")
        _save(cfg, tok)
    return tok["access_token"]


def authorize_interactive(cfg):
    key = os.environ["TIKTOK_CLIENT_KEY"]
    redirect = os.environ.get("TIKTOK_REDIRECT_URI") or input("Redirect URI registered in your TikTok app: ").strip()
    scope = "video.upload" if cfg["posting"]["tiktok_api"].get("mode", "draft") == "draft" else "video.publish"
    print("\nOpen this URL on the computer, approve, then copy the `code` value from the address bar:\n")
    print(f"https://www.tiktok.com/v2/auth/authorize/?client_key={key}&scope={scope}"
          f"&response_type=code&redirect_uri={requests.utils.quote(redirect, safe='')}&state=clipper\n")
    code = requests.utils.unquote(input("code: ").strip())
    r = requests.post(f"{API}/oauth/token/", data={
        "client_key": key, "client_secret": os.environ["TIKTOK_CLIENT_SECRET"],
        "code": code, "grant_type": "authorization_code", "redirect_uri": redirect}, timeout=30)
    tok = r.json()
    if "access_token" not in tok:
        raise SystemExit(f"failed: {tok}")
    _save(cfg, tok)
    print("TikTok authorized.")


class TikTokPoster:
    name = "tiktok"
    counts_as_post = True

    def post(self, cfg, clip) -> str:
        mode = cfg["posting"]["tiktok_api"].get("mode", "draft")
        path = Path(clip["file"])
        size = path.stat().st_size
        chunk = size if size < 5 * 1024 * 1024 else 10 * 1024 * 1024
        count = max(1, math.floor(size / chunk))  # last chunk absorbs the remainder (API rule)
        source = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}
        headers = {"Authorization": f"Bearer {access_token(cfg)}", "Content-Type": "application/json; charset=UTF-8"}
        if mode == "draft":
            url, body = f"{API}/post/publish/inbox/video/init/", {"source_info": source}
        else:
            url = f"{API}/post/publish/video/init/"
            body = {"post_info": {"title": clip["tiktok_caption"][:2200], "privacy_level": "SELF_ONLY",
                                  "disable_comment": False}, "source_info": source}
        r = requests.post(url, headers=headers, json=body, timeout=60)
        data = r.json()
        if r.status_code != 200 or data.get("error", {}).get("code") not in (None, "ok"):
            raise RuntimeError(f"TikTok init failed: {data}")
        upload_url, publish_id = data["data"]["upload_url"], data["data"]["publish_id"]
        with path.open("rb") as f:
            for i in range(count):
                start = i * chunk
                end = size - 1 if i == count - 1 else start + chunk - 1
                f.seek(start)
                part = f.read(end - start + 1)
                up = requests.put(upload_url, data=part, timeout=300, headers={
                    "Content-Type": "video/mp4", "Content-Length": str(len(part)),
                    "Content-Range": f"bytes {start}-{end}/{size}"})
                if up.status_code not in (200, 201, 206):
                    raise RuntimeError(f"TikTok upload chunk {i} failed: {up.status_code} {up.text[:300]}")
        return publish_id
