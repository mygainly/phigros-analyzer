"""账号分析：计算 RKS、六大能力维度、难度分段与曲包表现，并给出优势 / 短板。

六大能力维度（每项 0~100 分，越高越好）——
这些分数是相对「当前 RKS 水平」的画像指标，不是官方数据：

1. 准度 precision   前 20 曲的平均达成率（单曲 RKS / 定数）。
   达成率 100% = φ；达成率 85% ≈ 准确率 96.5%。
2. 收歌力 fc_phi    主力难度区间（RKS ± 1）内已经 FC / φ 的占比。
3. 广度 breadth     定数 ≥ RKS - 1 的「可上分曲池」中已游玩的占比。
4. 稳定性 consistency 主力区间内（准确率 ≥ 85% 的成绩），达成率围绕「达成率—定数」
                     拟合线的波动（残差标准差）。
5. 上限 peak        最强单曲 RKS 比总 RKS 高出多少（有没有「绝活」）。
6. 越级力 push      定数高于当前 RKS 0.4 以上的谱面上，平均达成率有多高。
"""

from __future__ import annotations

import math

from dataclasses import dataclass, field
from datetime import datetime

from .rating import B19Result, accuracy_for_eff, compute_b19
from .records import LoadedSave, PlayEntry
from .songs import DIFF_LABELS, SongDB

# 难度分段：(标签, 下界(不含), 上界(含))
BAND_DEFS = [
    ("≤10", 0.0, 10.0),
    ("10–12", 10.0, 12.0),
    ("12–13", 12.0, 13.0),
    ("13–14", 13.0, 14.0),
    ("14–15", 14.0, 15.0),
    ("15–16", 15.0, 16.0),
    ("16+", 16.0, 99.0),
]


def clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, value))


def _mean(values) -> float:
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def _band_of(constant: float) -> int:
    for i, (_, _, hi) in enumerate(BAND_DEFS):
        if constant <= hi:
            return i
    return len(BAND_DEFS) - 1


@dataclass
class Dimension:
    key: str
    name: str
    score: float
    raw: str
    strength: str
    weakness: str
    tip: str

    @property
    def level(self) -> str:
        if self.score >= 75:
            return "strong"
        if self.score >= 50:
            return "ok"
        return "weak"


@dataclass
class BandStat:
    label: str
    total: int
    played: int
    fc: int
    phi: int
    avg_acc: float
    avg_eff: float | None
    best_rks: float


@dataclass
class PackageStat:
    name: str
    played: int
    total: int
    avg_rks: float
    avg_eff: float
    avg_acc: float
    avg_const: float
    fc: int
    phi: int
    best_rks: float
    delta: float  # avg_rks - RKS


@dataclass
class AnalysisResult:
    player_name: str
    generated_at: str
    source_kind: str
    source: str
    db: SongDB
    entries: list[PlayEntry]
    b19: B19Result
    dimensions: list[Dimension] = field(default_factory=list)
    strengths: list[Dimension] = field(default_factory=list)
    weaknesses: list[Dimension] = field(default_factory=list)
    persona: str = ""
    persona_desc: str = ""
    counts: dict = field(default_factory=dict)
    bands: list[BandStat] = field(default_factory=list)
    diff_stats: dict = field(default_factory=dict)
    packages: list[PackageStat] = field(default_factory=list)
    best_package: PackageStat | None = None
    worst_package: PackageStat | None = None
    near_phi: list[PlayEntry] = field(default_factory=list)
    unplayed_pool: list[tuple] = field(default_factory=list)   # [(song, diff, constant)]
    warnings: list[str] = field(default_factory=list)
    challenge_mode_rank: int = 0

    def dim(self, key: str) -> Dimension | None:
        for d in self.dimensions:
            if d.key == key:
                return d
        return None


# ---------------------------------------------------------------------------
# 六个维度
# ---------------------------------------------------------------------------

def _linfit(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """最小二乘直线 y = a + b·x。"""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return my, 0.0
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    b = sxy / sxx
    return my - b * mx, b


def compute_dimensions(entries: list[PlayEntry], b19: B19Result, db: SongDB) -> list[Dimension]:
    R = b19.rks
    rated = [e for e in entries if e.constant is not None and e.acc >= 70.0]
    if not rated:
        return []
    rated.sort(key=lambda e: (-e.rks, -(e.constant or 0), e.title))

    dims: list[Dimension] = []

    # 1. 准度 -------------------------------------------------------------
    top = rated[:20]
    p = _mean(e.eff or 0.0 for e in top)
    acc_p = accuracy_for_eff(p)
    score = clamp((p - 0.84) / 0.14 * 100.0)
    dims.append(Dimension(
        key="precision", name="准度", score=score,
        raw=f"前 {len(top)} 曲平均达成率 {p * 100:.1f}%（约合准确率 {acc_p:.2f}%）",
        strength=(
            f"前 {len(top)} 曲平均达成率 {p * 100:.1f}%（约合准确率 {acc_p:.2f}%），"
            "主力难度上的准确率很扎实，离 FC、φ 都不远，继续推难度有底气。"
        ),
        weakness=(
            f"前 {len(top)} 曲平均达成率只有 {p * 100:.1f}%（约合准确率 {acc_p:.2f}%），"
            "准确率是当前的主要瓶颈：同定数下准确率每提高 1%，单曲 RKS 大约能涨 0.2~0.4。"
        ),
        tip="先别急着加难度：挑定数在当前 RKS 附近的谱面，把目标定为达成率稳定 92%（约 98.5%）以上。",
    ))

    # 2. 收歌力 -----------------------------------------------------------
    zone = [e for e in rated if R - 1.0 <= (e.constant or 0) <= R + 1.0]
    if len(zone) < 5:
        zone = [e for e in rated if R - 2.0 <= (e.constant or 0) <= R + 1.5]
    if len(zone) < 3:
        zone = rated
    fc_count = sum(1 for e in zone if e.fc or e.is_phi)
    phi_count = sum(1 for e in zone if e.is_phi)
    fc_rate = fc_count / len(zone) if zone else 0.0
    score = clamp((fc_rate - 0.15) / 0.70 * 100.0)
    dims.append(Dimension(
        key="fc_phi", name="收歌力", score=score,
        raw=(f"主力区间 {len(zone)} 个谱面中 FC/φ 占 {fc_rate * 100:.0f}%"
             f"（FC {fc_count}，其中 φ {phi_count}）"),
        strength=(
            f"主力难度区间（约 {max(0.0, R - 1):.1f} ~ {R + 1:.1f}）里 FC/φ 比例达到 {fc_rate * 100:.0f}%，"
            "上手过的谱面能稳稳收下，收歌能力是拿分的基本盘。"
        ),
        weakness=(
            f"主力难度区间里 FC/φ 比例只有 {fc_rate * 100:.0f}%，"
            "不少谱面准确率已经接近 FC 却迟迟没收，这里是短期内最容易涨 RKS 的地方。"
        ),
        tip="把达成率 98.5% 以上但还没 FC 的谱面单独列一个歌单，每天开打前当热身逐个收掉。",
    ))

    # 3. 广度 -------------------------------------------------------------
    pool = [(s, d, c) for s, d, c in db.iter_charts() if c >= R - 1.0]
    played_in_pool = {(e.song_id, e.diff) for e in rated if (e.constant or 0) >= R - 1.0}
    coverage = len(played_in_pool) / len(pool) if pool else 0.0
    score = clamp((coverage / 0.45) ** 0.6 * 100.0)
    dims.append(Dimension(
        key="breadth", name="广度", score=score,
        raw=(f"可上分曲池（定数 ≥ {R - 1:.1f}）已游玩 {len(played_in_pool)}/{len(pool)}"
             f"（{coverage * 100:.0f}%）"),
        strength=(
            f"定数 {R - 1:.1f} 以上的可上分曲池已经游玩了 {coverage * 100:.0f}%，"
            "可选的上分曲很多，不愁没歌打。"
        ),
        weakness=(
            f"定数 {R - 1:.1f} 以上的谱面只游玩了 {coverage * 100:.0f}%（{len(played_in_pool)}/{len(pool)}），"
            "曲池偏窄：很多定数正合适、还没碰过的曲子都是现成的分数。"
        ),
        tip="从「未游玩的可上分曲池」里按定数从低到高挑歌，先保证每首都打出一次有效成绩。",
    ))

    # 4. 稳定性 -----------------------------------------------------------
    # 只看认真打出来的成绩（准确率 ≥ 85%），否则一次随手乱打的低分会被误判成「不稳定」
    in_range = [(e.constant or 0.0, e.eff or 0.0) for e in rated if R - 2.0 <= (e.constant or 0.0) <= R + 1.0]
    fit_data = [(c, eff) for c, eff in in_range if accuracy_for_eff(eff) >= 85.0]
    if len(fit_data) < 6:
        fit_data = in_range
    if len(fit_data) < 3:
        fit_data = [(e.constant or 0.0, e.eff or 0.0) for e in rated]
    xs = [x for x, _ in fit_data]
    ys = [y for _, y in fit_data]
    if len(fit_data) >= 3:
        a, b = _linfit(xs, ys)
        residuals = [y - (a + b * x) for x, y in fit_data]
        sigma = math.sqrt(sum(r * r for r in residuals) / len(residuals))
    else:
        sigma = 0.0
    score = clamp((0.050 - sigma) / 0.040 * 100.0)
    dims.append(Dimension(
        key="consistency", name="稳定性", score=score,
        raw=f"主力区间 {len(fit_data)} 个谱面的达成率波动 σ = {sigma * 100:.1f}%（越小越稳）",
        strength=(
            f"相近定数的谱面发挥很稳定（波动只有 {sigma * 100:.1f}%），"
            "水平下限高，比赛或状态不好时也不容易翻车。"
        ),
        weakness=(
            f"相近定数的谱面起伏偏大（波动 {sigma * 100:.1f}%），"
            "有的超常发挥、有的明显失手，说明会打的歌和不会打的歌差距很大。"
        ),
        tip="把明显低于自己平均水平（见练习推荐里的「补齐短板」）的谱面重新练一遍，抬高下限。",
    ))

    # 5. 上限 -------------------------------------------------------------
    top_entry = rated[0]
    gap = top_entry.rks - R
    score = clamp(gap / 0.80 * 100.0)
    dims.append(Dimension(
        key="peak", name="上限", score=score,
        raw=(f"最强单曲 {top_entry.title} [{top_entry.diff}] 单曲 RKS {top_entry.rks:.2f}，"
             f"比总 RKS 高 {gap:+.2f}"),
        strength=(
            f"有拿得出手的绝活谱面——《{top_entry.title}》[{top_entry.diff}] 单曲 RKS {top_entry.rks:.2f}，"
            f"比总 RKS 还高 {gap:.2f}，说明你的上限不止现在的水平。"
        ),
        weakness=(
            f"最强单曲（{top_entry.title} [{top_entry.diff}]）只比总 RKS 高 {gap:.2f}，"
            "缺少能一枝独秀的「绝活」——B19 里成绩比较平均。"
        ),
        tip="找一首自己喜欢的、定数略高于当前水平的曲子集中练，把它磨成能带动整体 RKS 的招牌曲。",
    ))

    # 6. 越级力 -----------------------------------------------------------
    above = [e for e in rated if (e.constant or 0.0) > R + 0.4]
    if above:
        eff_above = _mean(e.eff or 0.0 for e in above)
        acc_above = accuracy_for_eff(eff_above)
        n_above = len(above)
    else:
        eff_above, acc_above, n_above = 0.0, 0.0, 0
    score = clamp((eff_above - 0.60) / 0.28 * 100.0) if above else 0.0
    dims.append(Dimension(
        key="push", name="越级力", score=score,
        raw=(f"高于当前 RKS 0.5 以上的 {n_above} 个谱面，平均达成率 {eff_above * 100:.0f}%"
             f"（约合准确率 {acc_above:.1f}%）" if above
             else "几乎没有挑战高于当前 RKS 0.5 以上的谱面"),
        strength=(
            f"高于当前 RKS 的 {n_above} 个谱面平均达成率仍有 {eff_above * 100:.0f}%"
            f"（约合准确率 {acc_above:.1f}%），越级打歌也能稳住，高难适应力强。"
        ),
        weakness=(
            "几乎没有去碰高于当前 RKS 0.5 以上的谱面，一直待在舒适区里。" if not above else
            f"高于当前 RKS 的 {n_above} 个谱面平均达成率只有 {eff_above * 100:.0f}%"
            f"（约合准确率 {acc_above:.1f}%），越级时会明显吃力。"
        ),
        tip="每周挑 1~2 首定数比当前 RKS 高 0.5~1.0 的曲子「越级」练习，目标先把准确率打到 88% 以上。",
    ))
    return dims


# ---------------------------------------------------------------------------
# 分段 / 曲包统计
# ---------------------------------------------------------------------------

def compute_bands(entries: list[PlayEntry], db: SongDB) -> list[BandStat]:
    rated = [e for e in entries if e.constant is not None and e.acc >= 70.0]
    totals = [0] * len(BAND_DEFS)
    for _, _, c in db.iter_charts():
        totals[_band_of(c)] += 1
    groups: list[list[PlayEntry]] = [[] for _ in BAND_DEFS]
    for e in rated:
        groups[_band_of(e.constant or 0.0)].append(e)

    stats = []
    for (label, _, _), total, group in zip(BAND_DEFS, totals, groups):
        if group:
            avg_acc = _mean(e.acc for e in group)
            avg_eff = _mean(e.eff or 0.0 for e in group)
            best_rks = max(e.rks for e in group)
        else:
            avg_acc = 0.0
            avg_eff = None
            best_rks = 0.0
        stats.append(BandStat(
            label=label, total=total, played=len(group),
            fc=sum(1 for e in group if e.fc or e.is_phi),
            phi=sum(1 for e in group if e.is_phi),
            avg_acc=avg_acc, avg_eff=avg_eff, best_rks=best_rks,
        ))
    return stats


def compute_diff_stats(entries: list[PlayEntry], db: SongDB) -> dict:
    totals = db.chart_counts()
    out = {}
    for label in DIFF_LABELS:
        group = [e for e in entries if e.diff == label and e.constant is not None and e.acc >= 70.0]
        out[label] = {
            "total": totals.get(label, 0),
            "played": len(group),
            "fc": sum(1 for e in group if e.fc or e.is_phi),
            "phi": sum(1 for e in group if e.is_phi),
            "avg_acc": _mean(e.acc for e in group) if group else 0.0,
            "avg_eff": _mean(e.eff or 0.0 for e in group) if group else None,
            "best_rks": max((e.rks for e in group), default=0.0),
        }
    return out


def compute_packages(entries: list[PlayEntry], db: SongDB, rks: float) -> list[PackageStat]:
    totals = db.package_counts()
    groups: dict[str, list[PlayEntry]] = {}
    for e in entries:
        if e.known and e.constant is not None and e.acc >= 70.0:
            groups.setdefault(e.package, []).append(e)
    stats = []
    for name, group in groups.items():
        avg_rks = _mean(e.rks for e in group)
        stats.append(PackageStat(
            name=name, played=len(group), total=totals.get(name, len(group)),
            avg_rks=avg_rks,
            avg_eff=_mean(e.eff or 0.0 for e in group),
            avg_acc=_mean(e.acc for e in group),
            avg_const=_mean(e.constant or 0.0 for e in group),
            fc=sum(1 for e in group if e.fc or e.is_phi),
            phi=sum(1 for e in group if e.is_phi),
            best_rks=max(e.rks for e in group),
            delta=avg_rks - rks,
        ))
    stats.sort(key=lambda s: (-s.avg_rks, -s.played, s.name))
    return stats


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

PERSONA_RULES = [
    (("precision", "fc_phi"), "准度收歌型", "准确率与收歌能力都很扎实，适合稳扎稳打地扩大战果。"),
    (("breadth", "fc_phi"), "广度收歌型", "打的歌多、收得也稳，曲池深厚，继续保持就能自然涨分。"),
    (("breadth", "precision"), "均衡探索型", "既有一定的准确率，也愿意多打新曲，属于发展均衡的玩家。"),
    (("peak", "precision"), "绝活爆发型", "有一手准确的拿手曲，上限突出，可以带动整体成绩。"),
    (("push", "precision"), "高难推进型", "敢打高难谱面且准度在线，正在不断抬高自己的难度上限。"),
    (("consistency", "fc_phi"), "稳健收歌型", "发挥稳定、上手就能收歌，下限很高。"),
    (("consistency", "precision"), "稳定准度型", "状态稳定、准确率扎实，属于发挥型玩家。"),
    (("breadth",), "广度探索型", "曲池很宽，愿意尝试大量谱面，下一步可以挑重点曲子精进。"),
    (("push",), "高难突破型", "愿意挑战高难谱面，正在拓展难度上限。"),
    (("peak",), "绝活爆发型", "有突出的拿手谱面，上限高于平均水平。"),
    (("fc_phi",), "收歌稳健型", "擅长把已上手的谱面收成 FC/φ。"),
    (("precision",), "准度见长型", "准确率是你的强项。"),
    (("consistency",), "稳定发挥型", "同难度下发挥稳定，下限高。"),
]


def analyze(loaded: LoadedSave, db: SongDB, player_name: str = "", now: str | None = None) -> AnalysisResult:
    entries = loaded.entries
    b19 = compute_b19(entries)
    rated = [e for e in entries if e.constant is not None and e.acc >= 70.0]
    R = b19.rks

    dims = compute_dimensions(entries, b19, db)
    ordered = sorted(dims, key=lambda d: -d.score)
    strengths = ordered[:2]
    weaknesses = list(reversed(ordered[-2:]))

    persona, persona_desc = "均衡发展型", "各项能力较为均衡，按推荐逐步积累即可。"
    strong_keys = {d.key for d in ordered[:2]}
    for keys, title, desc in PERSONA_RULES:
        if all(k in strong_keys for k in keys):
            persona, persona_desc = title, desc
            break

    counts = {
        "records": len(entries),
        "known": sum(1 for e in entries if e.known),
        "played": len(rated),                                  # acc >= 70 的有效成绩
        "attempted": sum(1 for e in entries if e.acc < 70.0),   # 低于 70% 不算分的记录
        "fc": sum(1 for e in entries if (e.fc or e.is_phi) and e.acc >= 70.0),
        "phi": sum(1 for e in entries if e.is_phi and e.constant is not None),
        "songs": len({e.song_id for e in entries if e.known}),
        "charts_total": sum(1 for _ in db.iter_charts()),
        "songs_total": len(db.songs),
        "max_constant": max((e.constant or 0.0) for e in entries) if entries else 0.0,
        "max_constant_85": max((e.constant or 0.0 for e in entries if e.acc >= 85.0), default=0.0),
    }

    bands = compute_bands(entries, db)
    diff_stats = compute_diff_stats(entries, db)
    packages = compute_packages(entries, db, R)

    eligible = [p for p in packages if p.played >= 3]
    # 只玩了几首的曲包偶然性太大：有样本足够的曲包时，优先从它们里面选
    solid = [p for p in eligible if p.played >= 5] or eligible
    best_package = max(solid, key=lambda p: (p.avg_rks, p.played), default=None)
    worst_candidates = [p for p in eligible if p.name != (best_package.name if best_package else None)]
    if not worst_candidates:
        worst_candidates = eligible
    safer = [p for p in worst_candidates if p.played >= 4]
    worst_package = min(safer or worst_candidates, key=lambda p: (p.avg_rks, -p.played), default=None)

    near_phi = sorted(
        (e for e in rated if not e.is_phi and e.acc >= 98.0),
        key=lambda e: (-e.acc, -e.rks),
    )
    played_keys = {(e.song_id, e.diff) for e in entries}
    unplayed_pool = [
        (song, diff, c) for song, diff, c in db.iter_charts()
        if R - 1.0 <= c <= R + 0.5 and (song.id, diff) not in played_keys
    ]
    unplayed_pool.sort(key=lambda item: (-item[2], item[0].title))

    return AnalysisResult(
        player_name=player_name or loaded.player_name or "Phigros 玩家",
        generated_at=now or datetime.now().strftime("%Y-%m-%d %H:%M"),
        source_kind=loaded.source_kind,
        source=loaded.source,
        db=db,
        entries=entries,
        b19=b19,
        dimensions=dims,
        strengths=strengths,
        weaknesses=weaknesses,
        persona=persona,
        persona_desc=persona_desc,
        counts=counts,
        bands=bands,
        diff_stats=diff_stats,
        packages=packages,
        best_package=best_package,
        worst_package=worst_package,
        near_phi=near_phi,
        unplayed_pool=unplayed_pool,
        warnings=list(loaded.warnings),
        challenge_mode_rank=loaded.challenge_mode_rank,
    )
