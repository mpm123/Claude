# Auto-Clipper

Follow YouTubers and streamers. When they upload a video or finish a stream, the program
finds the best moments, edits them into vertical clips with captions, and posts the
strongest ones to YouTube Shorts, TikTok and Instagram Reels. New accounts start slow
and build up.

Everything is controlled from a **local dashboard** at http://localhost:8765:

| Tab | What it's for |
|---|---|
| **Review** | TikTok-style feed of each day's clips: **A** approve, **D** discard (deletes it), ↑/↓ to move. Multi-part clips are one item with Part buttons. Past days and approved/discarded/posted filters at the top |
| **Clips** | every edited clip it made: watch it, approve, discard, post now, edit captions |
| **Fast clips** | the streamers' own Twitch/Kick clips, made vertical and posted with no other editing |
| **Follow** | paste a YouTube / Twitch / Kick link → Follow |
| **Queue & schedule** | what's being processed, the ramp-up step, what was (or would be) posted |
| **Accounts** | connect YouTube, TikTok, Instagram; switch between Preview and Live |
| **Logs** | what it's doing right now |

## How it works

```
follow list ─┬─ YouTube uploads (RSS, every few min)
             ├─ Twitch / Kick VODs (once the stream has ENDED)
             ├─ Twitch / Kick clips (most-viewed of the last 24 h)  ── fast path: vertical, caption, done
             └─ clip channels (their Shorts point at the hot moment of the original video)

edit path:  hot-spot map ── chat spikes, laugh/hype words, "clip that", loud reactions,
                            YouTube comments with timestamps ("12:34 💀")
            → Whisper transcript (whole video, or only the hot spots of a long VOD)
            → Claude picks moments (single or multi-part) + writes hook, titles, captions, hashtags
            → ffmpeg: 9:16, word-by-word highlighted captions, hook title, PART 1/2 badge,
              "part 2 on my page", progress bar
scheduler:  ramp 2/day → 5/day → 10/day → 20/day, only moving up while views per post hold up.
            Each slot posts the strongest clip waiting; part 2 follows part 1 after 20–45 min.
posting:    official APIs for YouTube, TikTok (drafts until TikTok approves direct posting)
            and Instagram Reels
learning:   pulls your posts' views → Claude writes "what's working" into learned_rules.md
            weekly, plus weekly research on top Shorts in the niche. Every new clip uses it.
```

A 40–80 hour VOD works: it downloads the **audio only**, finds the hot spots from chat
and loudness, transcribes only those, then downloads only the minutes of video it needs.

## Install (Windows)

1. Install **Python 3.11+** (tick "Add to PATH"), **ffmpeg** (`winget install ffmpeg`) and **Git**.
2. In a terminal:
   ```
   git clone https://github.com/mpm123/claude && cd claude
   git checkout claude/gta6-auto-clipper-as55qj
   python -m pip install -r requirements.txt
   ```
   **NVIDIA GPU** (much faster transcription; config.yaml `whisper.device: cuda`, model `large-v3`):
   `python -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"`. Without a GPU set
   `whisper.device: cpu` and `model: small`. Video encoding uses the GPU (NVENC) automatically
   when it works and falls back to the CPU otherwise.
3. Claude API key from console.anthropic.com: `setx ANTHROPIC_API_KEY "sk-ant-..."`, then open a new
   terminal. Without a key, Fast clips still work (captions fall back to the clip's title); VODs and
   uploads wait in the queue ("needs the Claude API key") and start once the key is set.
4. Check everything: `python -m clipper doctor`. It tests packages, ffmpeg, the Claude key, Whisper,
   YouTube/Twitch/Kick access and a real render, and prints the fix for anything that fails.
5. Try one link right away:
   `python -m clipper test https://www.youtube.com/watch?v=...` (or a Twitch VOD / Twitch clip link)
6. Start everything: `python -m clipper run`, then open **http://localhost:8765**.

**Review tab (the daily routine):** every clip the bot makes lands in **Review**, the first tab.
It's a TikTok-style feed of that day's clips: scroll through, watch, and press **Approve** (A) or
**Discard** (D). Discard deletes the clip. Only approved clips get auto-posted
(`posting.require_approval: true`), strongest first, following the ramp-up schedule. Multi-part clips
are reviewed as one item (tap Part 1 / Part 2). Pick another day at the top to catch up.

It starts in **Preview mode**: it follows, clips, and runs the posting schedule for real,
but uploads nothing. Review clips in the **Review** tab (only approved clips are ever posted;
turn that off in Accounts if you want it fully automatic), and when you like what you see,
connect accounts (Accounts tab) and switch to **Live**.

### Keep it running
- Windows: run `scripts\install_windows.ps1` in an **Administrator** PowerShell. It stops sleep
  and starts the clipper at logon, restarting it if it crashes.
- Phone alerts: install the **ntfy** app, subscribe to a long random topic, and put that name in
  `config.yaml` → `alerts.ntfy_topic`. You get alerts for crashes, failed uploads and account
  warnings, plus a daily summary.

## Connecting accounts (later)
The Accounts tab walks through each one:
- **YouTube**: Google Cloud project → YouTube Data API v3 → OAuth "Desktop app" client → paste the
  JSON → Connect. Uploads stay private until Google audits your app (form in the API docs), and the
  default quota is about 6 uploads a day. Ask Google for more once the account is growing.
- **TikTok**: developers.tiktok.com app with Content Posting API. Clips go to your TikTok drafts
  until TikTok approves your app for direct posting.
- **Instagram**: switch the account to Creator, make a Meta developer app with the Instagram product,
  paste the app id and secret, then sign in.

Posting through these official APIs is allowed, which is why accounts don't get flagged as
bots for using it. What gets accounts in trouble is reposting content without rights,
duplicate uploads and spam volume. The ramp-up and "post only the strongest" rules handle
the volume side.

## Rights
Only follow creators who allow clipping. Many run paid clip programs (Whop / Content Rewards,
Clipping.com, their own Discords) that pay per 1,000 views, which pays far more than Shorts
ad revenue, and joining one is your permission. Mark them "allowed" in the Follow tab;
setting `require_clipping_permission: true` makes the bot skip everyone else.
The Repost option only works for channels you mark as having given permission, and it
never touches watermarks.

## Paid clipping campaigns (the money route)
Creators pay clippers per 1,000 views through campaign platforms. **Content Rewards** is the
biggest (about $1 per 1K views is typical, 10% fee); **Vyro** is a good second. Joining a campaign
is also your permission to clip that creator. How it works:
1. Make your TikTok / Instagram / YouTube accounts, then connect and verify **the same accounts**
   on the campaign platform. Only posts from verified accounts get paid.
2. Join a campaign and read its brief: required hashtags/@mentions, disclosure (#ad), length, platforms.
3. In the dashboard **Follow** tab, open the creator's "paid campaign settings" and fill those in.
   From then on every clip of that creator automatically gets the tags, mentions and disclosure,
   respects the length limits, posts only to the allowed platforms, and gets burned-in captions if required.
4. When a campaign clip posts, you get an urgent phone alert "SUBMIT to … now" with the link.
   Submit it on the campaign page (fast: many campaigns want it within ~30 min), then click
   **Mark submitted** in the **Campaigns** tab. TikTok drafts have no link until you post them from
   the app; paste the link into the Campaigns tab afterwards.

Common rejections: reused/duplicate clips, footage the campaign didn't allow, missing disclosure,
wrong length, botted views. Views only count on **public** posts, so see the YouTube note above.
Notes and sources: `research/CAMPAIGNS.md`.

## Files
- `config.yaml`: settings (ramp, posting hours, clip lengths, signals, alerts)
- `format_rules.md`: your clip and caption rules; `learned_rules.md`: written by the bot
- `data/`: database, clips, logs, outbox (a copy of every posted clip and its captions)
- `secrets/`: account tokens (never commit this)

## Commands
`run` · `doctor` · `test <link>` · `follow <link>` · `status` · `research` · `learn` · `summary`
(`python -m clipper <command>`)
