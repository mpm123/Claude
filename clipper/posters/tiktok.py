"""TikTok Content Posting API.

mode draft  -> video lands in your TikTok inbox/drafts (scope video.upload); tap to post.
mode direct -> posts straight to the profile (scope video.publish). Until TikTok audits
               your developer app, direct posts are forced to private.
App keys: TIKTOK_CLIENT_KEY / TIKTOK_CLIENT_SECRET (dashboard > Accounts, or env vars).
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path
from urllib.parse import quote

import requests

from . import app_secret

API = "https://open.tiktokapis.com/v2"


def _tc(cfg):
    return cfg["posting"]["tiktok"]


def _token_file(cfg) -> Path:
    return cfg.secret(_tc(cfg)["token_file"])


def _save(cfg, tok: dict):
    tok["obtained_at"] = int(time.time())
    p = _token_file(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(tok), encoding="utf-8")


def auth_url(cfg) -> str:
    scope = "video.upload" if _tc(cfg).get("mode", "draft") == "draft" else "video.publish"
    scope += ",user.info.basic,video.list"
    return (f"https://www.tiktok.com/v2/auth/authorize/?client_key={app_secret('TIKTOK_CLIENT_KEY')}"
            f"&scope={scope}&response_type=code&redirect_uri={quote(_tc(cfg)['redirect_uri'], safe='')}"
            f"&state=clipper")


def exchange_code(cfg, code: str) -> None:
    code = requests.utils.unquote(code.strip())
    if "code=" in code:  # user pasted the whole redirect URL
        code = code.split("code=")[1].split("&")[0]
    r = requests.post(f"{API}/oauth/token/", timeout=30, data={
        "client_key": app_secret("TIKTOK_CLIENT_KEY"), "client_secret": app_secret("TIKTOK_CLIENT_SECRET"),
        "code": code, "grant_type": "authorization_code", "redirect_uri": _tc(cfg)["redirect_uri"]})
    tok = r.json()
    if "access_token" not in tok:
        raise RuntimeError(f"TikTok sign-in failed: {tok}")
    _save(cfg, tok)


def access_token(cfg) -> str:
    p = _token_file(cfg)
    if not p.exists():
        raise RuntimeError("TikTok not connected")
    tok = json.loads(p.read_text(encoding="utf-8"))
    if time.time() > tok["obtained_at"] + tok.get("expires_in", 0) - 300:
        r = requests.post(f"{API}/oauth/token/", timeout=30, data={
            "client_key": app_secret("TIKTOK_CLIENT_KEY"), "client_secret": app_secret("TIKTOK_CLIENT_SECRET"),
            "grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
        new = r.json()
        if "access_token" not in new:
            raise RuntimeError(f"TikTok token refresh failed (reconnect the account): {new}")
        _save(cfg, new)
        tok = new
    return tok["access_token"]


class TikTokPoster:
    name = "tiktok"

    def connected(self, cfg) -> bool:
        return _token_file(cfg).exists()

    def post_url(self, cfg, ext: str) -> str | None:
        return None  # draft/inbox uploads only get a link once you post them in the app

    def post(self, cfg, clip) -> str:
        mode = _tc(cfg).get("mode", "draft")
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
            body = {"post_info": {"title": (clip["tiktok_caption"] or "")[:2200],
                                  "privacy_level": _tc(cfg).get("privacy_level", "SELF_ONLY")},
                    "source_info": source}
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


def views(cfg, publish_ids: list[str]) -> dict[str, int]:
    """publish_id -> views, for posts that went public (needs video.list scope)."""
    out = {}
    headers = {"Authorization": f"Bearer {access_token(cfg)}", "Content-Type": "application/json; charset=UTF-8"}
    vid_for = {}
    for pid in publish_ids:
        r = requests.post(f"{API}/post/publish/status/fetch/", headers=headers, json={"publish_id": pid}, timeout=30)
        ids = (r.json().get("data") or {}).get("publicaly_available_post_id") or []
        if ids:
            vid_for[str(ids[0])] = pid
    if vid_for:
        r = requests.post(f"{API}/video/query/?fields=id,view_count", headers=headers, timeout=30,
                          json={"filters": {"video_ids": list(vid_for)[:20]}})
        for v in (r.json().get("data") or {}).get("videos", []):
            out[vid_for[str(v["id"])]] = int(v.get("view_count") or 0)
    return out
