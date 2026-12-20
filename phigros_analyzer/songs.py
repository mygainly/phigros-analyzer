"""曲目数据库：加载 data/songs.json，并提供按 id / 曲名 / 别名查找。"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

DIFF_LABELS = ("EZ", "HD", "IN", "AT")
_FALLBACK_PACKAGE = "未归类"


def norm_text(text: str) -> str:
    """曲名/别名的归一化：全角转半角、小写、去掉空白与标点。"""
    text = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[\W_]+", "", text)


@dataclass
class Song:
    id: str
    title: str
    composer: str = ""
    illustrator: str = ""
    charters: dict = field(default_factory=dict)
    difficulty: dict = field(default_factory=dict)  # {"EZ": 5.0, "HD": 10.2, "IN": 15.6, "AT": None}
    package: str = _FALLBACK_PACKAGE
    aliases: list = field(default_factory=list)
    guide: dict = field(default_factory=dict)       # {"in": "https://..."}
    bpm: int | None = None

    def constant(self, diff: str) -> float | None:
        value = self.difficulty.get(diff)
        return float(value) if value else None

    def guide_url(self, diff: str) -> str:
        return self.guide.get(diff.lower(), "") or ""


class SongDB:
    """曲目数据库。"""

    def __init__(self, data: dict):
        self.meta = {k: v for k, v in data.items() if k != "songs"}
        self.songs: list[Song] = []
        for raw in data.get("songs", []):
            difficulty = {}
            for label in DIFF_LABELS:
                value = (raw.get("difficulty") or {}).get(label)
                difficulty[label] = float(value) if value else None
            self.songs.append(Song(
                id=str(raw.get("id", "")),
                title=str(raw.get("title", "")),
                composer=str(raw.get("composer", "") or ""),
                illustrator=str(raw.get("illustrator", "") or ""),
                charters=dict(raw.get("charters") or {}),
                difficulty=difficulty,
                package=str(raw.get("package") or _FALLBACK_PACKAGE),
                aliases=list(raw.get("aliases") or []),
                guide=dict(raw.get("guide") or {}),
                bpm=raw.get("bpm"),
            ))

        self.by_id: dict[str, Song] = {}
        self.by_norm: dict[str, Song] = {}
        for song in self.songs:
            self.by_id.setdefault(song.id, song)
            self.by_id.setdefault(song.id.lower(), song)
            self.by_norm.setdefault(norm_text(song.title), song)
        for song in self.songs:
            for alias in song.aliases:
                key = norm_text(alias)
                if key:
                    self.by_norm.setdefault(key, song)

    # -- 加载 ---------------------------------------------------------------

    @classmethod
    def load(cls, path: str | Path | None = None) -> "SongDB":
        if path is None:
            path = Path(__file__).resolve().parent / "data" / "songs.json"
        with open(path, "r", encoding="utf-8") as fh:
            return cls(json.load(fh))

    # -- 查询 ---------------------------------------------------------------

    def resolve(self, ref: str) -> Song | None:
        """按曲目 id、曲名或别名查找曲目；找不到返回 None。"""
        if not ref:
            return None
        text = str(ref).strip()
        # 存档键可能带 ".0" / ".1" 之类的版本后缀
        stripped = re.sub(r"\.\d+$", "", text)
        for candidate in (text, stripped, text.lower(), stripped.lower()):
            song = self.by_id.get(candidate)
            if song is not None:
                return song
        for candidate in (text, stripped):
            key = norm_text(candidate)
            if not key:
                continue
            song = self.by_norm.get(key)
            if song is not None:
                return song
        return None

    def iter_charts(self):
        """遍历所有存在的谱面：(song, 难度标签, 定数)。"""
        for song in self.songs:
            for label in DIFF_LABELS:
                constant = song.constant(label)
                if constant is not None:
                    yield song, label, constant

    def chart_counts(self) -> dict[str, int]:
        """各难度的谱面总数。"""
        counts = {label: 0 for label in DIFF_LABELS}
        for _, label, _ in self.iter_charts():
            counts[label] += 1
        return counts

    def package_counts(self) -> dict[str, int]:
        """各曲包的谱面总数（用于计算曲包覆盖率）。"""
        counts: dict[str, int] = {}
        for song in self.songs:
            n = sum(1 for label in DIFF_LABELS if song.constant(label) is not None)
            if n:
                counts[song.package] = counts.get(song.package, 0) + n
        return counts
