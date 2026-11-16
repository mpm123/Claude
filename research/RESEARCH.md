# Research notes: clip channels and clipping format (Nov 16)

## How this was done, and its limits
- Done from a cloud session. **YouTube itself is blocked from that session's network**, so channel
  pages, subscriber counts and clip performance could not be checked directly. Web search gave
  thin results. Nothing below is a verified clip-channel list.
- The fix is built into the program: on your computer, run `python -m clipper discover`. It searches
  YouTube for "<creator> clips / shorts / funny moments" and lists the channels that come up most,
  with their channel IDs. Pick the real clip channels and paste them into `config.yaml` as
  `mode: signal`. It takes about two minutes.

## Creators: what was found
| Creator | Main channels (check the handles) | Clip program / permission | Clip channels |
|---|---|---|---|
| Vanoss Gaming | @VanossGaming | No public clip program found | run `discover` |
| H2O Delirious | @H2ODelirious | none found | run `discover` |
| Daithi De Nogla | @DaithiDeNogla | none found | run `discover` |
| I AM WILDCAT | @IAMWILDCAT | none found | run `discover` |
| Kai Cenat | @KaiCenat, Kai Cenat Live, Kaimind3 (vlog channel, Jan 2026) | none confirmed. Guides say to check his pinned posts/profiles | run `discover` |
| Lacy | Twitch: lacy (Streams Charts lists his top Twitch clips) | none found | run `discover` |
| Stable Ronaldo | unconfirmed YouTube handle | none found | run `discover` |
| Marlon | Twitch/Kick: marlon (Streams Charts clip page exists) | none found | run `discover` |
| Jynxzi | @Jynxzi. He grew through rage compilations on YouTube and short clips on TikTok | none found | run `discover` |

Vanoss-crew context: Vanoss videos are mainly fast "funny moments" montages from group sessions
(Nogla, Wildcat, Delirious, Terroriser, Mini Ladd, BasicallyIDoWrk, Moo and others). That suits
our format: each montage beat is already a self-contained moment.

**Permissions:** no creator on the list has a public "clip me" program that this research could
confirm. One guide puts it plainly: *unauthorized clipping is copyright infringement regardless
of whether you give credit*. Before relying on a creator, look at their YouTube About page,
pinned posts, Discord and X for clipping rules, or a program on Whop, Content Rewards or Clipping.com.
Then set `clipping_allowed: yes` in `config.yaml`. Setting `require_clipping_permission: true`
makes the program clip only confirmed creators.

## Clipping tutorials: rules pulled out
The search turned up mostly vendor blogs and guides (StreamYard, Eklipse, ClipSpeed, Ssemble,
vidIQ, ContentRewards, AutoClip) rather than the big "$30k/month" YouTube tutorials, which
couldn't be watched from here. The rules below are the overlap between those guides and
common short-form practice. They are already in `format_rules.md`.

- **Hook in 1–2 s.** Start at the setup or the reaction, never on dead air. On-screen hook text
  states the tension, not the punchline.
- **One moment per clip**, 20–60 s, and end right after the payoff. Shorter is fine.
- **Big centered captions**, 1–3 words at a time, white with a black outline, a little pop
  animation, the key line in caps.
- **Vertical 9:16.** Gameplay with a blurred fill, or facecam stacked over gameplay for streamers.
- **Speed matters most for streamer clips.** The first clippers to post a moment get most of the
  views, which is why clip channels are polled every 2–3 minutes.
- **Titles:** casual, lowercase is fine, use the creator's name, no clickbait phrases that read
  as AI.
- **Hashtags:** 3–5. One broad (#gta6 #gaming), one creator, one format (#shorts / #fyp).
- **Money:** Shorts ad revenue alone is usually small, and guides quote $100–500 a month for
  most creators. Official clip programs pay per view (one example: $1 per 1k views, capped at
  $500 a clip). Joining a creator's official program is the better route **and** gives you
  permission.
- **YouTube Partner Program:** needs 1k subs plus a Shorts-views threshold, and sources disagree
  on the current number. YouTube may refuse to monetize "reused content", which is another
  reason to do real edits (our own cut, captions and hook) rather than reuploads.

## Still to do (research phase)
1. Run `discover`, add 2–4 clip channels per streamer as `mode: signal`.
2. For each clip channel, note the length, first 2 s, caption font and placement, titles,
   hashtags and posting times of its 10 most-viewed Shorts. Update `format_rules.md`.
3. Watch 2–3 of the most-viewed "how I make money clipping" YouTube tutorials and add any rules
   missing above.

## Sources
- [FindClout: how to clip Kai Cenat](https://findclout.com/aura-farm/how-to-clip-kai-cenat)
- [Tubefilter: Kai Cenat channels / Kaimind3](https://www.tubefilter.com/2026/01/14/kai-cenat-streaming-update-clothing-brand-vivet/)
- [ClipSpeed: Kai Cenat GTA 6](https://clipspeed.ai/gta6/streamers/kai-cenat-gta-6.html), [Jynxzi GTA 6](https://clipspeed.ai/gta6/streamers/jynxzi-gta-6.html), [Adin/Neon/Marlon](https://www.clipspeed.ai/blog/clip-adin-ross-neon-marlon-streams.html)
- [Streams Charts: Lacy clips](https://streamscharts.com/channels/lacy/clips), [Marlon clips](https://streamscharts.com/channels/marlon/clips)
- [Beacons: Jynxzi bio](https://home.beacons.ai/blog/jynxzi-bio)
- [TV Tropes: The Vanoss Crew](https://tvtropes.org/pmwiki/pmwiki.php/LetsPlay/TheVanossCrew)
- [StreamYard: making money clipping](https://streamyard.com/blog/how-to-make-money-clipping-for-streamers), [Eklipse: how to become a clipper](https://blog.eklipse.gg/streaming-tips/beginner-guide/how-to-become-a-clipper.html), [Ssemble: clipping in 2026](https://www.ssemble.com/blog/how-to-make-money-clipping-2026), [vidIQ: Shorts monetization](https://vidiq.com/fr/blog/post/youtube-shorts-monetization/), [ContentRewards](https://contentrewards.com/blog/get-paid-to-clip-videos), [AutoClip monetization](https://autoclip.dev/blog/clip-monetization-guide-2026)
