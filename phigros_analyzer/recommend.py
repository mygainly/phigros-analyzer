"""练习推荐：根据账号数据，导出「现在最值得练的曲子」并估算 RKS 收益。

思路
----
1. 用玩家自己的成绩拟合一条「定数 → 达成率」曲线：在定数 c 的谱面上，玩家通常能
   打出多少达成率 eff（eff = 单曲 RKS / 定数，100% 即 φ）。
2. 对曲库里的每个谱面，按它的定数给出一个「现实可达」的目标成绩：
   * 已经接近满分（达成率 ≥ 93%）的谱面 → 目标直接定成 φ
   * 其它已玩谱面 / 未玩谱面 → 目标 = 个人曲线 + 一点上浮（达到自己发挥较好的水平）
   * 低于个人曲线的已玩谱面 → 目标 = 回到个人平均水平
3. 把这个目标代入 RKS 公式精确重算一遍，得到「预计 RKS 提升」；
   再用当前最弱的维度加权，排出优先级。

注意：所有「预计提升」都是基于个人曲线的估算，只是练习方向的参考，不是保证。
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass
from pathlib import Path

from .analysis import AnalysisResult, _linfit
from .rating import accuracy_for_eff, compute_b19
from .records import PlayEntry, RawScore, make_entry, score_from_accuracy
from .songs import SongDB

CATEGORY_NAMES = {
    "near_phi": "收歌·冲φ",
    "push_played": "推分·已玩谱面",
    "pool_fill": "补池·同水平新曲",
    "fix_weak": "补齐·低于自身水平",
    "advance": "越级·高难挑战",
}

# 各弱项维度对应的优先类别（加一点优先级权重）
WEAK_BONUS = {
    "precision": {"near_phi": 0.004, "push_played": 0.003},
    "fc_phi": {"near_phi": 0.006, "push_played": 0.002},
    "breadth": {"pool_fill": 0.005, "advance": 0.002},
    "consistency": {"fix_weak": 0.005},
    "peak": {"push_played": 0.002, "advance": 0.003},
    "push": {"advance": 0.005, "pool_fill": 0.001},
}

# 类别基础权重（同等 RKS 收益时优先推荐更稳的提分方式）
BASE_BONUS = {
    "near_phi": 0.003,
    "push_played": 0.001,
    "pool_fill": 0.0015,
    "fix_weak": 0.0,
    "advance": 0.0,
}


@dataclass
class Recommendation:
    category: str
    song_id: str
    title: str
    composer: str
    package: str
    diff: str
    constant: float
    current_acc: float | None
    current_score: int | None
    current_rating: str
    current_rks: float
    target_acc: float
    target_label: str
    target_rks: float
    gain: float
    reason: str
    guide: str = ""
    priority: float = 0.0
    rank: int = 0

    @property
    def category_name(self) -> str:
        return CATEGORY_NAMES.get(self.category, self.category)

    @property
    def chart_key(self) -> str:
        return f"{self.song_id}|{self.diff}"


@dataclass
class CurveModel:
    """个人「定数 → 达成率」模型。"""
    slope: float
    intercept: float
    sigma: float          # 残差标准差
    n: int
    fallback: bool = False

    def predict(self, constant: float) -> float:
        return max(0.15, min(0.985, self.intercept + self.slope * constant))

    @property
    def uplift(self) -> float:
        """「发挥较好」时相对平均水平的达成率上浮量。"""
        return max(0.03, min(0.075, 0.75 * self.sigma + 0.025))


def fit_curve(entries: list[PlayEntry], rks: float) -> CurveModel:
    """用玩家的成绩拟合达成率曲线（定数范围取 RKS-3 以上）。"""
    rated = [e for e in entries if e.constant is not None and e.acc >= 70.0]
    data = [(e.constant, e.eff or 0.0) for e in rated if (e.constant or 0.0) >= rks - 3.0]
    if len(data) < 6:
        data = [(e.constant, e.eff or 0.0) for e in rated]
    if len(data) >= 3:
        xs = [x for x, _ in data]
        ys = [y for _, y in data]
        a, b = _linfit(xs, ys)
        if b > 0:  # 正常情况斜率应为负；样本太少时可能出现正斜率，强制压平
            b = 0.0
            a = sum(ys) / len(ys)
        residuals = [y - (a + b * x) for x, y in data]
        sigma = math.sqrt(sum(r * r for r in residuals) / len(residuals))
        return CurveModel(slope=b, intercept=a, sigma=sigma, n=len(data))
    # 成绩太少：退化成一个保守的经验模型（在 RKS 附近约 90% 达成率）
    anchor = rks if rks > 0 else 8.0
    return CurveModel(slope=-0.045, intercept=0.90 + 0.045 * anchor, sigma=0.05, n=len(data), fallback=True)


def _simulate_gain(entries: list[PlayEntry], base_rks: float, override: PlayEntry) -> tuple[float, float]:
    """把一条成绩替换成 override 后重新计算 RKS，返回 (新 RKS, 提升值)。"""
    key = (override.song_id, override.diff)
    new_entries = [e for e in entries if (e.song_id, e.diff) != key]
    new_entries.append(override)
    new_rks = compute_b19(new_entries).rks
    return new_rks, max(0.0, new_rks - base_rks)


def _make_override(song_id: str, diff: str, acc: float, db: SongDB, fc: bool) -> PlayEntry:
    acc = round(min(100.0, max(0.0, acc)), 2)
    is_phi = acc >= 100.0
    score = 1_000_000 if is_phi else score_from_accuracy(acc)
    return make_entry(RawScore(song_ref=song_id, diff=diff, score=score, acc=acc, fc=fc or is_phi), db)


def recommend(analysis: AnalysisResult, top_n: int = 10) -> list[Recommendation]:
    """生成全部练习推荐（已按优先级排序并填好 rank）。"""
    entries = analysis.entries
    db = analysis.db
    b19 = analysis.b19
    R = b19.rks
    if R <= 0 or not b19.best19:
        return []

    model = fit_curve(entries, R)
    uplift = model.uplift
    current: dict[tuple[str, str], PlayEntry] = {(e.song_id, e.diff): e for e in entries}

    weak_keys = [d.key for d in analysis.weaknesses]
    bonus_for: dict[str, float] = {}
    for cat, weight in BASE_BONUS.items():
        bonus_for[cat] = weight
    for key in weak_keys:
        for cat, weight in WEAK_BONUS.get(key, {}).items():
            bonus_for[cat] = bonus_for.get(cat, 0.0) + weight

    out: dict[str, Recommendation] = {}

    def add(rec: Recommendation) -> None:
        old = out.get(rec.chart_key)
        if old is None or rec.gain > old.gain or (rec.gain == old.gain and rec.priority > old.priority):
            out[rec.chart_key] = rec

    for song, diff, c in db.iter_charts():
        entry = current.get((song.id, diff))
        played = entry is not None and entry.acc >= 70.0
        is_phi = bool(entry and entry.is_phi)
        cur_acc = entry.acc if entry else None
        cur_score = entry.score if entry else None
        cur_rating = entry.rating if entry else "未游玩"
        cur_rks = entry.rks if played else 0.0
        cur_eff = (entry.eff or 0.0) if played else None
        guide = song.guide_url(diff)
        base = dict(
            song_id=song.id, title=song.title, composer=song.composer, package=song.package,
            diff=diff, constant=c, current_acc=cur_acc, current_score=cur_score,
            current_rating=cur_rating, current_rks=cur_rks, guide=guide,
        )

        # 离当前 RKS 越远的高难谱面，个人曲线的外推越不可靠，上浮幅度也越小
        uplift_factor = max(0.30, 1.0 - 0.35 * max(0.0, c - R))

        # 1. 收歌·冲 φ：已接近满分的谱面
        if played and not is_phi and cur_eff is not None and cur_eff >= 0.945:
            ov = _make_override(song.id, diff, 100.0, db, fc=True)
            _, gain = _simulate_gain(entries, R, ov)
            fc_note = "" if (entry and entry.fc) else "，且尚未 FC"
            reason = f"达成率 {cur_eff * 100:.1f}%（准确率 {cur_acc:.2f}%）{fc_note}，距 φ 只差 {100.0 - (cur_acc or 0):.2f}%"
            if gain > 0:
                reason += f"；收下 φ 可 +{gain:.3f} RKS"
            else:
                reason += "；收下可稳固曲池，但暂时挤不进 B19"
            rec = Recommendation(category="near_phi", target_acc=100.0, target_label="推至 φ（100%）",
                                 target_rks=c, gain=gain, reason=reason, **base)
            rec.priority = gain + bonus_for.get("near_phi", 0.0)
            add(rec)

        # 2. 推分·已玩谱面：低于个人曲线或还有上浮空间
        if played and not is_phi and cur_eff is not None and cur_eff < 0.945 and c <= R + 1.0:
            target_eff = min(0.999, model.predict(c) + uplift * uplift_factor)
            if target_eff >= cur_eff + 0.015:
                target_acc = accuracy_for_eff(target_eff)
                ov = _make_override(song.id, diff, target_acc, db, fc=bool(entry and entry.fc))
                _, gain = _simulate_gain(entries, R, ov)
                norm_acc = accuracy_for_eff(model.predict(c))
                gap = norm_acc - (cur_acc or 0.0)
                if gap > 2.0:
                    reason = (f"当前准确率 {cur_acc:.2f}%，比你的同定数平均水平（约 {norm_acc:.1f}%）低 {gap:.1f}%；"
                              f"打回 {target_acc:.1f}% 预计 +{gain:.3f} RKS")
                else:
                    reason = (f"当前准确率 {cur_acc:.2f}%；发挥好一些可到 {target_acc:.1f}%，"
                              f"预计 +{gain:.3f} RKS")
                rec = Recommendation(category="push_played", target_acc=target_acc,
                                     target_label=f"推至 {target_acc:.1f}%",
                                     target_rks=c * target_eff, gain=gain, reason=reason, **base)
                rec.priority = gain + bonus_for.get("push_played", 0.0)
                add(rec)

        # 3. 低于自身水平的已玩谱面（就算暂时进不了 B19，也值得重练）
        if played and not is_phi and cur_eff is not None:
            pred = model.predict(c)
            if cur_eff <= pred - 0.05 and (entry.acc >= 70.0) and R - 2.0 <= c <= R + 0.6:
                target_eff = min(0.985, max(pred, cur_eff + 0.02))
                target_acc = accuracy_for_eff(target_eff)
                ov = _make_override(song.id, diff, target_acc, db, fc=bool(entry and entry.fc))
                _, gain = _simulate_gain(entries, R, ov)
                cur_a = cur_acc or 0.0
                reason = (f"准确率 {cur_a:.2f}%，比你的同定数平均水平（约 {accuracy_for_eff(pred):.1f}%）"
                          f"低 {accuracy_for_eff(pred) - cur_a:.1f}%，属于明显偏科/苦手谱面")
                if gain > 0:
                    reason += f"；打回平均可 +{gain:.3f} RKS"
                rec = Recommendation(category="fix_weak", target_acc=target_acc,
                                     target_label=f"回到个人平均水平 {target_acc:.1f}%",
                                     target_rks=c * target_eff, gain=gain, reason=reason, **base)
                rec.priority = gain + bonus_for.get("fix_weak", 0.0)
                add(rec)

        # 4. 补池 / 5. 越级：未游玩或未达标的谱面
        if not played:
            if R - 1.0 <= c <= R + 0.8:
                target_eff = min(0.985, model.predict(c) + uplift * uplift_factor)
                target_acc = accuracy_for_eff(target_eff)
                if target_acc >= 80.0:
                    ov = _make_override(song.id, diff, target_acc, db, fc=False)
                    _, gain = _simulate_gain(entries, R, ov)
                    reason = (f"尚未游玩；按你的水平预计可打出约 {target_acc:.1f}%，"
                              f"单曲 RKS 约 {c * target_eff:.2f}")
                    if gain > 0:
                        reason += f"，若能发挥到 {target_acc:.1f}% 可 +{gain:.3f} RKS"
                    else:
                        reason += "（略低于 B19 门槛，适合当作热身/收歌）"
                    rec = Recommendation(category="pool_fill", target_acc=target_acc,
                                         target_label=f"首通目标 {target_acc:.1f}%",
                                         target_rks=c * target_eff, gain=gain, reason=reason, **base)
                    rec.priority = gain + bonus_for.get("pool_fill", 0.0)
                    add(rec)
            elif R + 0.8 < c <= R + 1.8:
                norm_eff = min(0.985, model.predict(c))
                norm_acc = accuracy_for_eff(norm_eff)
                if norm_acc >= 70.0:
                    ov = _make_override(song.id, diff, norm_acc, db, fc=False)
                    _, gain = _simulate_gain(entries, R, ov)
                    reason = (f"越级挑战（定数高于当前 RKS {c - R:+.1f}）；"
                              f"按你的水平预计能打到约 {norm_acc:.1f}%")
                    if gain > 0:
                        reason += f"，达到可 +{gain:.3f} RKS"
                    rec = Recommendation(category="advance", target_acc=norm_acc,
                                         target_label=f"越级练习，目标 {norm_acc:.1f}%",
                                         target_rks=c * norm_eff, gain=gain, reason=reason, **base)
                    rec.priority = gain + bonus_for.get("advance", 0.0)
                    add(rec)

    recs = sorted(out.values(), key=lambda r: (-r.priority, -r.gain, -r.constant, r.title))
    for i, r in enumerate(recs, 1):
        r.rank = i
    return recs


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

CSV_HEADERS = [
    "排名", "类别", "曲名", "曲师", "难度", "定数", "当前准确率(%)", "当前分数", "当前评级",
    "当前单曲RKS", "目标准确率(%)", "目标说明", "目标单曲RKS", "预计RKS提升", "推荐理由", "攻略链接",
]


def _rec_row(r: Recommendation) -> list:
    return [
        r.rank, r.category_name, r.title, r.composer, r.diff, f"{r.constant:.1f}",
        f"{r.current_acc:.2f}" if r.current_acc is not None else "",
        r.current_score if r.current_score is not None else "",
        r.current_rating,
        f"{r.current_rks:.3f}" if r.current_rks else "",
        f"{r.target_acc:.2f}",
        r.target_label,
        f"{r.target_rks:.3f}",
        f"{r.gain:.4f}",
        r.reason,
        r.guide,
    ]


def to_csv(recs: list[Recommendation]) -> str:
    """导出 CSV 文本（带 BOM，方便 Excel 直接打开中文）。"""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    for r in recs:
        writer.writerow(_rec_row(r))
    return "\ufeff" + buf.getvalue()


def to_markdown(recs: list[Recommendation], analysis: AnalysisResult, top_n: int = 10) -> str:
    """导出 Markdown 文本：今日推荐 Top N + 按类别分组的完整清单。"""
    lines: list[str] = []
    lines.append(f"# Phigros 练习推荐 · {analysis.player_name}")
    lines.append("")
    lines.append(f"- 生成时间：{analysis.generated_at}")
    lines.append(f"- 当前 RKS：**{analysis.b19.rks:.3f}**（B19 门槛 {analysis.b19.cutoff:.2f}）")
    if analysis.weaknesses:
        weak = "、".join(f"{d.name}（{d.score:.0f} 分）" for d in analysis.weaknesses)
        lines.append(f"- 当前短板：{weak}")
    lines.append("")

    def table(rows: list[Recommendation]) -> list[str]:
        out = [
            "| 排名 | 类别 | 曲名 | 难度 | 定数 | 当前 | 目标 | 预计 RKS 提升 | 推荐理由 |",
            "| ---: | --- | --- | --- | ---: | --- | --- | ---: | --- |",
        ]
        for r in rows:
            cur = f"{r.current_acc:.2f}% {r.current_rating}" if r.current_acc is not None else "未游玩"
            gain = f"+{r.gain:.3f}" if r.gain > 0 else "—"
            out.append(
                f"| {r.rank} | {r.category_name} | {r.title} | {r.diff} | {r.constant:.1f} "
                f"| {cur} | {r.target_label} | {gain} | {r.reason} |"
            )
        return out

    lines.append(f"## 今日推荐 Top {min(top_n, len(recs))}")
    lines.append("")
    lines.extend(table(recs[:top_n]))
    lines.append("")
    lines.append("## 全部分类推荐")
    lines.append("")
    for cat, name in CATEGORY_NAMES.items():
        group = [r for r in recs if r.category == cat]
        if not group:
            continue
        lines.append(f"### {name}（{len(group)}）")
        lines.append("")
        lines.extend(table(group[:30]))
        if len(group) > 30:
            lines.append("")
            lines.append(f"*其余 {len(group) - 30} 首见 recommendations.csv*")
        lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("> 预计 RKS 提升是根据你自己的成绩曲线估算的练习方向参考，并非保证。")
    lines.append("")
    return "\n".join(lines)


def write_exports(recs: list[Recommendation], analysis: AnalysisResult, out_dir: str | Path,
                  top_n: int = 10) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "recommendations.csv"
    md_path = out_dir / "recommendations.md"
    csv_path.write_text(to_csv(recs), encoding="utf-8")
    md_path.write_text(to_markdown(recs, analysis, top_n), encoding="utf-8")
    return {"csv": csv_path, "markdown": md_path}
