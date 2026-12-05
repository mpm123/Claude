"""Loads config.yaml."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent


class Config:
    def __init__(self, raw: dict, path: Path):
        self.raw = raw
        self.path = path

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
        p = Path(self.raw["paths"]["work_dir"])
        p = p if p.is_absolute() else ROOT / p
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def db_path(self) -> Path:
        return self.work_dir / "clipper.db"

    def _read(self, key: str) -> str:
        p = ROOT / self.raw["paths"].get(key, "")
        return p.read_text(encoding="utf-8") if p.is_file() else ""

    def format_rules(self) -> str:
        return self._read("format_rules")

    def learned_rules(self) -> str:
        return self._read("learned_rules")

    def learned_rules_path(self) -> Path:
        return ROOT / self.raw["paths"].get("learned_rules", "learned_rules.md")

    def secret(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else ROOT / p


def load(path: str | os.PathLike | None = None) -> Config:
    path = Path(path) if path else ROOT / "config.yaml"
    return Config(yaml.safe_load(path.read_text(encoding="utf-8")), path)
