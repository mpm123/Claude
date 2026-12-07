# Auto-Clipper: project synopsis

Hand this to any new Claude session working on the project. Read it before touching the code, then
read README.md and research/CAMPAIGNS.md.

## What it is
A program that runs on my Windows PC around the clock. It **follows YouTubers and streamers** (Twitch,
Kick, YouTube). Whenever one of them uploads a video or finishes a stream, it automatically:
1. Downloads it and finds the best moments.
2. Cuts them into vertical short-form clips (9:16, 20–59 seconds) with captions.
3. Lets me **review** them.
4. **Auto-posts** the approved ones to **TikTok, Instagram Reels and YouTube Shorts** on a
   smart schedule.

The niche to start with is **GTA 6 and big gaming/IRL streamers**: Vanoss crew (Vanoss, H2O Delirious,
Nogla, Wildcat), Kai Cenat, IShowSpeed, Jynxzi, Lacy, Stable Ronaldo, Marlon, and others.

## The business plan
1. **Make money now with paid clipping campaigns.** Creators pay clippers per 1,000 views through
   **Content Rewards** (on Whop; the biggest and most trusted, about $1 per 1K views, 10% fee) and
   **Vyro** (MrBeast's; about $1.50–$3 per 1K). Joining a creator's campaign is also our *permission*
   to clip them. Posts must come from social accounts verified on the campaign platform, and each post
   link gets submitted fast (often within about 30 minutes).
2. **Grow our own clip pages** on TikTok, Instagram and YouTube.
3. **Later, sell it as a product** for $30–50 a month. The edge over Opus Clip and similar tools:
   you just click **Follow** on creators and it does everything automatically. No pasting links in.

## How it works (pipeline)
- **Following:**
  - YouTube is checked through RSS feeds.
  - Twitch VODs and Twitch clips are fetched with yt-dlp.
  - Kick uses its API.
  - Each creator is checked every few minutes. It waits until a stream ends before clipping the VOD.
- **Finding the best moments:** it builds a "heat map" of the video from:
  - chat activity spikes (messages per second, hype and laugh words, "clip that");
  - audio loudness (yelling, laughing);
  - YouTube comment timestamps;
  - the transcript.

  For long VODs (hours long) it downloads only the audio first, finds the hot spots, transcribes just
  those (with Whisper), and downloads only the video sections it needs.
- **Picking clips:** the Claude API reads the transcript (with the heat marked on it) and picks up to
  about 5 moments per video. For each one it writes a score, a hook, and titles, descriptions,
  hashtags and captions for each platform. Only clips scoring at least 7 are kept. If a moment needs
  more time, it makes a **multi-part** clip (Part 1/2/3): the parts post 20–45 minutes apart and end
  with "PART 2 ON MY PAGE".
- **Editing (ffmpeg):**
  - 1080x1920 vertical with a blurred background;
  - word-by-word yellow captions and a hook title at the top;
  - a progress bar and a part badge;
  - loudness normalized;
  - NVIDIA GPU encoding (NVENC) when available.
- **Fast clips:** a separate mode that takes the platform's own popular Twitch/Kick clips (by view
  count) and posts them with only a vertical reframe and captions, no editing. These keep the
  Twitch/Kick branding.
- **Rules it learns from:** `format_rules.md` (my clip rules) and `learned_rules.md` (written by the
  bot from my posts' view counts and from researching top Shorts in the niche every week).

## Posting and the schedule (don't get banned)
- Only **official APIs**:
  - YouTube Data API;
  - TikTok Content Posting API (posts to drafts until TikTok approves the app);
  - Instagram API with Instagram Login.

  No browser bots, no logging in as me.
- **Ramp-up:**
  - 2 a day for a week, then 5 a day for a week, then 10 a day, then about 20 a day.
  - It only moves to the next step if views are holding up.
  - It posts only the **strongest** clips, only during active hours (9am–11pm), with at least 25
    minutes between posts.
  - It slows down or pauses automatically if uploads start failing.
- **Preview mode** (the default) runs everything for real but uploads nothing. **Live mode** posts.
  Switch between them on the Accounts tab.

## My review step (Review tab)
- Every clip the bot makes lands in the **Review** tab: a TikTok-style vertical feed of the day's
  clips.
- I scroll through and watch each one, then press **Approve** (or key A) or **Discard** (key D).
  Discard deletes the clip.
- Multi-part clips are reviewed as one item, with Part 1 / Part 2 buttons.
- Only **approved** clips get auto-posted, strongest first, following the schedule. This is
  `posting.require_approval: true`, which is on by default.
- I can open past days to catch up, and see what I approved, discarded and posted.

## Paid campaign support
- Each followed creator can have "paid campaign settings" (Follow tab) copied from the campaign brief:
  - required hashtags, @mentions and #ad disclosure;
  - minimum and maximum length;
  - which platforms are allowed;
  - whether burned-in captions are required.
- Every clip of that creator then follows those rules automatically.
- After a campaign clip posts, I get an urgent phone alert, "SUBMIT to <campaign> now", with the link.
- The **Campaigns** tab lists posts waiting to be submitted. TikTok drafts have no link until I post
  them from the app, so I paste that link in afterwards, then click **Mark submitted**.
- Common reasons clips get rejected: duplicates or reused clips, footage the campaign doesn't allow,
  a missing #ad or required tags, the wrong length, and botted views.

## Dashboard (http://localhost:8765, on my PC only)
| Tab | What it's for |
|---|---|
| Review | Approve or discard each day's clips |
| Clips | Edited clips; edit captions |
| Fast clips | Twitch/Kick clips mode |
| Follow | Follow creators and set campaign rules |
| Campaigns | Posts to submit |
| Queue & schedule | Ramp step, what's next |
| Accounts | Connect TikTok, Instagram and YouTube; Preview/Live; approval on/off |
| Logs | Program logs |

Phone alerts come through the **ntfy** app: crashes, failed uploads, "submit now", and a daily summary.

## Hard rules (decided; don't change)
- **No watermark removal, and no reposting other clippers' edits.** We clip from the original
  creator's VOD or video, or from the platform's own Twitch/Kick clips.
- Only clip creators who allow it. Paid campaigns are the main way we get permission (a creator with
  campaign settings counts as allowed). Setting
  `require_clipping_permission: true` skips everyone else.
- Official posting APIs only. Never commit `secrets/` (account tokens) or `data/`.

## Tech
- Python 3.11+ (package `clipper/`), yt-dlp, faster-whisper, ffmpeg (with libass), numpy and SQLite.
- Claude API through the `anthropic` SDK, with the `ANTHROPIC_API_KEY` environment variable.
- Main files: `sources.py` (following), `signals.py` (heat map), `picker.py` (Claude), `editor.py`
  (ffmpeg), `pipeline.py`, `scheduler.py`, `campaigns.py`, `web.py` (dashboard), `posters/`,
  `analytics.py`, `doctor.py`.
- Settings are in `config.yaml`.
- Commands (`python -m clipper <cmd>`): `run`, `doctor`, `test <link>`, `follow <link>`, `status`,
  `research`, `learn`, `summary`.
- Code: GitHub `mpm123/claude`, branch `claude/gta6-auto-clipper-as55qj`.

## Where it stands (Dec 7, 2026)
- **First real run on the Windows PC (RTX 3080).** `doctor` passes except the Claude API key. A real
  Kai Cenat Twitch clip downloaded, transcribed and rendered, and following works on YouTube, Twitch
  and Kick. The Review tab works. Still in **Preview**.
- Whisper (large-v3) runs on the GPU through the `nvidia-cublas-cu12` / `nvidia-cudnn-cu12` pip
  packages, and ffmpeg encodes with NVENC. Both fall back to CPU automatically. A 20 s clip takes
  about 6 s to transcribe and 5 s to render.
- The edit path (Claude picking moments from full VODs) hasn't run for real yet: it needs the API key.
  Until then, VODs wait in the queue ("needs the Claude API key").
- **No social accounts exist yet.** SETUP_ACCOUNTS.md walks through creating and connecting them.

## Next steps (the checklist)
1. ~~Clone the repo, install Python 3.11+, Git and ffmpeg, then `pip install -r requirements.txt`.~~
2. Set the Claude API key: `setx ANTHROPIC_API_KEY "sk-ant-..."`, then open a new terminal.
3. ~~Run `python -m clipper doctor` and fix every ❌~~ (all fixed except the key).
4. ~~Run `python -m clipper test` on a Kai Cenat Twitch clip.~~ Repeat on a full VOD once the key is set.
5. Run `python -m clipper run`, open http://localhost:8765, and use the Review tab. Stay in **Preview**.
6. Create the TikTok, Instagram (switched to a Creator account) and YouTube accounts. Set up the
   developer apps and connect them in the Accounts tab:
   - YouTube uploads are **private** until Google audits the app. Request the audit, or make videos
     public in Studio, because campaign views only count on public posts.
   - TikTok posts to drafts until TikTok approves the app.
   - Instagram posts publicly right away.
7. Sign up on Content Rewards, verify the same accounts, join campaigns (IShowSpeed is active; check
   Kai Cenat and LACY), and enter each campaign's rules in the Follow tab.
8. Set up ntfy: install the app and put a random topic in `config.yaml` → `alerts.ntfy_topic`.
9. Run `scripts\install_windows.ps1` (as Administrator) so it auto-starts and never sleeps. Then
   switch to **Live**.
