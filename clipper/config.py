"""Loads config.yaml and exposes a few helpers."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Channel:
    creator: str
    credit: str
    priority: int
    handle: str
    mode: str  # "videos" or "signal"
    poll_minutes: float
    channel_id: str | None = None


@dataclass
class Config:
    raw: dict
    path: Path
    channels: list[Channel] = field(default_factory=list)

    def __getitem__(self, key):
        return self.raw[key]

    def get(self, key, default=None):
        return self.raw.get(key, default)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.raw.get("timezone", "UTC"))

    def now(self) -> datetime:
        return datetime.now(self.tz)

    @property
    def work_dir(self) -> Path:
        p = ROOT / self.raw["paths"]["work_dir"]
        p.mkdir(parents=True, exist_ok=True)
        return p

    def format_rules(self) -> str:
        return (ROOT / self.raw["paths"]["format_rules"]).read_text(encoding="utf-8")

    def creator(self, name: str) -> dict:
        for c in self.raw["creators"]:
            if c["name"] == name:
                return c
        raise KeyError(name)

    def creator_allowed(self, name: str) -> bool:
        if not self.raw.get("require_clipping_permission", False):
            return True
        return str(self.creator(name).get("clipping_allowed", "")).lower() == "yes"


def load(path: str | os.PathLike | None = None) -> Config:
    path = Path(path) if path else ROOT / "config.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg = Config(raw=raw, path=path)
    for c in raw.get("creators", []):
        for ch in c.get("channels") or []:
            cfg.channels.append(
                Channel(
                    creator=c["name"],
                    credit=c.get("credit", c["name"]),
                    priority=int(c.get("priority", 2)),
                    handle=ch.get("handle", ""),
                    mode=ch.get("mode", "videos"),
                    poll_minutes=float(ch.get("poll_minutes", 10)),
                    channel_id=ch.get("channel_id"),
                )
            )
    return cfg
