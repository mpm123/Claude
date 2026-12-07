# Setting up the accounts

Do these in order. Stay in **Preview** until all three are connected and you've reviewed a few
days of clips. Everything below is done by you (sign-ups, passwords, verification codes, payouts);
the clipper only ever gets OAuth tokens through each platform's official sign-in.

Use the **same three accounts everywhere**: the ones you connect here are the ones you verify on
Content Rewards, because campaigns only pay for posts from verified accounts.

---

## 0. Claude API key (unblocks edited clips from VODs)
1. Sign in at **console.anthropic.com** (a separate account from claude.ai, with its own billing).
2. API keys → Create key → copy it.
3. In a **normal PowerShell window** (not here), run: `setx ANTHROPIC_API_KEY "sk-ant-..."`
4. Close and reopen any terminal, restart the clipper, run `python -m clipper doctor`: the ❌ turns ✅.
   Videos waiting in the queue start on their own within ~20 minutes.

## 1. YouTube (Shorts)
**Account**
1. Make a Google account for the clip page, then on YouTube: profile → *Create a channel*. A brand
   channel with its own name is best (e.g. "gta6 clips daily").
2. Verify the channel at youtube.com/verify (phone).

**Developer app** (lets the clipper upload through the official API)
1. console.cloud.google.com → new project (e.g. "auto-clipper").
2. APIs & Services → Library → **YouTube Data API v3** → Enable.
3. OAuth consent screen → **External** → app name, your email → add your Google account under
   **Test users** → save.
4. **Important:** on the same screen click **Publish app** (status "In production"). In "Testing", Google's
   sign-in expires every 7 days and uploads would stop. The app stays unverified, which is fine for
   your own use; you'll click through a "Google hasn't verified this app" warning once.
5. Credentials → Create credentials → OAuth client ID → **Desktop app** → Download JSON.
6. Dashboard → **Accounts** → paste the JSON → *Save client JSON* → **Connect YouTube** → a browser
   opens on this PC → pick the clip channel → allow.

**Limits to know**
- Uploads through an un-audited API app are forced **private**. Campaign views only count on public
  posts, so either flip each one to Public in YouTube Studio, or request the audit: search
  "YouTube API Services Audit and Quota Extension Form", describe the tool (uploads your own edited
  clips of creators who run clipping campaigns). Approval takes days to weeks.
- Default quota ≈ 6 uploads/day (the config already caps it there). Ask for more in the same form.

## 2. TikTok
**Account**
1. Sign up in the TikTok app with a new handle for the clip page. Fill in the name, picture and bio.
2. Use it normally for a day or two before posting (scroll, follow a few clip pages). Brand-new accounts
   that post instantly get less reach.

**Developer app**
1. developers.tiktok.com → log in → Manage apps → **Connect an app** (individual developer is fine).
2. Add products **Login Kit** and **Content Posting API**. Scopes: `user.info.basic`, `video.upload`,
   `video.list` (add `video.publish` later for direct posting).
3. Redirect URI: `https://localhost/callback`. *If the portal refuses a localhost address, stop there
   and tell Claude: the clipper's redirect setting can be changed to another address you control.*
4. While the app is in **Sandbox**, add your TikTok account as a target/test user.
5. Copy the **Client key** and **Client secret** → dashboard → Accounts → TikTok → *Save app keys* →
   *Open TikTok sign-in* → approve → the browser lands on a page that won't load → copy that whole
   address → paste it → **Connect**.

**How posting works:** clips go to your TikTok **drafts/inbox**. Open the app, tap the draft, post it.
That's also how you get the post link for the campaign submission. Direct posting needs TikTok to
audit the app (submit it for review in the portal once things are running).

## 3. Instagram (Reels)
**Account**
1. Create the Instagram account for the clip page.
2. Settings → *Account type and tools* → **Switch to professional account** → **Creator**
   (category: Video creator / Gaming video creator).

**Developer app**
1. developers.facebook.com → My Apps → **Create app** → choose the use case that includes
   **Instagram** (manage messaging & content / "Instagram API").
2. In the app: Instagram → **API setup with Instagram login**.
3. Under roles, add your Instagram account as an **Instagram tester**, then accept the invite in the
   Instagram app (Settings → Website permissions / Apps and websites → Tester invites).
4. Business login settings → OAuth redirect URI: `https://localhost/callback`.
5. Copy the **Instagram app ID** and **Instagram app secret** (the Instagram ones shown in that section,
   not the Facebook app ID at the top) → dashboard → Accounts → Instagram → *Save app keys* →
   *Open Instagram sign-in* → approve → paste the address it lands on → **Connect**.

Instagram posts publicly right away, so it's the first platform where views count.

## 4. Content Rewards (paid campaigns)
1. Go to **contentrewards.com** and sign up (it runs on a Whop account).
2. Connect and **verify** each of the three accounts above. Verification is usually done by putting a
   short code they give you into the account's bio, then clicking verify; remove it afterwards.
3. Set up payouts in Whop yourself (bank/PayPal details are entered by you only).
4. Browse campaigns: **IShowSpeed** was active; check **Kai Cenat** and **LACY**. Open a campaign and read
   the brief: allowed footage, required hashtags/@mentions, #ad, length, which platforms pay, deadline
   for submitting.
5. Join it, then in the dashboard **Follow** tab → that creator → **paid campaign settings**: copy the
   brief in (name, campaign link, $/1K, hashtags, mentions, disclosure, min/max seconds, platforms,
   captions required). A creator with campaign settings counts as "clipping allowed".
6. When a campaign clip posts you get an alert "SUBMIT to … now". Submit the link on the campaign page,
   then click **Mark submitted** in the Campaigns tab. For TikTok drafts: post it from the app first,
   paste the link into the Campaigns tab, then submit.

Don't buy views or use engagement groups; campaigns check for botted views and claw payouts back.

## 5. Before switching to Live
- [ ] `python -m clipper doctor` all ✅
- [ ] All three accounts connected (Accounts tab shows "connected")
- [ ] ntfy app installed, a long random topic subscribed and set in `config.yaml` → `alerts.ntfy_topic`
- [ ] Decide on `require_clipping_permission: true` (hard rule: only creators who allow clipping;
      creators with campaign settings or marked "allowed" count)
- [ ] `scripts\install_windows.ps1` run in an Administrator PowerShell (auto-start, no sleep)
- [ ] A few days of Review done in Preview, and you like what it picks
- [ ] Accounts tab → Posting mode **Live** → Save
