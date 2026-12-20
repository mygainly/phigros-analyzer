"""统一成绩记录模型，以及各种输入格式的读取入口。

支持的输入
----------
1. Phigros 备份存档 zip（AES 加密的 gameRecord 等条目）—— 见 ``savefile.py``
2. 解密后的 ``gameRecord`` 二进制文件
3. 本工具定义的简洁 JSON（见 ``examples/sample_scores.json``）
4. phi-plugin 风格的 ``save.json``（顶层带 ``gameRecord`` 字段）
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .songs import DIFF_LABELS, SongDB
from .savefile import SaveData, SaveFormatError, load_raw_game_record, load_save_zip

DIFF_ALIASES = {
    "EZ": "EZ", "EASY": "EZ", "0": "EZ",
    "HD": "HD", "HARD": "HD", "1": "HD",
    "IN": "IN", "INSANE": "IN", "2": "IN",
    "AT": "AT", "3": "AT", "LEGACY": "AT", "旧谱": "AT",
}


def accuracy_from_score(score: float) -> float:
    """由分数反推准确率（百分比）。

    Phigros 分数公式：score = 900000·a + 100000·a²（a 为 0~1 的准确率）。
    解二次方程即可。
    """
    score = max(0.0, min(1_000_000.0, float(score)))
    a = (-9.0 + (81.0 + 4.0 * score / 100_000.0) ** 0.5) / 2.0
    return max(0.0, min(100.0, a * 100.0))


def score_from_accuracy(acc: float) -> int:
    """由准确率（百分比）计算分数。"""
    a = max(0.0, min(100.0, float(acc))) / 100.0
    return int(round(900_000.0 * a + 100_000.0 * a * a))


@dataclass
class RawScore:
    """输入的原始成绩（尚未关联曲目信息）。"""
    song_ref: str
    diff: str                     # EZ / HD / IN / AT
    score: int | None = None
    acc: float | None = None      # 百分比 0~100
    fc: bool | None = None


@dataclass
class PlayEntry:
    """关联了曲目信息与单曲 RKS 的一条成绩。"""
    song_id: str
    title: str
    composer: str
    package: str
    diff: str                     # EZ / HD / IN / AT
    constant: float | None
    score: int | None
    acc: float
    fc: bool
    is_phi: bool
    rks: float                    # acc < 70 或定数未知时为 0
    known: bool = True            # 曲库中是否认识这首曲子
    aliases: list = field(default_factory=list)
    guide: str = ""

    @property
    def eff(self) -> float | None:
        """达成率（单曲 RKS / 定数）：1.0 表示 φ，等价于 ((acc-55)/45)²。"""
        if not self.constant:
            return None
        return self.rks / self.constant

    @property
    def rating(self) -> str:
        """分数评级：φ / V / S / A / B / C / F。"""
        return rating_label(self.score, self.is_phi)

    @property
    def label(self) -> str:
        """用于展示的难度 + 曲名。"""
        return f"{self.title} [{self.diff}]"


def rating_label(score: int | None, is_phi: bool = False) -> str:
    if is_phi:
        return "φ"
    if score is None:
        return "-"
    if score >= 960_000:
        return "V"
    if score >= 920_000:
        return "S"
    if score >= 880_000:
        return "A"
    if score >= 820_000:
        return "B"
    if score >= 700_000:
        return "C"
    return "F"


def chart_rks(constant: float, acc: float) -> float:
    """单曲 RKS 公式：acc >= 70 时 rks = 定数 × ((acc - 55) / 45)²，否则为 0。"""
    if constant is None or acc is None:
        return 0.0
    if acc < 70.0:
        return 0.0
    acc = min(100.0, float(acc))
    return float(constant) * (((acc - 55.0) / 45.0) ** 2)


def make_entry(raw: RawScore, db: SongDB) -> PlayEntry:
    """把原始成绩关联上曲目信息，计算 RKS 与 FC/φ 状态。"""
    song = db.resolve(raw.song_ref)
    score = int(raw.score) if raw.score is not None else None
    acc = raw.acc
    if acc is None:
        acc = accuracy_from_score(score) if score is not None else 0.0
    acc = max(0.0, min(100.0, float(acc)))
    if score is None:
        score = score_from_accuracy(acc)

    is_phi = score >= 1_000_000 or acc >= 99.9995
    if is_phi:
        acc = 100.0
        score = 1_000_000
    fc = True if is_phi else bool(raw.fc)

    if song is not None:
        constant = song.constant(raw.diff)
        rks = chart_rks(constant, acc) if constant is not None else 0.0
        return PlayEntry(
            song_id=song.id, title=song.title, composer=song.composer, package=song.package,
            diff=raw.diff, constant=constant, score=score, acc=acc, fc=fc, is_phi=is_phi,
            rks=rks, known=True, aliases=list(song.aliases), guide=song.guide_url(raw.diff),
        )
    return PlayEntry(
        song_id=raw.song_ref, title=raw.song_ref, composer="", package="未知曲目",
        diff=raw.diff, constant=None, score=score, acc=acc, fc=fc, is_phi=is_phi,
        rks=0.0, known=False,
    )


def entries_from_raw(raw_scores: list[RawScore], db: SongDB) -> tuple[list[PlayEntry], list[str]]:
    """归一化 + 去重（同一谱面保留成绩最好的一条）+ 关联曲目信息。"""
    warnings: list[str] = []
    best: dict[tuple[str, str], RawScore] = {}
    for raw in raw_scores:
        diff = DIFF_ALIASES.get(str(raw.diff).strip().upper(), None)
        if diff is None:
            warnings.append(f"忽略未知难度 {raw.diff!r}（{raw.song_ref}）")
            continue
        raw = RawScore(song_ref=raw.song_ref, diff=diff, score=raw.score, acc=raw.acc, fc=raw.fc)
        song = db.resolve(raw.song_ref)
        key = (song.id if song else raw.song_ref.strip().lower(), diff)
        old = best.get(key)
        if old is None or _raw_strength(raw) > _raw_strength(old):
            best[key] = raw

    entries = [make_entry(raw, db) for raw in best.values()]
    unknown = sorted({e.title for e in entries if not e.known})
    if unknown:
        warnings.append(f"有 {len(unknown)} 首曲目不在曲库中（可能尚未收录），其定数未知、不计入 RKS")
    entries.sort(key=lambda e: (-e.rks, -(e.constant or 0), e.title))
    return entries, warnings


def _raw_strength(raw: RawScore) -> float:
    acc = raw.acc if raw.acc is not None else (accuracy_from_score(raw.score) if raw.score is not None else 0.0)
    if raw.score is not None and raw.score >= 1_000_000:
        acc = 100.0
    return float(acc)


@dataclass
class LoadedSave:
    entries: list[PlayEntry]
    player_name: str = ""
    challenge_mode_rank: int = 0
    source_kind: str = ""          # save_zip / raw_record / json / phi_plugin_json
    warnings: list[str] = field(default_factory=list)
    source: str = ""


# ---------------------------------------------------------------------------
# 各格式转换
# ---------------------------------------------------------------------------

def loaded_from_save_data(save: SaveData, db: SongDB, kind: str) -> LoadedSave:
    raw_scores: list[RawScore] = []
    for rec in save.records:
        for index, label in enumerate(DIFF_LABELS):
            if index >= len(rec.levels):
                continue
            level = rec.levels[index]
            if level is None:
                continue
            if level.score <= 0 and level.accuracy <= 0:
                continue
            raw_scores.append(RawScore(
                song_ref=rec.song_id,
                diff=label,
                score=level.score,
                acc=level.accuracy,
                fc=bool(rec.fc_mask & (1 << index)),
            ))
    entries, warnings = entries_from_raw(raw_scores, db)
    # 备份里的 user 条目只有签名/头像/背景，没有昵称；昵称可由命令行 --name 指定
    return LoadedSave(
        entries=entries,
        player_name="",
        challenge_mode_rank=int((save.progress or {}).get("challenge_mode_rank", 0) or 0),
        source_kind=kind,
        warnings=list(save.warnings) + warnings,
        source=save.source,
    )


def _load_json_payload(payload, db: SongDB, source: str) -> LoadedSave:
    if not isinstance(payload, dict):
        raise SaveFormatError("JSON 顶层应为对象")

    # phi-plugin 风格的 save.json
    if isinstance(payload.get("gameRecord"), dict) and "records" not in payload:
        raw_scores: list[RawScore] = []
        for key, items in payload["gameRecord"].items():
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                rank = str(item.get("rank") or item.get("difficulty_label") or "").strip()
                diff = DIFF_ALIASES.get(rank.upper())
                if diff is None:
                    continue
                raw_scores.append(RawScore(
                    song_ref=str(item.get("id") or key),
                    diff=diff,
                    score=item.get("score"),
                    acc=item.get("acc") if item.get("acc") is not None else item.get("accuracy"),
                    fc=item.get("fc") if isinstance(item.get("fc"), bool) else None,
                ))
        entries, warnings = entries_from_raw(raw_scores, db)
        user = payload.get("gameuser") or {}
        return LoadedSave(entries=entries, player_name=str(user.get("name") or ""),
                          source_kind="phi_plugin_json", warnings=warnings, source=source)

    # 本工具的简洁 JSON
    records = payload.get("records")
    if not isinstance(records, list):
        raise SaveFormatError("JSON 中缺少 records 数组")
    raw_scores = []
    for i, item in enumerate(records):
        if not isinstance(item, dict):
            continue
        ref = item.get("song") or item.get("song_id") or item.get("id") or item.get("title") or item.get("name")
        diff_raw = item.get("difficulty", item.get("diff", item.get("level", item.get("rank"))))
        if ref is None or diff_raw is None:
            continue
        diff = DIFF_ALIASES.get(str(diff_raw).strip().upper())
        if diff is None:
            continue
        score = item.get("score")
        acc = item.get("accuracy", item.get("acc"))
        if score is None and acc is None:
            continue
        raw_scores.append(RawScore(
            song_ref=str(ref), diff=diff,
            score=int(score) if score is not None else None,
            acc=float(acc) if acc is not None else None,
            fc=item.get("fc") if isinstance(item.get("fc"), bool) else None,
        ))
    entries, warnings = entries_from_raw(raw_scores, db)
    player = str(payload.get("player") or payload.get("name") or "")
    return LoadedSave(
        entries=entries, player_name=player,
        challenge_mode_rank=int(payload.get("challenge_mode_rank", 0) or 0),
        source_kind="json", warnings=warnings, source=source,
    )


def load_input(path: str | Path, db: SongDB) -> LoadedSave:
    """根据文件内容自动识别格式并读取。"""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"找不到输入文件：{path}")
    data = path.read_bytes()
    if not data:
        raise SaveFormatError("输入文件是空的")

    import zipfile
    if zipfile.is_zipfile(path):
        return loaded_from_save_data(load_save_zip(path), db, "save_zip")

    stripped = data.lstrip()
    if stripped[:1] in (b"{", b"["):
        try:
            payload = json.loads(data.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise SaveFormatError(f"JSON 解析失败：{exc}") from exc
        return _load_json_payload(payload, db, str(path))

    # 其余情况当作已解密的 gameRecord 二进制处理
    return loaded_from_save_data(load_raw_game_record(path), db, "raw_record")
