"""Phone alerts via ntfy.sh push and/or email (Gmail app password / SMS gateway)."""
from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage

import requests

log = logging.getLogger("alerts")


def send(cfg, title: str, body: str, urgent: bool = False) -> None:
    a = cfg.get("alerts", {}) or {}
    log.info("ALERT %s: %s", title, body.replace("\n", " | ")[:300])
    topic = a.get("ntfy_topic")
    if topic:
        try:
            requests.post(f"https://ntfy.sh/{topic}", data=body.encode("utf-8"), timeout=15,
                          headers={"Title": title.encode("ascii", "ignore").decode(),
                                   "Priority": "high" if urgent else "default"})
        except Exception as e:  # noqa: BLE001
            log.warning("ntfy failed: %s", e)
    em = a.get("email", {}) or {}
    if em.get("enabled") and em.get("to"):
        try:
            msg = EmailMessage()
            msg["Subject"] = f"[clipper] {title}"
            msg["From"] = em["username"]
            msg["To"] = em["to"]
            msg.set_content(body)
            with smtplib.SMTP(em.get("smtp_host", "smtp.gmail.com"), int(em.get("smtp_port", 587)), timeout=30) as s:
                s.starttls()
                s.login(em["username"], os.environ.get("CLIPPER_SMTP_PASSWORD", ""))
                s.send_message(msg)
        except Exception as e:  # noqa: BLE001
            log.warning("email failed: %s", e)
