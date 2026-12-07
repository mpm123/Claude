"""Local dashboard: http://localhost:8765 (only reachable from this computer)."""
from __future__ import annotations

import html
import json
import logging
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import campaigns, scheduler, sources
from .db import DB
from .posters import all_posters, app_secret, set_app_secrets

log = logging.getLogger("web")
TOKEN = secrets.token_urlsafe(16)
E = html.escape

CSS = """
:root{--bg:#0f1115;--card:#181b22;--line:#2a2f3a;--text:#e8eaf0;--mute:#8b93a7;--acc:#ffd400;--ok:#3ecf8e;--bad:#ff5c5c}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--text)}
a{color:var(--acc)}header{display:flex;gap:18px;align-items:center;padding:12px 20px;border-bottom:1px solid var(--line);flex-wrap:wrap}
header b{font-size:16px;margin-right:10px}nav a{color:var(--mute);text-decoration:none;padding:6px 10px;border-radius:6px}
nav a.on{color:#000;background:var(--acc)}main{padding:18px 20px;max-width:1400px}
.pill{display:inline-block;padding:2px 8px;border-radius:99px;background:var(--line);color:var(--mute);font-size:12px;margin-right:4px}
.pill.ok{background:#173d2c;color:var(--ok)}.pill.bad{background:#3d1717;color:var(--bad)}.pill.acc{background:#3d3517;color:var(--acc)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px}
video{width:100%;aspect-ratio:9/16;background:#000;border-radius:8px}
.t{font-weight:600;margin:8px 0 4px}.m{color:var(--mute);font-size:12px}
button,.btn{background:var(--line);color:var(--text);border:0;border-radius:6px;padding:6px 10px;cursor:pointer;font:inherit}
button.p{background:var(--acc);color:#000;font-weight:600}button.x{background:#3d1717;color:var(--bad)}
input,select,textarea{background:#0b0d11;color:var(--text);border:1px solid var(--line);border-radius:6px;padding:7px;font:inherit;width:100%}
form.inline{display:inline}table{width:100%;border-collapse:collapse}td,th{padding:8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:end}.row>*{flex:1;min-width:140px}
pre{background:#0b0d11;padding:12px;border-radius:8px;overflow:auto;max-height:70vh;font-size:12px}
.filters a{margin-right:10px}h2{margin:6px 0 14px}.box{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin-bottom:16px}
"""

TABS = [("review", "Review"), ("clips", "Clips"), ("fast", "Fast clips"), ("follow", "Follow"), ("campaigns", "Campaigns"), ("queue", "Queue & schedule"),
        ("accounts", "Accounts"), ("logs", "Logs")]


def page(tab: str, body: str, st: dict) -> str:
    def label(k, v):
        n = st.get("to_review") if k == "review" else 0
        return f"{v} ({n})" if n else v
    nav = "".join(f'<a class="{"on" if k == tab else ""}" href="/{k}">{label(k, v)}</a>' for k, v in TABS)
    mode = (f'<span class="pill {"ok" if st["mode"] == "live" else "acc"}">{st["mode"].upper()}</span>'
            f'<span class="pill">{st["posted_today"]}/{st["per_day"]} today</span>'
            f'<span class="pill">{E(st["why"])}</span>')
    return (f"<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,"
            f"initial-scale=1'><title>Auto-Clipper</title><style>{CSS}</style></head><body><header>"
            f"<b>🎬 Auto-Clipper</b><nav>{nav}</nav><span>{mode}</span></header><main>{body}</main></body></html>")


def form(action: str, inner: str, cls: str = "inline") -> str:
    return f'<form class="{cls}" method=post action="{action}"><input type=hidden name=t value="{TOKEN}">{inner}</form>'


# ------------------------------------------------------------------ review
REVIEW_CSS = """
.rv-top{display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
.rv-days a{margin-right:8px;font-size:13px;text-decoration:none;color:var(--mute)}.rv-days a.on{color:var(--acc);font-weight:700}
.feed{height:calc(100vh - 150px);overflow-y:scroll;scroll-snap-type:y mandatory;border-radius:12px;background:#000}
.item{height:100%;scroll-snap-align:start;display:flex;gap:22px;justify-content:center;align-items:center;padding:14px}
.item video{height:100%;width:auto;max-width:56vh;aspect-ratio:9/16;border-radius:12px;background:#111}
.side{width:340px;max-height:100%;overflow:auto;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px}
.side .t{font-size:16px}.big{display:flex;gap:10px;margin:12px 0}.big button{flex:1;padding:12px;font-size:15px}
.item.done video{opacity:.45}.parts button.on{background:var(--acc);color:#000}
.cap{white-space:pre-wrap;background:#0b0d11;border-radius:6px;padding:6px;margin-top:4px;font-size:12px}
kbd{background:var(--line);border-radius:4px;padding:1px 6px;font-size:12px}
@media (max-width:760px){.item{flex-direction:column;gap:10px}.item video{height:60%;max-width:100%}.side{width:100%}}
"""
REVIEW_JS = """
const feed=document.querySelector('.feed');let unmuted=false;
const items=[...document.querySelectorAll('.item')];
function cur(){const top=feed.scrollTop;return items.reduce((b,it)=>Math.abs(it.offsetTop-feed.offsetTop-top)<Math.abs(b.offsetTop-feed.offsetTop-top)?it:b,items[0]);}
const io=new IntersectionObserver(es=>es.forEach(e=>{const v=e.target.querySelector('video');
  if(e.isIntersecting){v.muted=!unmuted;v.play().catch(()=>{});}else{v.pause();}}),{root:feed,threshold:.6});
items.forEach(it=>io.observe(it));
function go(d){const i=items.indexOf(cur())+d;if(items[i])feed.scrollTo({top:items[i].offsetTop-feed.offsetTop,behavior:'smooth'});}
function showPart(btn,id){const it=btn.closest('.item'),v=it.querySelector('video');v.src='/media/'+id;v.poster='/thumb/'+id;
  it.querySelectorAll('.parts button').forEach(b=>b.classList.toggle('on',b===btn));v.play().catch(()=>{});}
function release(it){const v=it.querySelector('video');v.pause();v.removeAttribute('src');v.load();}
async function act(it,a){if(!it||it.dataset.locked)return;
  if(a==='discard')release(it);  // Windows can't delete a file the browser is still streaming
  const r=await fetch('/clip/'+it.dataset.id+'/'+a,{method:'POST',headers:{'X-Fetch':'1','Content-Type':'application/x-www-form-urlencoded'},body:'t='+TOKEN});
  if(!r.ok){alert('failed: '+await r.text());return;}
  const st=it.querySelector('.st');st.textContent=a==='approve'?'approved':'discarded';st.className='pill st '+(a==='approve'?'ok':'bad');
  it.classList.add('done');if(a==='discard'){it.dataset.locked=1;it.querySelectorAll('.big button,.parts button').forEach(b=>b.disabled=true);}
  const n=document.getElementById('left');if(n&&it.dataset.wasPending){n.textContent=Math.max(0,+n.textContent-1);delete it.dataset.wasPending;}
  go(1);}
document.addEventListener('keydown',e=>{if(e.target.matches('input,textarea'))return;const k=e.key.toLowerCase();
  if(k==='a'){act(cur(),'approve');}else if(k==='d'){act(cur(),'discard');}
  else if(k==='arrowdown'||k==='j'){e.preventDefault();go(1);}else if(k==='arrowup'||k==='k'){e.preventDefault();go(-1);}
  else if(k===' '){e.preventDefault();const v=cur().querySelector('video');v.paused?v.play():v.pause();}
  else if(k==='m'){unmuted=!unmuted;cur().querySelector('video').muted=!unmuted;}});
feed.addEventListener('click',e=>{if(e.target.tagName==='VIDEO'){unmuted=true;e.target.muted=false;}});
feed.focus();
"""
REVIEW_FILTERS = {"pending": ("ready",), "approved": ("approved",), "discarded": ("rejected",),
                  "posted": ("posted", "previewed"), "all": None}


def _local_day(cfg, iso: str) -> str:
    from datetime import datetime
    return datetime.fromisoformat(iso).astimezone(cfg.tz).date().isoformat()


def tab_review(cfg, db, q) -> str:
    from datetime import datetime, timedelta, timezone
    since = (datetime.now(timezone.utc) - timedelta(days=21)).isoformat(timespec="seconds")
    groups = db.q("SELECT * FROM clips WHERE part=1 AND created_at>=? ORDER BY created_at", since)
    by_day: dict[str, list] = {}
    for c in groups:
        by_day.setdefault(_local_day(cfg, c["created_at"]), []).append(c)
    today = cfg.now().date().isoformat()
    pending_days = [d for d, cs in by_day.items() if any(c["status"] == "ready" for c in cs)]
    day = q.get("d", [None])[0] or (today if today in by_day else (pending_days[0] if pending_days else today))
    flt = q.get("s", ["pending"])[0]
    flt = flt if flt in REVIEW_FILTERS else "pending"

    days_html = "".join(
        f'<a class="{"on" if d == day else ""}" href="/review?d={d}&s={E(flt)}">'
        f'{datetime.fromisoformat(d).strftime("%a %b %d")}'
        f'{" (" + str(sum(c["status"] == "ready" for c in by_day[d])) + ")" if any(c["status"] == "ready" for c in by_day[d]) else ""}</a>'
        for d in sorted(set(by_day) | {today}, reverse=True)[:14])
    rows = by_day.get(day, [])
    counts = {k: sum(1 for c in rows if v is None or c["status"] in v) for k, v in REVIEW_FILTERS.items()}
    filt = " ".join(f'<a href="/review?d={day}&s={k}" style="{"font-weight:700;color:var(--acc)" if k == flt else ""}">'
                    f'{k} {counts[k]}</a>' for k in REVIEW_FILTERS)
    want = REVIEW_FILTERS[flt]
    rows = [c for c in rows if want is None or c["status"] in want]
    rows.sort(key=lambda c: -(c["score"] or 0))  # strongest first

    items = []
    for c in rows:
        parts = db.q("SELECT id, part, status FROM clips WHERE group_id=? ORDER BY part", c["group_id"])
        f = db.follow(c["follow_id"]) if c["follow_id"] else None
        camp = campaigns.rules(f)
        st = {"ready": "pending", "rejected": "discarded", "previewed": "posted (preview)"}.get(c["status"], c["status"])
        st_cls = {"approved": "ok", "posted": "ok", "rejected": "bad", "failed": "bad"}.get(c["status"], "acc")
        part_btns = ("<div class=parts style='margin:8px 0'>" + " ".join(
            f'<button class="{"on" if p["part"] == 1 else ""}" onclick="showPart(this,{p["id"]})">Part {p["part"]}</button>'
            for p in parts) + "</div>") if len(parts) > 1 else ""
        locked = c["status"] in ("rejected", "posted", "previewed", "expired")
        src = "" if c["status"] == "rejected" else f'src="/media/{c["id"]}" poster="/thumb/{c["id"]}"'
        tags = " ".join(json.loads(c["hashtags"] or "[]"))
        pills = ('<span class="pill acc">GTA 6</span>' if c["is_gta6"] else "") + (
            f'<span class="pill ok">💰 {E(camp["name"])}</span>' if camp else "")
        items.append(
            f'<div class="item{" done" if locked else ""}" data-id="{c["id"]}"'
            f'{" data-locked=1" if locked else ""}{" data-was-pending=1" if c["status"] == "ready" else ""}>'
            f'<video {src} loop playsinline preload=metadata controls></video>'
            f'<div class=side><div class=t>{E(c["yt_title"] or "")}</div>'
            f'<div class=m>{E(c["creator"])} · {c["mode"]} · score {c["score"]} · heat {c["heat"]} · '
            f'{c["end"] - c["start"]:.0f}s{" × " + str(len(parts)) + " parts" if len(parts) > 1 else ""}</div>'
            f'<div style="margin:6px 0"><span class="pill st {st_cls}">{st}</span>{pills}</div>'
            f'{part_btns}<div class=big><button class=p onclick="act(this.closest(\'.item\'),\'approve\')" '
            f'{"disabled" if locked else ""}>Approve <kbd>A</kbd></button>'
            f'<button class=x onclick="act(this.closest(\'.item\'),\'discard\')" {"disabled" if locked else ""}>'
            f'Discard <kbd>D</kbd></button></div>'
            f'<div class=m>{E(c["why"] or "")}</div>'
            f'<div class=m style="margin-top:6px">TikTok</div><div class=cap>{E(c["tiktok_caption"] or "")}</div>'
            f'<div class=m style="margin-top:6px">Instagram</div><div class=cap>{E(c["ig_caption"] or "")}</div>'
            f'<div class=m style="margin-top:6px">{E(tags)}</div>'
            f'<div class=m style="margin-top:6px"><a href="{E(c["source_url"] or "#")}" target=_blank>original ↗</a> · '
            f'<a href="/{"fast" if c["mode"] != "edit" else "clips"}?s=all">edit captions</a></div></div></div>')
    appr = cfg["posting"].get("require_approval", True)
    note = "Only clips you approve get posted." if appr else ""
    warn = "" if appr else (
        "<div class=box style='border-color:var(--bad)'>⚠️ Approval is <b>off</b>: clips you haven't reviewed can "
        "still auto-post. " + form("/approval", "<input type=hidden name=on value=1>"
                                   "<button class=p>Only post clips I approve</button>") + "</div>")
    head = (f"<style>{REVIEW_CSS}</style>{warn}<div class=rv-top><h2 style='margin:0'>Review</h2>"
            f"<span class=m><b id=left>{counts['pending']}</b> to review · {filt}</span>"
            f"<span class=m><kbd>A</kbd> approve · <kbd>D</kbd> discard (deletes it) · <kbd>↑</kbd><kbd>↓</kbd> move · "
            f"<kbd>space</kbd> pause · <kbd>M</kbd> sound · {note}</span></div><div class=rv-days>{days_html}</div>")
    if not items:
        empty = {"pending": "Nothing left to review for this day. 🎉", "all": "No clips this day."}.get(
            flt, f"No {flt} clips this day.")
        return head + f"<div class=box style='margin-top:12px'>{empty}</div>"
    return (head + f"<div class=feed tabindex=0>{''.join(items)}</div>"
            f"<script>const TOKEN={json.dumps(TOKEN)};{REVIEW_JS}</script>")


def to_review_count(db) -> int:
    return db.one("SELECT COUNT(DISTINCT group_id) n FROM clips WHERE status='ready'")["n"]


def discard_group(db, cid: int) -> None:
    """Discard = delete the clip files (every part) and mark them rejected; the row stays so
    the same moment isn't clipped again and the day's history still shows it."""
    paths = []
    for c in db.q("SELECT * FROM clips WHERE group_id=(SELECT group_id FROM clips WHERE id=?)", cid):
        if c["status"] in ("posted",):
            continue
        db.x("UPDATE clips SET status='rejected' WHERE id=?", c["id"])
        for p in (c["file"], c["thumb"]):
            if p:
                paths += [str(Path(p)), str(Path(p).with_suffix(".ass"))]
    _delete(db, paths)


def _delete(db, paths: list[str]) -> None:
    """Delete files; on Windows one can still be open (a video still streaming), so retry
    briefly and leave the rest for retry_deletes() on a later loop."""
    left = []
    for p in paths:
        for _ in range(6):
            try:
                Path(p).unlink(missing_ok=True)
                break
            except PermissionError:
                time.sleep(0.25)
        else:
            left.append(p)
    if left:
        db.kv_set("pending_deletes", sorted(set(db.kv_get("pending_deletes", []) + left)))


def retry_deletes(db) -> None:
    left = db.kv_get("pending_deletes", [])
    if left:
        db.kv_set("pending_deletes", [])
        _delete(db, left)


# ------------------------------------------------------------------ tabs
def clip_cards(db, where: str, args=()) -> str:
    rows = db.q(f"SELECT * FROM clips WHERE {where} ORDER BY created_at DESC LIMIT 120", *args)
    if not rows:
        return "<p class=m>No clips here yet. Follow some channels and give it a few minutes.</p>"
    cards = []
    for c in rows:
        tags = " ".join(json.loads(c["hashtags"] or "[]"))
        part = f'<span class="pill acc">part {c["part"]}/{c["parts"]}</span>' if c["parts"] > 1 else ""
        gta = '<span class="pill acc">GTA 6</span>' if c["is_gta6"] else ""
        st_cls = {"posted": "ok", "approved": "ok", "rejected": "bad", "failed": "bad"}.get(c["status"], "")
        btns = ""
        if c["status"] in ("ready", "approved", "previewed", "failed"):
            btns += form(f"/clip/{c['id']}/approve", "<button class=p>Approve</button>") if c["status"] != "approved" else ""
            btns += " " + form(f"/clip/{c['id']}/post", "<button>Post now</button>")
            btns += " " + form(f"/clip/{c['id']}/discard", "<button class=x>Discard</button>")
        edit = form(f"/clip/{c['id']}/edit",
                    f"<label class=m>YouTube title</label><input name=yt_title value=\"{E(c['yt_title'] or '')}\">"
                    f"<label class=m>TikTok caption</label><textarea name=tiktok_caption rows=2>{E(c['tiktok_caption'] or '')}</textarea>"
                    f"<label class=m>Instagram caption</label><textarea name=ig_caption rows=2>{E(c['ig_caption'] or '')}</textarea>"
                    f"<button>Save</button>", cls="")
        cards.append(
            f'<div class=card><video controls preload=none poster="/thumb/{c["id"]}" src="/media/{c["id"]}"></video>'
            f'<div class=t>{E(c["yt_title"] or "")}</div>'
            f'<div class=m>{E(c["creator"])} · {c["mode"]} · score {c["score"]} · heat {c["heat"]} · '
            f'{c["end"] - c["start"]:.0f}s</div>'
            f'<div style="margin:6px 0"><span class="pill {st_cls}">{c["status"]}</span>{part}{gta}</div>'
            f'<div class=m>{E(c["why"] or "")}</div><div class=m>{E(tags)}</div>'
            f'<div class=m><a href="{E(c["source_url"] or "#")}" target=_blank>original ↗</a></div>'
            f'<div style="margin-top:8px">{btns}</div>'
            f'<details style="margin-top:6px"><summary class=m>edit captions</summary>{edit}</details></div>')
    return f"<div class=grid>{''.join(cards)}</div>"


def tab_clips(db, q, fast=False) -> str:
    status = q.get("s", ["waiting"])[0]
    groups = {"waiting": "status IN ('ready','approved')", "posted": "status IN ('posted','previewed')",
              "rejected": "status IN ('rejected','expired','failed')", "all": "1=1"}
    mode = "mode IN ('fast','repost')" if fast else "mode='edit'"
    flt = " ".join(f'<a href="?s={k}" style="{"font-weight:700" if k == status else ""}">{k}</a>' for k in groups)
    title = "Fast clips: Twitch/Kick clips and reposts, no editing" if fast else "Edited clips"
    return f"<h2>{title}</h2><div class=filters>{flt}</div><br>" + clip_cards(db, f"{mode} AND {groups.get(status, '1=1')}")


def tab_follow(db) -> str:
    rows = db.q("SELECT * FROM follows ORDER BY active DESC, priority, name")
    creators = [r for r in rows if r["kind"] == "creator"]
    opts = "".join(f'<option value="{r["id"]}">{E(r["name"])}</option>' for r in creators)
    add = form("/follow", f"""
      <div class=row><div><label class=m>Channel link (YouTube, Twitch or Kick)</label>
        <input name=url placeholder="https://www.twitch.tv/kaicenat" required></div>
      <div><label class=m>Name (optional)</label><input name=name></div>
      <div><label class=m>What to do</label><select name=kind>
        <option value=creator>Creator: cut our own clips + grab their Twitch/Kick clips</option>
        <option value=fast>Creator: only grab their Twitch/Kick clips (no editing)</option>
        <option value=clipper>Clip channel: use its Shorts as pointers to hot moments</option>
        <option value=repost>Repost channel: post its videos as-is (only if you have permission)</option>
      </select></div>
      <div><label class=m>Clip channel is for…</label><select name=creator_follow_id><option value="">—</option>{opts}</select></div>
      <div style="max-width:110px"><label class=m>Priority</label><select name=priority><option>1</option><option selected>2</option><option>3</option></select></div>
      <div style="max-width:120px"><label class=m>Check every (min)</label><input name=poll value=8></div>
      <div style="max-width:160px"><label class=m><input type=checkbox name=allowed style="width:auto"> clipping/repost allowed</label></div>
      <div style="max-width:120px"><button class=p>Follow</button></div></div>""", cls="")
    trs = []
    for r in rows:
        badge = '<span class="pill bad">LIVE</span>' if r["live_now"] else ""
        what = {"creator": ("auto-edit " if r["auto_edit"] else "") + ("+ fast clips" if r["fast_clips"] and r["platform"] != "youtube" else ""),
                "clipper": "pointer", "repost": "repost"}[r["kind"]]
        perm = '<span class="pill ok">allowed</span>' if r["clipping_allowed"] else '<span class="pill">not confirmed</span>'
        acts = (form(f"/follow/{r['id']}/toggle", f"<button>{'Pause' if r['active'] else 'Resume'}</button>") + " " +
                form(f"/follow/{r['id']}/allow", "<button>Toggle allowed</button>") + " " +
                form(f"/follow/{r['id']}/delete", "<button class=x>Unfollow</button>"))
        camp = campaigns.rules(r)
        cv = camp or campaigns.DEFAULT
        def chk(p):
            return "checked" if p in cv["platforms"] else ""
        camp_form = form(f"/follow/{r['id']}/campaign", f"""
            <div class=row><div><label class=m>Campaign name (blank = none)</label><input name=name value="{E(cv['name'])}"></div>
            <div><label class=m>Campaign page link</label><input name=url value="{E(cv['url'])}"></div>
            <div style="max-width:90px"><label class=m>$/1k views</label><input name=cpm value="{E(str(cv['cpm']))}"></div></div>
            <div class=row><div><label class=m>Required hashtags</label><input name=hashtags value="{E(cv['hashtags'])}" placeholder="#kaicenat #ad"></div>
            <div><label class=m>Required @mentions</label><input name=mentions value="{E(cv['mentions'])}"></div>
            <div><label class=m>Disclosure text</label><input name=disclosure value="{E(cv['disclosure'])}" placeholder="#ad"></div></div>
            <div class=row><div style="max-width:110px"><label class=m>Min sec</label><input name=min_seconds value="{E(str(cv['min_seconds']))}"></div>
            <div style="max-width:110px"><label class=m>Max sec</label><input name=max_seconds value="{E(str(cv['max_seconds']))}"></div>
            <div style="max-width:150px"><label class=m>Submit within (min)</label><input name=submit_minutes value="{cv['submit_minutes']}"></div>
            <div><label class=m>Pays for</label><br>
              <label><input type=checkbox name=p_youtube style="width:auto" {chk('youtube')}> YouTube</label>
              <label><input type=checkbox name=p_tiktok style="width:auto" {chk('tiktok')}> TikTok</label>
              <label><input type=checkbox name=p_instagram style="width:auto" {chk('instagram')}> Instagram</label></div>
            <div><label><input type=checkbox name=captions_required style="width:auto" {'checked' if cv['captions_required'] else ''}>
              always burn in captions (counts as an edit)</label></div>
            <div style="max-width:110px"><button class=p>Save</button></div></div>""", cls="")
        camp_cell = (f'<span class="pill ok">💰 {E(camp["name"])}{" · $" + E(str(camp["cpm"])) + "/1k" if camp["cpm"] else ""}</span>'
                     if camp else "")
        vids = db.one("SELECT COUNT(*) n FROM videos WHERE follow_id=? AND status='done'", r["id"])["n"]
        trs.append(f"<tr style='opacity:{1 if r['active'] else .45}'><td><b>{E(r['name'])}</b> {badge}<br>"
                   f"<a class=m href='{E(r['url'])}' target=_blank>{E(r['url'])}</a></td><td>{r['platform']}</td>"
                   f"<td>{E(what)}</td><td>P{r['priority']}</td><td>{perm} {camp_cell}</td><td class=m>{vids} done<br>"
                   f"polled {E((r['last_poll'] or 'never')[:16])}</td><td>{acts}</td></tr>"
                   f"<tr><td colspan=7 style='border-top:0;padding-top:0'><details><summary class=m>paid campaign settings</summary>"
                   f"{camp_form}</details></td></tr>")
    return (f"<h2>Follow</h2><div class=box>{add}</div><p class=m>Permission: only follow creators who allow "
            f"clipping (many run clip programs on Whop / Content Rewards that also pay per view). Repost "
            f"channels are only polled when marked allowed.</p>"
            f"<table><tr><th>Channel</th><th>Site</th><th>Doing</th><th>Pri</th><th>Permission</th><th>Stats</th>"
            f"<th></th></tr>{''.join(trs)}</table>")


def tab_campaigns(cfg, db) -> str:
    from datetime import datetime, timezone
    camps = [(f, campaigns.rules(f)) for f in db.q("SELECT * FROM follows WHERE active=1")]
    camps = [(f, c) for f, c in camps if c]
    rows = db.q("SELECT p.*, c.yt_title, c.follow_id FROM posts p JOIN clips c ON c.id=p.clip_id "
                "WHERE p.status='ok' AND p.platform IN ('youtube','tiktok','instagram') ORDER BY p.id DESC LIMIT 200")
    now = datetime.now(timezone.utc)
    todo, done = [], []
    for p in rows:
        f = db.follow(p["follow_id"]) if p["follow_id"] else None
        camp = campaigns.rules(f)
        if not camp:
            continue
        age = int((now - datetime.fromisoformat(p["created_at"])).total_seconds() // 60)
        late = age > int(camp.get("submit_minutes", 30))
        link = (f"<a href='{E(p['url'])}' target=_blank>{E(p['url'])}</a>" if p["url"] else
                form(f"/post/{p['id']}/url", "<input name=url placeholder='paste the post link after posting from your phone'>"
                     "<button>Save link</button>", cls=""))
        tr = (f"<tr><td>{E(camp['name'])}</td><td>{p['platform']}</td><td>{E(p['yt_title'] or '')}</td><td>{link}</td>"
              f"<td><span class='pill {'bad' if late and not p['submitted'] else 'acc'}'>{age} min ago</span></td><td>"
              + (form(f"/post/{p['id']}/submitted", "<button class=p>Mark submitted</button>") if not p["submitted"]
                 else "<span class='pill ok'>submitted</span>") + "</td></tr>")
        (done if p["submitted"] else todo).append(tr)
    head = "<tr><th>Campaign</th><th>Where</th><th>Clip</th><th>Post link</th><th>Posted</th><th></th></tr>"
    lst = "".join(f"<li><b>{E(c['name'])}</b> → {E(f['name'])} · ${E(str(c['cpm']) or '?')}/1k · "
                  f"pays for {', '.join(c['platforms'])} · <a href='{E(c['url'])}' target=_blank>campaign page</a></li>"
                  for f, c in camps) or "<li class=m>No campaigns yet. Add one under Follow → paid campaign settings.</li>"
    return (f"<h2>Paid campaigns</h2><div class=box><ul>{lst}</ul><p class=m>Campaigns only pay for posts from accounts "
            f"you connected/verified on the campaign platform, and you submit each post link there quickly. "
            f"You get a phone alert after every campaign post.</p></div>"
            f"<h2>To submit</h2><table>{head}{''.join(todo) or '<tr><td colspan=6 class=m>nothing waiting</td></tr>'}</table>"
            f"<h2 style='margin-top:24px'>Submitted</h2><table>{head}{''.join(done[:50])}</table>")


def tab_queue(cfg, db) -> str:
    st = scheduler.status(cfg, db)
    vids = db.q("SELECT * FROM videos WHERE status NOT IN ('skipped') ORDER BY updated_at DESC LIMIT 60")
    trs = "".join(f"<tr><td>{E(v['creator'])}</td><td>{E((v['title'] or v['url'])[:80])}</td><td>{v['platform']}</td>"
                  f"<td><span class=pill>{v['status']}</span></td><td class=m>{E(v['note'] or '')}</td>"
                  f"<td class=m>{E(v['updated_at'][:16])}</td></tr>" for v in vids)
    posts = db.q("SELECT p.*, c.yt_title, c.creator FROM posts p JOIN clips c ON c.id=p.clip_id "
                 "ORDER BY p.id DESC LIMIT 40")
    prs = "".join(f"<tr><td class=m>{E(p['created_at'][:16])}</td><td>{p['platform']}</td><td>"
                  f"<span class='pill {'ok' if p['status'] == 'ok' else 'bad'}'>{p['status']}</span></td>"
                  f"<td>{E(p['yt_title'] or '')}</td><td class=m>{E((p['error'] or p['external_id'] or '')[:120])}</td></tr>"
                  for p in posts)
    ramp = " → ".join(f"{s['per_day']}/day" + (f" ({s['days']}d)" if s.get("days") else "") for s in cfg["posting"]["ramp"])
    return (f"<h2>Schedule</h2><div class=box>Mode <b>{st['mode']}</b> · ramp step {st['step']} "
            f"(<b>{st['per_day']}/day</b>) {E(st['ramp_note'])}<br>Ramp: {ramp}<br>Posted today: "
            f"{st['posted_today']} · {E(st['why'])}<br><span class=m>In preview mode the schedule runs for real "
            f"but nothing is uploaded, so you can see the pace and which clips it would pick.</span></div>"
            f"<h2>Recent posts</h2><table><tr><th>When (UTC)</th><th>Where</th><th></th><th>Clip</th><th></th></tr>{prs}</table>"
            f"<h2 style='margin-top:24px'>Videos</h2><table><tr><th>Creator</th><th>Video</th><th>Site</th>"
            f"<th>Status</th><th>Note</th><th>Updated</th></tr>{trs}</table>")


def tab_accounts(cfg, db) -> str:
    mode = cfg["posting"].get("mode", "preview")
    appr = cfg["posting"].get("require_approval", True)
    top = form("/settings", f"""<div class=row>
        <div><label class=m>Posting mode</label><select name=mode>
          <option value=preview {'selected' if mode == 'preview' else ''}>Preview: make clips + schedule, post nothing</option>
          <option value=live {'selected' if mode == 'live' else ''}>Live: post to connected accounts</option></select></div>
        <div><label class=m>Approval</label><select name=approval>
          <option value=0 {'selected' if not appr else ''}>Auto-post the best clips</option>
          <option value=1 {'selected' if appr else ''}>Only post clips I approve</option></select></div>
        <div style="max-width:120px"><button class=p>Save</button></div></div>""", cls="")
    con = {p.name: p.connected(cfg) for p in all_posters()}
    def pill(n):
        return '<span class="pill ok">connected</span>' if con[n] else '<span class="pill">not connected</span>'
    yt_secret = cfg.secret(cfg["posting"]["youtube"]["client_secret_file"]).exists()
    yt = (f"<div class=box><h3>YouTube {pill('youtube')}</h3><ol class=m>"
          "<li>console.cloud.google.com → new project → enable <b>YouTube Data API v3</b>.</li>"
          "<li>OAuth consent screen → External → add your Google account as a test user.</li>"
          "<li>Credentials → Create OAuth client ID → <b>Desktop app</b> → download the JSON and paste it below.</li>"
          "<li>Click Connect: a browser window opens on this PC, sign in as the channel.</li></ol>"
          + form("/accounts/youtube/secret", "<textarea name=json rows=3 placeholder='paste client secret JSON'></textarea>"
                 "<button>Save client JSON</button>", cls="")
          + ("<br>" + form("/accounts/youtube/connect", "<button class=p>Connect YouTube</button>") if yt_secret else "")
          + "<p class=m>Until Google audits the app, API uploads are private; flip them public in YouTube Studio.</p></div>")
    def oauth_box(name, label, key_names, steps, auth_path):
        have = all(app_secret(k) for k in key_names)
        keys = form(f"/accounts/{name}/keys", "".join(
            f"<label class=m>{k}</label><input name={k} placeholder='{'saved' if app_secret(k) else ''}'>" for k in key_names)
            + "<button>Save app keys</button>", cls="")
        step2 = ""
        if have:
            step2 = (f"<p>1. <a href='{auth_path}' target=_blank class=btn>Open {label} sign-in ↗</a> "
                     f"2. After approving, the browser goes to a page that won't load; copy that whole address and paste it here:</p>"
                     + form(f"/accounts/{name}/code", "<input name=code placeholder='https://localhost/callback?code=...'>"
                            "<button class=p>Connect</button>", cls=""))
        return f"<div class=box><h3>{label} {pill(name)}</h3><ol class=m>{steps}</ol>{keys}{step2}</div>"
    tt = oauth_box("tiktok", "TikTok", ["TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET"],
                   "<li>developers.tiktok.com → create an app → add <b>Login Kit</b> and <b>Content Posting API</b>.</li>"
                   f"<li>Redirect URI: <code>{E(cfg['posting']['tiktok']['redirect_uri'])}</code></li>"
                   "<li>Paste the client key/secret below, then sign in.</li>"
                   "<li>Draft mode sends clips to your TikTok inbox until TikTok approves direct posting.</li>",
                   "/accounts/tiktok/auth")
    ig = oauth_box("instagram", "Instagram", ["INSTAGRAM_APP_ID", "INSTAGRAM_APP_SECRET"],
                   "<li>In the Instagram app: switch the account to <b>Creator</b> (Settings → Account type).</li>"
                   "<li>developers.facebook.com → create app → add the <b>Instagram</b> product "
                   "(API setup with Instagram login) → add your account as a tester.</li>"
                   f"<li>Redirect URI: <code>{E(cfg['posting']['instagram']['redirect_uri'])}</code></li>"
                   "<li>Paste the Instagram app id/secret below, then sign in.</li>", "/accounts/instagram/auth")
    return f"<h2>Accounts & posting</h2><div class=box>{top}</div>{yt}{tt}{ig}"


def tab_logs(cfg) -> str:
    p = cfg.work_dir / "logs" / "clipper.log"
    text = p.read_text(encoding="utf-8", errors="ignore")[-60000:] if p.exists() else "(no log yet)"
    lines = text.splitlines()[-400:]
    return f"<h2>Logs</h2><pre>{E(chr(10).join(reversed(lines)))}</pre>"


# ------------------------------------------------------------------ server
def make_handler(cfg):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def handle(self):
            try:
                super().handle()
            except ConnectionError:  # browser dropped the connection (skipped video etc.)
                pass

        def _send(self, code, body: bytes, ctype="text/html; charset=utf-8", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _redirect(self, to):
            self.send_response(303)
            self.send_header("Location", to)
            self.end_headers()

        def _file(self, path: Path, ctype: str):
            if not path or not path.exists():
                return self._send(404, b"not found", "text/plain")
            size = path.stat().st_size
            rng = self.headers.get("Range")
            start, end = 0, size - 1
            if rng and rng.startswith("bytes="):
                a, _, b = rng[6:].partition("-")
                start = int(a) if a else max(0, size - int(b))
                end = int(b) if a and b else size - 1
            end = min(end, size - 1)
            length = end - start + 1
            self.send_response(206 if rng else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            with path.open("rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except ConnectionError:  # viewer skipped/closed the video (incl. Windows aborts)
                        return
                    left -= len(chunk)

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            db = DB(cfg.db_path)
            parts = [p for p in u.path.split("/") if p]
            tab = parts[0] if parts else "review"
            try:
                if tab in ("media", "thumb") and len(parts) == 2:
                    c = db.one("SELECT file, thumb FROM clips WHERE id=?", int(parts[1]))
                    if not c:
                        return self._send(404, b"", "text/plain")
                    return self._file(Path(c["file"] if tab == "media" else c["thumb"] or ""),
                                      "video/mp4" if tab == "media" else "image/jpeg")
                if tab == "accounts" and len(parts) == 3 and parts[2] == "auth":
                    mod = __import__(f"clipper.posters.{parts[1]}", fromlist=["auth_url"])
                    return self._redirect(mod.auth_url(cfg))
                st = scheduler.status(cfg, db)
                st["to_review"] = to_review_count(db)
                body = {"review": lambda: tab_review(cfg, db, q), "clips": lambda: tab_clips(db, q), "fast": lambda: tab_clips(db, q, fast=True),
                        "follow": lambda: tab_follow(db), "campaigns": lambda: tab_campaigns(cfg, db), "queue": lambda: tab_queue(cfg, db),
                        "accounts": lambda: tab_accounts(cfg, db), "logs": lambda: tab_logs(cfg)}.get(tab)
                if not body:
                    return self._send(404, b"not found", "text/plain")
                self._send(200, page(tab, body(), st).encode())
            except Exception as e:  # noqa: BLE001
                log.exception("dashboard error")
                self._send(500, f"<pre>{E(repr(e))}</pre>".encode())

        def do_POST(self):
            origin = self.headers.get("Origin") or self.headers.get("Referer") or ""
            host = urlparse(origin).hostname if origin else None
            n = int(self.headers.get("Content-Length") or 0)
            data = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
            if (host and host not in ("localhost", "127.0.0.1")) or data.get("t") != TOKEN:
                return self._send(403, b"forbidden", "text/plain")
            db = DB(cfg.db_path)
            parts = [p for p in urlparse(self.path).path.split("/") if p]
            back = self.headers.get("Referer") or "/"
            try:
                back = self._post(db, parts, data, back)
            except ValueError as e:
                return self._send(400, f"<p>{E(str(e))}</p><p><a href='javascript:history.back()'>back</a></p>".encode())
            except Exception as e:  # noqa: BLE001
                log.exception("dashboard action failed")
                return self._send(400, f"<p>{E(str(e))}</p><p><a href='javascript:history.back()'>back</a></p>".encode())
            if self.headers.get("X-Fetch"):
                return self._send(204, b"", "text/plain")
            self._redirect(back)

        def _post(self, db, parts, data, back):
            if parts[0] == "clip":
                cid, act = int(parts[1]), parts[2]
                if act == "approve":
                    db.x("UPDATE clips SET status='approved' WHERE status IN ('ready','approved','failed') "
                         "AND group_id=(SELECT group_id FROM clips WHERE id=?)", cid)
                elif act in ("discard", "reject"):
                    discard_group(db, cid)
                elif act == "post":
                    threading.Thread(target=lambda: scheduler.post_now(cfg, DB(cfg.db_path), cid), daemon=True).start()
                elif act == "edit":
                    db.x("UPDATE clips SET yt_title=?, tiktok_caption=?, ig_caption=? WHERE id=?",
                         data.get("yt_title", ""), data.get("tiktok_caption", ""), data.get("ig_caption", ""), cid)
            elif parts[0] == "follow" and len(parts) == 1:
                platform, ident, url = sources.parse_url(data["url"])
                kind = data.get("kind", "creator")
                name = data.get("name") or sources.lookup_name(platform, url, ident)
                db.add_follow(platform, ident, url, name,
                              kind="creator" if kind == "fast" else kind,
                              priority=int(data.get("priority", 2)), poll_minutes=float(data.get("poll") or 8),
                              creator_follow_id=int(data["creator_follow_id"]) if data.get("creator_follow_id") else None,
                              clipping_allowed=1 if data.get("allowed") else 0,
                              fast_clips=1, auto_edit=0 if kind == "fast" else 1)
            elif parts[0] == "post":
                pid, act = int(parts[1]), parts[2]
                if act == "submitted":
                    db.x("UPDATE posts SET submitted=1 WHERE id=?", pid)
                elif act == "url" and data.get("url", "").startswith("http"):
                    db.x("UPDATE posts SET url=? WHERE id=?", data["url"].strip(), pid)
            elif parts[0] == "follow" and parts[2] == "campaign":
                db.x("UPDATE follows SET campaign=? WHERE id=?", campaigns.from_form(data), int(parts[1]))
            elif parts[0] == "follow":
                fid, act = int(parts[1]), parts[2]
                if act == "toggle":
                    db.x("UPDATE follows SET active=1-active WHERE id=?", fid)
                elif act == "allow":
                    db.x("UPDATE follows SET clipping_allowed=1-clipping_allowed WHERE id=?", fid)
                elif act == "delete":
                    db.x("DELETE FROM follows WHERE id=?", fid)
            elif parts[0] == "approval":
                cfg.raw["posting"]["require_approval"] = data.get("on") == "1"
                db.kv_set("settings", {"mode": cfg["posting"]["mode"],
                                       "require_approval": cfg.raw["posting"]["require_approval"]})
            elif parts[0] == "settings":
                cfg.raw["posting"]["mode"] = "live" if data.get("mode") == "live" else "preview"
                cfg.raw["posting"]["require_approval"] = data.get("approval") == "1"
                db.kv_set("settings", {"mode": cfg.raw["posting"]["mode"],
                                       "require_approval": cfg.raw["posting"]["require_approval"]})
            elif parts[0] == "accounts":
                name, act = parts[1], parts[2]
                if name == "youtube" and act == "secret":
                    json.loads(data.get("json", ""))  # validate
                    p = cfg.secret(cfg["posting"]["youtube"]["client_secret_file"])
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(data["json"], encoding="utf-8")
                elif name == "youtube" and act == "connect":
                    from .posters.youtube import service
                    threading.Thread(target=lambda: service(cfg, interactive=True), daemon=True).start()
                    time.sleep(1)
                elif act == "keys":
                    set_app_secrets(data)
                elif act == "code":
                    mod = __import__(f"clipper.posters.{name}", fromlist=["exchange_code"])
                    mod.exchange_code(cfg, data["code"])
                return "/accounts"
            return back
    return H


def apply_saved_settings(cfg, db) -> None:
    s = db.kv_get("settings")
    if s:
        cfg.raw["posting"]["mode"] = s.get("mode", cfg.raw["posting"].get("mode"))
        cfg.raw["posting"]["require_approval"] = s.get("require_approval", True)


def serve(cfg) -> ThreadingHTTPServer:
    port = int(cfg.get("dashboard", {}).get("port", 8765))
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(cfg))
    threading.Thread(target=srv.serve_forever, daemon=True, name="web").start()
    log.info("dashboard: http://localhost:%d", port)
    return srv
