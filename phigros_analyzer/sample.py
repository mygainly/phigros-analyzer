"""生成示例账号（--demo）与测试用的合成成绩。

完全离线、结果确定（固定随机种子），不包含任何真实玩家的数据。
生成逻辑是一个简化的「玩家模型」：
* 每首曲子的每个谱面按定数决定是否玩过（高难谱面玩得少）
* 每条成绩的准确率随定数升高而下降，并叠加每首曲子的「擅长 / 苦手」和随机波动
"""

from __future__ import annotations

import random

from .records import RawScore, score_from_accuracy
from .songs import DIFF_LABELS, SongDB

# 玩家画像参数：
#   shift   —— 难度曲线的整体平移（越大越强）
#   width   —— 高难准确率下降的速度（越大越平缓）
#   base    —— 定数 12 谱面的大致失误率（百分点）
#   noise   —— 单谱面的随机波动（百分点）
#   play    —— 游玩广度系数（越大玩的谱面越多）
#   practice—— 对高难谱面的尝试倾向（越大越愿意越级）
PROFILES = {
    "casual":   {"shift": -2.9, "width": 0.80, "base": 0.75, "noise": 1.3, "play": 0.55, "practice": 0.5, "seed": 11},
    "balanced": {"shift": 0.0,  "width": 0.90, "base": 0.35, "noise": 0.55, "play": 1.0, "practice": 1.0, "seed": 23},
    "accuracy": {"shift": -0.1, "width": 0.88, "base": 0.30, "noise": 0.28, "play": 0.95, "practice": 0.7, "seed": 37},
    "breadth":  {"shift": -0.4, "width": 0.95, "base": 0.40, "noise": 0.60, "play": 1.55, "practice": 1.1, "seed": 41},
    "pushing":  {"shift": -0.9, "width": 1.15, "base": 0.42, "noise": 0.65, "play": 0.9, "practice": 2.6, "seed": 53},
}


def _play_probability(diff: str, constant: float, profile: dict, rng: random.Random) -> float:
    """某个谱面被玩过的概率（随定数、难度、玩家画像变化）。"""
    play = profile["play"]
    practice = profile["practice"]
    # 玩家大致的主力区间中心（约等于 RKS）
    level = 12.8 + profile["shift"]
    if diff == "EZ":
        p = 0.35 if constant <= 4 else 0.18
    elif diff == "HD":
        if constant <= level - 1.0:
            p = 0.90
        elif constant <= level + 1.0:
            p = 0.70
        else:
            p = 0.45
    elif diff == "IN":
        if constant <= level - 1.5:
            p = 0.90
        elif constant <= level:
            p = 0.82
        elif constant <= level + 0.8:
            p = 0.60
        elif constant <= level + 1.6:
            p = 0.32 * practice
        else:
            p = 0.08 * practice
    else:  # AT
        if constant <= level + 0.5:
            p = 0.45
        elif constant <= level + 1.3:
            p = 0.22 * practice
        else:
            p = 0.07 * practice
    return max(0.0, min(1.0, p * play))


def _accuracy_for(constant: float, profile: dict, song_modifier: float, diff: str,
                  rng: random.Random) -> float:
    """根据定数生成一条成绩的准确率（%）。"""
    base = profile["base"]
    width = profile["width"]
    shift = profile["shift"]
    # 定数 12 处失误 = base；定数每升高 width，失误翻倍；低定数失误趋近 0
    deficit = base * (2.0 ** ((constant - 12.0 - shift) / width))
    deficit = max(0.0, deficit - 0.25)  # 简单谱面几乎不失误
    acc = 100.0 - deficit - song_modifier * (deficit / (deficit + 1.5)) + rng.gauss(0.0, profile["noise"])
    # 非满分成绩最高只到 99.90%，避免浮点噪声直接「送」出 φ
    acc = max(5.0, min(99.90, acc))
    # 低难度的旧谱面不一定会认真刷满，按难度给一个「收 φ 意愿」系数
    phi_factor = {"EZ": 0.35, "HD": 0.45, "IN": 0.80, "AT": 0.80}.get(diff, 0.7)
    if acc >= 99.45 and rng.random() < (acc - 99.45) / 0.45 * phi_factor:
        acc = 100.0  # 达成率足够接近 100% 时，有概率收下 φ
    return round(acc, 2)


def make_demo_scores(db: SongDB, profile_name: str = "balanced", seed: int | None = None) -> list[RawScore]:
    """生成一份示例账号的全部成绩（RawScore 列表）。"""
    if profile_name not in PROFILES:
        raise ValueError(f"未知的示例画像 {profile_name!r}，可选：{', '.join(PROFILES)}")
    profile = PROFILES[profile_name]
    rng = random.Random(profile["seed"] if seed is None else seed)

    # 每首曲子一个隐藏的「相性」：有的擅长、有的苦手
    charts = list(db.iter_charts())
    song_modifier: dict[str, float] = {}
    for song in db.songs:
        roll = rng.random()
        if roll < 0.12:
            song_modifier[song.id] = -rng.uniform(0.6, 1.6)   # 苦手：准确率更低
        elif roll < 0.30:
            song_modifier[song.id] = rng.uniform(0.3, 0.9)    # 擅长：准确率更高
        else:
            song_modifier[song.id] = 0.0

    scores: list[RawScore] = []
    for song, diff, constant in charts:
        p = _play_probability(diff, constant, profile, rng)
        if rng.random() > p:
            continue
        acc = _accuracy_for(constant, profile, song_modifier[song.id], diff, rng)
        is_phi = acc >= 100.0
        if is_phi:
            fc = True
        elif acc >= 98.5:
            fc = rng.random() < 0.80
        elif acc >= 97.0:
            fc = rng.random() < 0.45
        elif acc >= 94.0:
            fc = rng.random() < 0.20
        else:
            fc = False
        score = 1_000_000 if is_phi else score_from_accuracy(acc)
        scores.append(RawScore(song_ref=song.id, diff=diff, score=score, acc=acc, fc=fc))
    return scores


def scores_to_save_records(scores: list[RawScore]) -> list[dict]:
    """把成绩列表整理成 ``savefile.write_game_record`` 需要的格式（用于测试存档读写）。"""
    grouped: dict[str, dict] = {}
    for s in scores:
        rec = grouped.setdefault(s.song_ref, {"key": s.song_ref + ".0", "levels": {}, "fc_mask": 0})
        rec["levels"][s.diff] = (s.score, s.acc)
        if s.fc:
            rec["fc_mask"] |= 1 << DIFF_LABELS.index(s.diff)
    return list(grouped.values())


def demo_entries(db: SongDB, profile_name: str = "balanced", seed: int | None = None):
    """生成示例账号并完成关联，返回 (LoadedSave, scores)。"""
    from .records import LoadedSave, entries_from_raw

    scores = make_demo_scores(db, profile_name, seed)
    entries, warnings = entries_from_raw(scores, db)
    loaded = LoadedSave(
        entries=entries,
        player_name="示例玩家",
        source_kind="demo",
        warnings=warnings,
        source=f"demo:{profile_name}",
    )
    return loaded, scores
