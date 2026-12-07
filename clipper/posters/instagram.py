"""Instagram Reels via the Instagram API with Instagram Login (official).

Needs: an Instagram Professional account (Creator or Business, free to switch in the app)
and a Meta developer app with the Instagram product. App id/secret: INSTAGRAM_APP_ID /
INSTAGRAM_APP_SECRET (dashboard > Accounts, or env vars).
Videos are sent with the resumable upload, so no public video hosting is needed.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import quote

import requests

from . import app_secret, credit_lines

SCOPES = "instagram_business_basic,instagram_business_content_publish,instagram_business_manage_insights"


def _ic(cfg):
    return cfg["posting"]["instagram"]


def _base(cfg) -> str:
    ic = _ic(cfg)
    return f"https://{ic.get('api_host', 'graph.instagram.com')}/{ic.get('api_version', 'v23.0')}"


def _token_file(cfg) -> Path:
    return cfg.secret(_ic(cfg)["token_file"])


def _save(cfg, tok):
    tok["obtained_at"] = int(time.time())
    p = _token_file(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(tok), encoding="utf-8")


def auth_url(cfg) -> str:
    return (f"https://www.instagram.com/oauth/authorize?client_id={app_secret('INSTAGRAM_APP_ID')}"
            f"&redirect_uri={quote(_ic(cfg)['redirect_uri'], safe='')}&response_type=code&scope={SCOPES}")


def exchange_code(cfg, code: str) -> None:
    code = code.strip()
    if "code=" in code:
        code = code.split("code=")[1].split("&")[0]
    code = code.split("#")[0]
    r = requests.post("https://api.instagram.com/oauth/access_token", timeout=30, data={
        "client_id": app_secret("INSTAGRAM_APP_ID"), "client_secret": app_secret("INSTAGRAM_APP_SECRET"),
        "grant_type": "authorization_code", "redirect_uri": _ic(cfg)["redirect_uri"], "code": code})
    short = r.json()
    if "access_token" not in short:
        raise RuntimeError(f"Instagram sign-in failed: {short}")
    r = requests.get("https://graph.instagram.com/access_token", timeout=30, params={
        "grant_type": "ig_exchange_token", "client_secret": app_secret("INSTAGRAM_APP_SECRET"),
        "access_token": short["access_token"]})
    long = r.json()
    if "access_token" not in long:
        raise RuntimeError(f"Instagram long-lived token failed: {long}")
    me = requests.get(f"{_base(cfg)}/me", params={"fields": "user_id,username",
                                                  "access_token": long["access_token"]}, timeout=30).json()
    long["user_id"] = str(me.get("user_id") or short.get("user_id"))
    long["username"] = me.get("username")
    _save(cfg, long)


def _token(cfg) -> dict:
    tok = json.loads(_token_file(cfg).read_text(encoding="utf-8"))
    # long-lived tokens last ~60 days; refresh once they're over a week old
    if time.time() > tok["obtained_at"] + 7 * 86400:
        r = requests.get("https://graph.instagram.com/refresh_access_token", timeout=30, params={
            "grant_type": "ig_refresh_token", "access_token": tok["access_token"]}).json()
        if "access_token" in r:
            tok.update(r)
            _save(cfg, tok)
    return tok


class InstagramPoster:
    name = "instagram"

    def connected(self, cfg) -> bool:
        return _token_file(cfg).exists()

    def post_url(self, cfg, ext: str) -> str | None:
        tok = _token(cfg)
        r = requests.get(f"{_base(cfg)}/{ext}", params={"fields": "permalink", "access_token": tok["access_token"]},
                         timeout=30).json()
        return r.get("permalink")

    def post(self, cfg, clip) -> str:
        tok = _token(cfg)
        at, uid, base = tok["access_token"], tok["user_id"], _base(cfg)
        caption = f"{clip['ig_caption'] or clip['yt_title']}\n\n{credit_lines(clip)}"[:2150]
        r = requests.post(f"{base}/{uid}/media", timeout=60, data={
            "media_type": "REELS", "upload_type": "resumable", "caption": caption,
            "share_to_feed": "true", "access_token": at}).json()
        if "id" not in r:
            raise RuntimeError(f"Instagram container failed: {r}")
        cid = r["id"]
        upload_uri = r.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{_ic(cfg).get('api_version', 'v23.0')}/{cid}"
        data = Path(clip["file"]).read_bytes()
        up = requests.post(upload_uri, data=data, timeout=600, headers={
            "Authorization": f"OAuth {at}", "offset": "0", "file_size": str(len(data))})
        if up.status_code != 200:
            raise RuntimeError(f"Instagram upload failed: {up.status_code} {up.text[:300]}")
        for _ in range(60):  # Instagram processes the video before it can be published
            st = requests.get(f"{base}/{cid}", params={"fields": "status_code,status", "access_token": at},
                              timeout=30).json()
            code = st.get("status_code")
            if code == "FINISHED":
                break
            if code in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"Instagram processing failed: {st}")
            time.sleep(10)
        else:
            raise RuntimeError("Instagram processing timed out")
        pub = requests.post(f"{base}/{uid}/media_publish", timeout=60,
                            data={"creation_id": cid, "access_token": at}).json()
        if "id" not in pub:
            raise RuntimeError(f"Instagram publish failed: {pub}")
        return pub["id"]


def views(cfg, media_ids: list[str]) -> dict[str, int]:
    tok = _token(cfg)
    out = {}
    for mid in media_ids:
        for metric in ("views", "plays"):
            r = requests.get(f"{_base(cfg)}/{mid}/insights", params={"metric": metric,
                                                                    "access_token": tok["access_token"]}, timeout=30).json()
            vals = r.get("data") or []
            if vals:
                out[mid] = int(vals[0].get("values", [{}])[0].get("value") or vals[0].get("total_value", {}).get("value") or 0)
                break
    return out
