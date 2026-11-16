# GTA 6 Auto-Clipper

Watches creators' YouTube channels, cuts the best 25–59 s moments into vertical Shorts with big
captions and a hook title, writes a casual caption and hashtags for each one, and posts on a
date-based schedule. It runs unattended, sends phone alerts and a daily summary, and restarts
itself after a crash or reboot.

```
RSS poll (every 2–10 min) → yt-dlp download → Whisper transcript → Claude picks moments + writes captions
  → ffmpeg 9:16 render with captions → queue → paced posting (YouTube API / TikTok drafts / outbox folder)
```

## Setup at 2:30 (about 45 minutes)

1. **Install:** Python 3.11+, ffmpeg (Windows: `winget install ffmpeg`), Git. Then:
   ```
   git clone https://github.com/mpm123/claude && cd claude
   git checkout claude/gta6-auto-clipper-as55qj
   python -m pip install -r requirements.txt
   ```
2. **Claude API key:** create one at console.anthropic.com, then `setx ANTHROPIC_API_KEY "sk-ant-..."`
   (Windows) and open a new terminal.
3. **YouTube upload access** (Google Cloud console, signed in as the channel owner):
   - Create a project, enable **YouTube Data API v3**.
   - OAuth consent screen: External, add yourself as a **test user**.
   - Credentials → OAuth client ID → **Desktop app** → download JSON to `secrets/youtube_client_secret.json`.
   - Run `python -m clipper auth-youtube` and sign in as the channel.
   - ⚠️ Google locks uploads from unverified apps to **private**. Apply for the API audit
     (the form is linked from the YouTube API docs) as soon as possible. Until it passes, either flip
     videos to public from the YouTube Studio phone app, or post from the outbox folder (step 5).
4. **Phone alerts:** install the **ntfy** app, subscribe to a long random topic name, and put the
   same name in `config.yaml` → `alerts.ntfy_topic`.
5. **Outbox:** every clip is also copied to `data/outbox/` with a `.txt` holding the title,
   description and TikTok caption. Point Google Drive or OneDrive at that folder to post from your phone.
6. **Clip channels:** `python -m clipper discover`, then add the real clip channels to
   `config.yaml` under each streamer as `mode: signal, poll_minutes: 2.5`.
7. **Test run (do this before leaving):**
   `python -m clipper test https://www.youtube.com/watch?v=<a recent Vanoss video>`
   It should make clips and post one. Check `python -m clipper status`.
8. **Run forever:** Windows: `powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1`
   as Administrator (sets never-sleep and starts at logon with auto-restart), then turn on
   automatic sign-in. Mac: `scripts/run_forever.sh` as a Login Item.

TikTok (optional): register an app at developers.tiktok.com with Content Posting API, set
`TIKTOK_CLIENT_KEY` / `TIKTOK_CLIENT_SECRET`, run `python -m clipper auth-tiktok`, and set
`posting.tiktok_api.enabled: true`. Clips land in your TikTok inbox as drafts (mode `draft`).

## Commands
| | |
|---|---|
| `python -m clipper run` | the main loop |
| `python -m clipper status` | queue, clips and posts, and what's next |
| `python -m clipper post-now` | post the next clip now, ignoring pacing |
| `python -m clipper summary` | send the daily summary now |

## How it decides
- **Watch list:** `config.yaml` → `creators`. Priority 1 (the Vanoss crew) is processed first.
- **Shorts / clip channels (`mode: signal`):** when a clip channel posts a Short, the program reads its
  description for a link to the original video and timestamp. It then downloads only about 6 minutes
  around that moment and cuts **its own** clip. If there's no link, the Short's title is still used as
  a "what's hot" hint for the picker. The clipper's edit is never reposted (see "Design choices").
- **Moments:** Claude reads the transcript and `format_rules.md`. It returns at most 3 moments per
  video scored 7/10 or higher, and a boring video gives zero.
- **Posting order:** finish the current video's clips in chronological order. Then GTA 6 content
  first, then creator priority, then freshness.
- **Pacing:** `schedule.phases` switches by date: warm-up on Nov 17, launch on Nov 19, then the
  hype phase with no end date. Gaps are randomized. A daily cap applies, plus the YouTube quota
  cap of about 6 uploads a day. Repeated upload errors double the gaps, and more errors pause
  posting for 6 hours with an urgent alert.
- **Logs:** `data/logs/clipper.log` and `errors.log`. State is kept in `data/clipper.db`, so nothing
  is posted twice.

## Design choices
- **No re-uploading other clippers' Shorts, no cropping or blurring their watermarks.** That would be
  reposting someone else's edit: Content ID or a manual claim, "reused content" demonetization, and
  removing a watermark to hide the source is its own legal problem. Using clip channels as a
  *pointer* to the original moment keeps the speed advantage and avoids all of that.
- **Posting uses the official APIs, not browser automation.** Both platforms ban automated browser
  posting and detect it, and a banned account in launch week would cost more than private-until-audit.
  The outbox folder covers the gap.

## Not built yet (later phases)
- VOD sweep for long streams: videos over 4 h are parked as `vod_later`.
- Twitch and Kick live detection, streamlink recording, chat-spike detection.
- Facecam + gameplay stacked layout for streamers.
