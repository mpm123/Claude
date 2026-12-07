"""Uploads Shorts with the official YouTube Data API v3.

One-time setup: dashboard > Accounts > paste the OAuth client JSON > Connect YouTube.
"""
from __future__ import annotations

import logging

from . import full_description, hashtags

log = logging.getLogger("youtube")
SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.readonly"]


def _creds(cfg, interactive: bool = False):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    yc = cfg["posting"]["youtube"]
    token = cfg.secret(yc["token_file"])
    creds = Credentials.from_authorized_user_file(str(token), SCOPES) if token.exists() else None
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token.write_text(creds.to_json(), encoding="utf-8")
    if (not creds or not creds.valid) and interactive:
        from google_auth_oauthlib.flow import InstalledAppFlow
        flow = InstalledAppFlow.from_client_secrets_file(str(cfg.secret(yc["client_secret_file"])), SCOPES)
        creds = flow.run_local_server(port=0)
        token.parent.mkdir(parents=True, exist_ok=True)
        token.write_text(creds.to_json(), encoding="utf-8")
    if not creds or not creds.valid:
        raise RuntimeError("YouTube not connected: dashboard > Accounts > Connect YouTube")
    return creds


def service(cfg, interactive=False):
    from googleapiclient.discovery import build
    return build("youtube", "v3", credentials=_creds(cfg, interactive), cache_discovery=False)


class YouTubePoster:
    name = "youtube"

    def connected(self, cfg) -> bool:
        return cfg.secret(cfg["posting"]["youtube"]["token_file"]).exists()

    def post_url(self, cfg, ext: str) -> str:
        return f"https://www.youtube.com/shorts/{ext}"

    def post(self, cfg, clip) -> str:
        from googleapiclient.http import MediaFileUpload

        yc = cfg["posting"]["youtube"]
        tags = [t.lstrip("#") for t in hashtags(clip)]
        title = clip["yt_title"][:95]
        if "#shorts" not in title.lower() and len(title) < 88:
            title += " #shorts"
        body = {
            "snippet": {"title": title, "description": full_description(clip)[:4900],
                        "tags": tags + [clip["creator"]], "categoryId": "20"},  # 20 = Gaming
            "status": {"privacyStatus": yc.get("privacy", "public"), "selfDeclaredMadeForKids": False},
        }
        media = MediaFileUpload(clip["file"], mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
        req = service(cfg).videos().insert(part="snippet,status", body=body, media_body=media)
        resp = None
        while resp is None:
            _status, resp = req.next_chunk()
        vid = resp["id"]
        log.info("uploaded https://youtube.com/shorts/%s", vid)
        return vid


def views(cfg, video_ids: list[str]) -> dict[str, int]:
    if not video_ids:
        return {}
    out = {}
    yt = service(cfg)
    for i in range(0, len(video_ids), 50):
        r = yt.videos().list(part="statistics", id=",".join(video_ids[i:i + 50])).execute()
        for it in r.get("items", []):
            out[it["id"]] = int(it["statistics"].get("viewCount", 0))
    return out
