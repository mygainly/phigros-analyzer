"""生成自包含的 HTML 分析报告（内联 CSS / SVG / JS，不依赖任何外部资源）。

图表全部用 Python 直接生成 SVG：
* 能力六维雷达图
* 各定数段平均达成率柱状图
* 曲包表现排行横向条形图（带当前 RKS 参考线）
"""

from __future__ import annotations

import html
import math
from pathlib import Path

from . import __version__
from .analysis import AnalysisResult, Dimension
from .recommend import CATEGORY_NAMES, Recommendation

DIFF_VAR = {"EZ": "var(--diff-ez)", "HD": "var(--diff-hd)", "IN": "var(--diff-in)", "AT": "var(--diff-at)"}


def esc(text) -> str:
    return html.escape(str(text), quote=True)


def fmt_acc(acc: float | None) -> str:
    return "—" if acc is None else f"{acc:.2f}%"


# ---------------------------------------------------------------------------
# SVG 图表
# ---------------------------------------------------------------------------

def _tip_attrs(tip: str) -> str:
    return f'data-tip="{esc(tip)}" tabindex="0" role="img" aria-label="{esc(tip)}"'


def radar_svg(dims: list[Dimension], size: int = 420, height: int = 360) -> str:
    """六维能力雷达图（单序列，无需图例）。"""
    n = len(dims)
    if n < 3:
        return ""
    cx, cy = size / 2, height / 2 + 4
    radius = min(size, height) / 2 - 78

    def point(i: int, value: float) -> tuple[float, float]:
        angle = -math.pi / 2 + 2 * math.pi * i / n
        r = radius * value / 100.0
        return cx + r * math.cos(angle), cy + r * math.sin(angle)

    parts: list[str] = [f'<svg class="chart" viewBox="0 0 {size} {height}" role="group" aria-label="能力六维雷达图">']

    # 同心多边形网格 + 刻度
    for level in (25, 50, 75, 100):
        pts = " ".join(f"{point(i, level)[0]:.1f},{point(i, level)[1]:.1f}" for i in range(n))
        parts.append(f'<polygon points="{pts}" fill="none" stroke="var(--grid)" stroke-width="1"/>')
        gx, gy = point(0, level)
        parts.append(
            f'<text x="{gx + 5:.1f}" y="{gy + 4:.1f}" class="tick">{level}</text>'
        )

    # 轴线
    for i in range(n):
        x, y = point(i, 100)
        parts.append(f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{x:.1f}" y2="{y:.1f}" stroke="var(--grid)" stroke-width="1"/>')

    # 数据多边形
    poly_points = [point(i, max(0.0, min(100.0, d.score))) for i, d in enumerate(dims)]
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in poly_points)
    parts.append(f'<polygon points="{pts}" fill="var(--series-1)" fill-opacity="0.14" stroke="var(--series-1)" stroke-width="2" stroke-linejoin="round"/>')

    # 轴标签（名称 + 分数）与数据点
    for i, d in enumerate(dims):
        angle = -math.pi / 2 + 2 * math.pi * i / n
        lx = cx + (radius + 30) * math.cos(angle)
        ly = cy + (radius + 30) * math.sin(angle)
        anchor = "middle"
        if math.cos(angle) > 0.35:
            anchor = "start"
        elif math.cos(angle) < -0.35:
            anchor = "end"
        dy = 4 if abs(math.sin(angle)) < 0.5 else (0 if math.sin(angle) < 0 else 4)
        if math.sin(angle) < -0.8:
            dy = -10
        elif math.sin(angle) > 0.8:
            dy = 16
        parts.append(
            f'<text x="{lx:.1f}" y="{ly + dy:.1f}" text-anchor="{anchor}" class="axis-label">{esc(d.name)} '
            f'<tspan class="axis-score">{d.score:.0f}</tspan></text>'
        )
        px, py = poly_points[i]
        tip = f"{d.name} {d.score:.0f} 分 · {d.raw}"
        parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" fill="var(--series-1)" stroke="var(--surface-1)" stroke-width="2"/>')
        parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="14" fill="transparent" class="tip-target" {_tip_attrs(tip)}/>')

    parts.append("</svg>")
    return "".join(parts)


def band_bar_svg(analysis: AnalysisResult, width: int = 640, height: int = 280) -> str:
    """各定数段平均达成率柱状图（单序列，0~100）。"""
    bands = analysis.bands
    left, right, top, bottom = 46, 14, 26, 46
    pw = width - left - right
    ph = height - top - bottom
    base_y = top + ph

    def y_of(value: float) -> float:
        return top + ph * (1 - value / 100.0)

    n = len(bands)
    slot = pw / n
    bar_w = min(24.0, slot * 0.46)

    parts = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="group" aria-label="各定数段平均达成率柱状图">']
    # 网格与 y 轴刻度
    for tick in (0, 25, 50, 75, 100):
        y = y_of(tick)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" stroke="var(--grid)" stroke-width="1"/>')
        parts.append(f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" class="tick">{tick}</text>')
    parts.append(f'<line x1="{left}" y1="{base_y:.1f}" x2="{width - right}" y2="{base_y:.1f}" stroke="var(--axis)" stroke-width="1"/>')

    for i, b in enumerate(bands):
        cx = left + slot * (i + 0.5)
        parts.append(f'<text x="{cx:.1f}" y="{height - 18}" text-anchor="middle" class="axis-label small">{esc(b.label)}</text>')
        tip = (f"定数段 {b.label} · 已玩 {b.played}/{b.total} · FC {b.fc} · φ {b.phi}"
               + (f" · 平均达成率 {b.avg_eff * 100:.1f}% · 平均准确率 {b.avg_acc:.2f}%" if b.avg_eff is not None else " · 暂无成绩"))
        # 整列的透明热区，比柱子本身好点
        parts.append(
            f'<rect x="{cx - slot / 2:.1f}" y="{top}" width="{slot:.1f}" height="{ph}" fill="transparent" '
            f'class="tip-target" {_tip_attrs(tip)}/>'
        )
        if b.avg_eff is None:
            continue
        value = max(0.0, min(100.0, b.avg_eff * 100.0))
        y = y_of(value)
        x0 = cx - bar_w / 2
        r = 4.0
        # 顶部 4px 圆角、底部贴着基线的柱子
        d = (f"M {x0:.1f} {base_y:.1f} L {x0:.1f} {y + r:.1f} Q {x0:.1f} {y:.1f} {x0 + r:.1f} {y:.1f} "
             f"L {x0 + bar_w - r:.1f} {y:.1f} Q {x0 + bar_w:.1f} {y:.1f} {x0 + bar_w:.1f} {y + r:.1f} "
             f"L {x0 + bar_w:.1f} {base_y:.1f} Z")
        parts.append(f'<path d="{d}" fill="var(--series-1)"/>')
        parts.append(
            f'<text x="{cx:.1f}" y="{y - 7:.1f}" text-anchor="middle" class="value-label">{value:.1f}</text>'
        )

    parts.append("</svg>")
    return "".join(parts)


def short_package_name(name: str, limit: int = 13) -> str:
    """曲包名在图表纵轴上的短标签：去掉冗长的前缀，保留最有辨识度的部分。"""
    short = name.strip()
    for prefix in ("Chapter Ex-", "Chapter Ex ", "Chapter ", "Side Story "):
        if short.startswith(prefix):
            short = short[len(prefix):].strip()
            break
    if len(short) > limit:
        short = short[: limit - 1] + "…"
    return short


def package_bar_svg(analysis: AnalysisResult, top_n: int = 10, width: int = 660) -> str:
    """曲包表现排行横向条形图（平均单曲 RKS，含当前 RKS 参考线）。"""
    packages = [p for p in analysis.packages if p.played >= 3][:top_n]
    if not packages:
        return '<p class="empty">曲包数据不足（至少需要一个游玩数 ≥ 3 的曲包）。</p>'
    rks = analysis.b19.rks
    left, right, top, bottom = 178, 64, 30, 34
    row_h = 32
    bar_h = 18
    ph = row_h * len(packages)
    height = top + ph + bottom
    pw = width - left - right
    x_max = max(max(p.avg_rks for p in packages), rks) * 1.10 or 1.0

    def x_of(value: float) -> float:
        return left + pw * (value / x_max)

    parts = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="group" aria-label="曲包表现排行条形图">']

    # x 轴刻度
    tick_step = 2 if x_max > 8 else 1
    tick = 0
    while tick <= x_max:
        x = x_of(tick)
        parts.append(f'<line x1="{x:.1f}" y1="{top - 4}" x2="{x:.1f}" y2="{top + ph:.1f}" stroke="var(--grid)" stroke-width="1"/>')
        parts.append(f'<text x="{x:.1f}" y="{top + ph + 18:.1f}" text-anchor="middle" class="tick">{tick}</text>')
        tick += tick_step
    parts.append(f'<line x1="{left}" y1="{top - 4}" x2="{left}" y2="{top + ph:.1f}" stroke="var(--axis)" stroke-width="1"/>')

    # 参考线：当前 RKS（虚线，secondary 文本色）
    rx = x_of(rks)
    parts.append(
        f'<line x1="{rx:.1f}" y1="{top - 10}" x2="{rx:.1f}" y2="{top + ph + 2:.1f}" stroke="var(--ink-2)" '
        f'stroke-width="1.5" stroke-dasharray="6 4"/>'
    )
    ref_anchor = "end" if rx > width - right - 70 else "start"
    ref_dx = -6 if ref_anchor == "end" else 6
    parts.append(
        f'<text x="{rx + ref_dx:.1f}" y="{top - 14:.1f}" text-anchor="{ref_anchor}" class="ref-label">当前 RKS {rks:.2f}</text>'
    )

    for i, p in enumerate(packages):
        cy = top + row_h * i + row_h / 2
        y0 = cy - bar_h / 2
        x1 = x_of(p.avg_rks)
        r = 4.0
        name = short_package_name(p.name)
        parts.append(f'<text x="{left - 10}" y="{cy + 4:.1f}" text-anchor="end" class="axis-label small">{esc(name)}</text>')
        if x1 - left > r:
            d = (f"M {left:.1f} {y0:.1f} L {x1 - r:.1f} {y0:.1f} Q {x1:.1f} {y0:.1f} {x1:.1f} {y0 + r:.1f} "
                 f"L {x1:.1f} {y0 + bar_h - r:.1f} Q {x1:.1f} {y0 + bar_h:.1f} {x1 - r:.1f} {y0 + bar_h:.1f} "
                 f"L {left:.1f} {y0 + bar_h:.1f} Z")
            parts.append(f'<path d="{d}" fill="var(--series-1)"/>')
        parts.append(f'<text x="{x1 + 6:.1f}" y="{cy + 4:.1f}" class="value-label">{p.avg_rks:.2f}</text>')
        tip = (f"{p.name} · 平均单曲 RKS {p.avg_rks:.2f}（较当前 RKS {p.delta:+.2f}）· 已玩 {p.played}/{p.total} · "
               f"平均达成率 {p.avg_eff * 100:.1f}% · FC/φ {p.fc}/{p.played} · φ {p.phi}")
        parts.append(
            f'<rect x="0" y="{top + row_h * i:.1f}" width="{width}" height="{row_h}" fill="transparent" '
            f'class="tip-target" {_tip_attrs(tip)}/>'
        )

    parts.append("</svg>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# HTML 片段
# ---------------------------------------------------------------------------

def diff_badge(diff: str, constant: float | None = None) -> str:
    color = DIFF_VAR.get(diff, "var(--ink-2)")
    const_txt = f" {constant:.1f}" if constant is not None else ""
    return f'<span class="diff-badge"><i style="background:{color}"></i>{esc(diff)}<b>{const_txt}</b></span>'


def dim_score_class(score: float) -> str:
    return "score-good" if score >= 75 else ("score-ok" if score >= 50 else "score-low")


def insight_card(d: Dimension, kind: str) -> str:
    if kind == "strength":
        chip = '<span class="chip good"><span class="chip-icon" aria-hidden="true">✓</span>优势</span>'
        body = d.strength
    else:
        chip = '<span class="chip warn"><span class="chip-icon" aria-hidden="true">▲</span>待提升</span>'
        body = f"{d.weakness}"
    tip = f'<p class="insight-tip"><b>练习建议：</b>{esc(d.tip)}</p>' if kind == "weakness" else ""
    return (
        f'<article class="insight {kind}">'
        f'<div class="insight-head">{chip}<h3>{esc(d.name)}</h3>'
        f'<span class="insight-score {dim_score_class(d.score)}">{d.score:.0f}<small>/100</small></span></div>'
        f'<p class="insight-body">{esc(body)}</p>'
        f'<p class="insight-raw">{esc(d.raw)}</p>{tip}'
        f'</article>'
    )


def b19_table(analysis: AnalysisResult) -> str:
    b19 = analysis.b19
    rows: list[str] = []
    for i, e in enumerate(b19.best19, 1):
        mark = ' <span class="phi-mark" title="满分 φ">φ</span>' if e.is_phi else ""
        fc = ' <span class="fc-mark">FC</span>' if (e.fc and not e.is_phi) else ""
        rows.append(
            "<tr>"
            f'<td class="num">{i}</td>'
            f'<td class="song-cell"><span class="song-title">{esc(e.title)}</span>{mark}{fc}'
            f'<span class="song-sub">{esc(e.composer)}</span></td>'
            f"<td>{diff_badge(e.diff, None)}</td>"
            f'<td class="num">{e.constant:.1f}</td>'
            f'<td class="num">{e.acc:.2f}%</td>'
            f'<td class="num">{e.score if e.score is not None else "—"}</td>'
            f'<td class="num">{esc(e.rating)}</td>'
            f'<td class="num strong">{e.rks:.3f}</td>'
            "</tr>"
        )
    phi_row = ""
    if b19.best_phi is not None:
        e = b19.best_phi
        phi_row = (
            '<tr class="phi-row"><td class="num">φ</td>'
            f'<td class="song-cell"><span class="song-title">{esc(e.title)}</span>'
            f'<span class="song-sub">{esc(e.composer)}</span></td>'
            f"<td>{diff_badge(e.diff, None)}</td>"
            f'<td class="num">{e.constant:.1f}</td><td class="num">{e.acc:.2f}%</td>'
            f'<td class="num">{e.score}</td><td class="num">φ</td>'
            f'<td class="num strong">{e.rks:.3f}</td></tr>'
        )
    return (
        '<div class="table-wrap"><table class="data b19-table">'
        '<thead><tr><th class="num">#</th><th>曲目</th><th>难度</th><th class="num">定数</th>'
        '<th class="num">准确率</th><th class="num">分数</th><th class="num">评级</th><th class="num">单曲 RKS</th></tr></thead>'
        f"<tbody>{''.join(rows)}{phi_row}</tbody></table></div>"
    )


def band_table(analysis: AnalysisResult) -> str:
    rows = []
    for b in analysis.bands:
        eff = f"{b.avg_eff * 100:.1f}%" if b.avg_eff is not None else "—"
        acc = f"{b.avg_acc:.2f}%" if b.played else "—"
        best = f"{b.best_rks:.3f}" if b.played else "—"
        rows.append(
            f'<tr><td>{esc(b.label)}</td><td class="num">{b.total}</td><td class="num">{b.played}</td>'
            f'<td class="num">{b.fc}</td><td class="num">{b.phi}</td><td class="num">{acc}</td>'
            f'<td class="num">{eff}</td><td class="num">{best}</td></tr>'
        )
    return (
        '<div class="table-wrap"><table class="data">'
        '<thead><tr><th>定数段</th><th class="num">谱面总数</th><th class="num">已游玩</th><th class="num">FC</th>'
        '<th class="num">φ</th><th class="num">平均准确率</th><th class="num">平均达成率</th><th class="num">最高单曲 RKS</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def package_table(analysis: AnalysisResult) -> str:
    rows = []
    for p in analysis.packages:
        if p.played < 1:
            continue
        rows.append(
            f'<tr><td>{esc(p.name)}</td><td class="num">{p.played}/{p.total}</td>'
            f'<td class="num">{p.avg_const:.2f}</td><td class="num">{p.avg_eff * 100:.1f}%</td>'
            f'<td class="num">{p.avg_acc:.2f}%</td><td class="num">{p.fc}/{p.played}</td>'
            f'<td class="num">{p.phi}</td><td class="num">{p.avg_rks:.2f}</td>'
            f'<td class="num">{p.delta:+.2f}</td></tr>'
        )
    return (
        '<div class="table-wrap"><table class="data">'
        '<thead><tr><th>曲包</th><th class="num">已玩/总数</th><th class="num">平均定数</th>'
        '<th class="num">平均达成率</th><th class="num">平均准确率</th><th class="num">FC/已玩</th>'
        '<th class="num">φ</th><th class="num">平均单曲 RKS</th><th class="num">较当前 RKS</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def _cur_cell(r: Recommendation) -> str:
    if r.current_acc is None:
        return '<span class="muted">未游玩</span>'
    return f'<b>{r.current_acc:.2f}%</b> <span class="muted">{esc(r.current_rating)}</span>'


def rec_table(recs: list[Recommendation], limit: int | None = None, title_col: str = "曲目") -> str:
    shown = recs if limit is None else recs[:limit]
    rows = []
    for r in shown:
        gain = f'<b class="gain">+{r.gain:.3f}</b>' if r.gain > 0 else '<span class="muted">—</span>'
        link = (f' <a class="guide-link" href="{esc(r.guide)}" target="_blank" rel="noopener noreferrer">攻略</a>'
                if r.guide else "")
        rows.append(
            "<tr>"
            f'<td class="num">{r.rank}</td>'
            f'<td><span class="cat-tag">{esc(r.category_name)}</span></td>'
            f'<td class="song-cell"><span class="song-title">{esc(r.title)}</span>{link}'
            f'<span class="song-sub">{esc(r.composer)}</span></td>'
            f"<td>{diff_badge(r.diff, r.constant)}</td>"
            f"<td>{_cur_cell(r)}</td>"
            f'<td class="target-cell">{esc(r.target_label)}</td>'
            f'<td class="num">{gain}</td>'
            f'<td class="reason-cell">{esc(r.reason)}</td>'
            "</tr>"
        )
    return (
        '<div class="table-wrap"><table class="data rec-table">'
        f'<thead><tr><th class="num">#</th><th>类别</th><th>{esc(title_col)}</th><th>难度 / 定数</th>'
        '<th>当前</th><th>目标</th><th class="num">预计 RKS</th><th>推荐理由</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


# ---------------------------------------------------------------------------
# 样式
# ---------------------------------------------------------------------------

CSS = r"""
:root { color-scheme: light dark; }
.viz-root {
  color-scheme: light;
  --surface-1: #ffffff;
  --page: #f9f9f9;
  --surface-2: #f3f4f6;
  --ink: #191919;
  --ink-2: #666666;
  --grid: #e7e7e7;
  --axis: #c2c2c2;
  --border: rgba(11, 11, 11, 0.10);
  --series-1: #257de0;
  --good: #0aac23;
  --good-text: #006c10;
  --warn: #f18a59;
  --warn-text: #b2491a;
  --diff-ez: #257de0;
  --diff-hd: #00b894;
  --diff-in: #ec4647;
  --diff-at: #6a4ce2;
  --shadow: 0 1px 2px rgba(0, 0, 0, 0.04), 0 4px 14px rgba(0, 0, 0, 0.04);
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) .viz-root {
    color-scheme: dark;
    --surface-1: #191919;
    --page: #0b0b0b;
    --surface-2: #222222;
    --ink: #efefef;
    --ink-2: #9c9c9c;
    --grid: #303030;
    --axis: #474747;
    --border: rgba(255, 255, 255, 0.10);
    --series-1: #338ced;
    --good: #0aac23;
    --good-text: #53c556;
    --warn: #f18a59;
    --warn-text: #f3a67f;
    --diff-ez: #338ced;
    --diff-hd: #00a888;
    --diff-in: #eb6263;
    --diff-at: #9887ef;
    --shadow: none;
  }
}
:root[data-theme="dark"] .viz-root {
  color-scheme: dark;
  --surface-1: #191919;
  --page: #0b0b0b;
  --surface-2: #222222;
  --ink: #efefef;
  --ink-2: #9c9c9c;
  --grid: #303030;
  --axis: #474747;
  --border: rgba(255, 255, 255, 0.10);
  --series-1: #338ced;
  --good: #0aac23;
  --good-text: #53c556;
  --warn: #f18a59;
  --warn-text: #f3a67f;
  --diff-ez: #338ced;
  --diff-hd: #00a888;
  --diff-in: #eb6263;
  --diff-at: #9887ef;
  --shadow: none;
}

* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body.viz-root {
  background: var(--page);
  color: var(--ink);
  font-family: system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
  font-size: 15px;
  line-height: 1.6;
  -webkit-font-smoothing: antialiased;
}
.topbar {
  display: flex; align-items: center; justify-content: space-between;
  max-width: 1120px; margin: 0 auto; padding: 18px 20px 6px;
}
.brand { font-weight: 700; font-size: 15px; letter-spacing: 0.02em; display: flex; align-items: center; gap: 8px; }
.brand-dot { width: 10px; height: 10px; border-radius: 50%; background: var(--series-1); display: inline-block; }
.theme-btn {
  border: 1px solid var(--border); background: var(--surface-1); color: var(--ink);
  border-radius: 999px; padding: 6px 14px; font: inherit; font-size: 13px; cursor: pointer;
}
.theme-btn:hover { background: var(--surface-2); }
main { max-width: 1120px; margin: 0 auto; padding: 10px 20px 48px; }
.card {
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 14px;
  padding: 22px 24px; margin: 16px 0; box-shadow: var(--shadow);
}
.grid-2 { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 16px; align-items: start; }
.grid-2 > .card { margin: 0; }
@media (max-width: 860px) { .grid-2 { grid-template-columns: 1fr; } }
h2 { font-size: 19px; margin: 0 0 4px; font-weight: 700; }
h3 { font-size: 15px; margin: 0; font-weight: 650; }
.sub { color: var(--ink-2); font-size: 13px; margin: 0 0 14px; }
.muted { color: var(--ink-2); }

/* Hero */
.hero { display: grid; grid-template-columns: minmax(220px, 0.9fr) minmax(0, 1.6fr); gap: 24px; align-items: center; }
@media (max-width: 760px) { .hero { grid-template-columns: 1fr; } }
.eyebrow { font-size: 12px; letter-spacing: 0.12em; text-transform: uppercase; color: var(--ink-2); font-weight: 600; }
.hero-value { font-size: 64px; font-weight: 700; line-height: 1.05; letter-spacing: -0.02em; margin: 2px 0 4px; }
.hero-meta { color: var(--ink-2); font-size: 13px; }
.hero-meta b { color: var(--ink); font-weight: 600; }
.kpi-row { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
@media (max-width: 520px) { .kpi-row { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.kpi { background: var(--surface-2); border-radius: 10px; padding: 12px 14px; min-width: 0; }
.kpi-label { font-size: 12px; color: var(--ink-2); }
.kpi-value { font-size: 22px; font-weight: 700; line-height: 1.25; margin-top: 2px; }
.kpi-sub { font-size: 12px; color: var(--ink-2); }

/* Persona */
.persona { border-left: 4px solid var(--series-1); }
.persona h2 .tag { font-size: 12px; font-weight: 600; color: var(--ink-2); margin-left: 8px; vertical-align: middle; }
.persona p { margin: 6px 0 0; }
.persona p + p { color: var(--ink-2); font-size: 14px; }

/* Charts */
.chart { width: 100%; height: auto; display: block; overflow: visible; }
.tick { fill: var(--ink-2); font-size: 11px; font-variant-numeric: tabular-nums; }
.axis-label { fill: var(--ink); font-size: 13px; font-weight: 600; }
.axis-label.small { font-size: 12px; font-weight: 500; fill: var(--ink-2); }
.axis-score { fill: var(--ink-2); font-weight: 600; font-size: 12px; }
.value-label { fill: var(--ink); font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; }
.ref-label { fill: var(--ink-2); font-size: 12px; font-weight: 600; }
.tip-target { cursor: default; outline: none; }
.tip-target:focus-visible { stroke: var(--series-1); stroke-width: 2; }
#tooltip {
  position: fixed; z-index: 50; max-width: 340px; pointer-events: none;
  background: var(--surface-1); color: var(--ink); border: 1px solid var(--border);
  border-radius: 10px; padding: 9px 12px; font-size: 13px; line-height: 1.5;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.16); opacity: 0; transform: translateY(4px);
  transition: opacity 0.12s ease, transform 0.12s ease;
}
#tooltip.show { opacity: 1; transform: translateY(0); }
.empty { color: var(--ink-2); font-size: 14px; }

/* Insights */
.insight { border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; margin-top: 12px; }
.insight-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.insight-head h3 { margin-right: auto; }
.insight-score { font-size: 20px; font-weight: 700; font-variant-numeric: tabular-nums; }
.insight-score small { font-size: 11px; font-weight: 500; color: var(--ink-2); margin-left: 1px; }
.score-good { color: var(--good-text); }
.score-ok { color: var(--ink); }
.score-low { color: var(--warn-text); }
.insight-body { margin: 8px 0 4px; font-size: 14px; }
.insight-raw { margin: 0; font-size: 12px; color: var(--ink-2); }
.insight-tip { margin: 8px 0 0; font-size: 13px; background: var(--surface-2); border-radius: 8px; padding: 8px 10px; }
.chip {
  display: inline-flex; align-items: center; gap: 4px; font-size: 12px; font-weight: 600;
  padding: 2px 9px 2px 7px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface-2);
}
.chip-icon { font-size: 11px; line-height: 1; }
.chip.good .chip-icon { color: var(--good-text); }
.chip.warn .chip-icon { color: var(--warn-text); }

/* Tables */
.table-wrap { overflow-x: auto; margin-top: 10px; }
table.data { width: 100%; border-collapse: collapse; font-size: 13.5px; }
table.data th {
  text-align: left; font-weight: 600; color: var(--ink-2); font-size: 12px;
  padding: 8px 10px; border-bottom: 1px solid var(--axis); white-space: nowrap;
}
table.data td { padding: 9px 10px; border-bottom: 1px solid var(--grid); vertical-align: middle; }
table.data tr:last-child td { border-bottom: none; }
table.data td.num, table.data th.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
table.data td.strong { font-weight: 700; }
.song-cell { min-width: 190px; }
.song-title { font-weight: 600; }
.song-sub { display: block; color: var(--ink-2); font-size: 12px; }
.phi-mark { color: var(--ink); font-weight: 700; margin-left: 4px; }
.fc-mark { font-size: 10px; font-weight: 700; letter-spacing: 0.04em; border: 1px solid var(--border); border-radius: 5px; padding: 0 4px; margin-left: 4px; color: var(--ink-2); vertical-align: 1px; }
.phi-row td { background: var(--surface-2); }
.diff-badge { display: inline-flex; align-items: center; gap: 5px; font-weight: 600; font-size: 12.5px; white-space: nowrap; }
.diff-badge i { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.diff-badge b { font-weight: 600; color: var(--ink-2); font-variant-numeric: tabular-nums; }
.cat-tag { display: inline-block; font-size: 12px; font-weight: 600; white-space: nowrap; background: var(--surface-2); border-radius: 6px; padding: 2px 8px; }
.target-cell { white-space: nowrap; }
.reason-cell { min-width: 260px; color: var(--ink-2); font-size: 12.5px; }
.gain { font-variant-numeric: tabular-nums; }
.guide-link { font-size: 12px; color: var(--series-1); margin-left: 6px; text-decoration: none; white-space: nowrap; }
.guide-link:hover { text-decoration: underline; }
details { margin-top: 12px; }
details summary { cursor: pointer; color: var(--ink-2); font-size: 13px; user-select: none; }
details summary:hover { color: var(--ink); }
.note-box { background: var(--surface-2); border-radius: 10px; padding: 12px 14px; font-size: 13px; margin: 12px 0 0; }
.note-box b { font-weight: 650; }
.cat-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin-top: 14px; }
@media (max-width: 760px) { .cat-grid { grid-template-columns: 1fr; } }
.cat-card { border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; min-width: 0; }
.cat-card h3 { font-size: 14px; display: flex; align-items: baseline; gap: 6px; }
.cat-card h3 span { color: var(--ink-2); font-weight: 500; font-size: 12px; }
.cat-card ol { margin: 8px 0 0; padding-left: 20px; font-size: 13px; }
.cat-card li { margin: 4px 0; }
.cat-card .li-meta { color: var(--ink-2); font-size: 12px; }
.cat-card .gain { font-weight: 600; }
footer { color: var(--ink-2); font-size: 12px; text-align: center; margin-top: 28px; line-height: 1.8; }
@media print {
  .topbar .theme-btn, #tooltip { display: none; }
  .card { box-shadow: none; break-inside: avoid; }
}
"""

JS = r"""
(function () {
  var root = document.documentElement;
  var btn = document.getElementById('theme-toggle');
  var saved = null;
  try { saved = localStorage.getItem('phigros-analyzer-theme'); } catch (e) {}
  if (saved === 'dark' || saved === 'light') root.setAttribute('data-theme', saved);
  function currentTheme() {
    var attr = root.getAttribute('data-theme');
    if (attr) return attr;
    return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  function syncBtn() {
    if (!btn) return;
    btn.textContent = currentTheme() === 'dark' ? '切换到浅色' : '切换到深色';
  }
  if (btn) {
    btn.addEventListener('click', function () {
      var next = currentTheme() === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-theme', next);
      try { localStorage.setItem('phigros-analyzer-theme', next); } catch (e) {}
      syncBtn();
    });
    syncBtn();
  }

  var tip = document.getElementById('tooltip');
  if (!tip) return;
  function place(x, y) {
    var pad = 14, w = tip.offsetWidth, h = tip.offsetHeight;
    var left = x + pad, top = y + pad;
    if (left + w > window.innerWidth - 8) left = x - w - pad;
    if (top + h > window.innerHeight - 8) top = y - h - pad;
    tip.style.left = Math.max(8, left) + 'px';
    tip.style.top = Math.max(8, top) + 'px';
  }
  function show(el, x, y) {
    var text = el.getAttribute('data-tip');
    if (!text) return;
    tip.textContent = text;
    tip.classList.add('show');
    place(x, y);
  }
  function hide() { tip.classList.remove('show'); }
  var targets = document.querySelectorAll('[data-tip]');
  for (var i = 0; i < targets.length; i++) {
    (function (el) {
      el.addEventListener('pointerenter', function (e) { show(el, e.clientX, e.clientY); });
      el.addEventListener('pointermove', function (e) { show(el, e.clientX, e.clientY); });
      el.addEventListener('pointerleave', hide);
      el.addEventListener('focus', function () {
        var r = el.getBoundingClientRect();
        show(el, r.left + r.width / 2, r.top + r.height / 2);
      });
      el.addEventListener('blur', hide);
    })(targets[i]);
  }
  window.addEventListener('scroll', hide, true);
})();
"""


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def build_report(analysis: AnalysisResult, recs: list[Recommendation], top_n: int = 10) -> str:
    a = analysis
    counts = a.counts
    rks = a.b19.rks

    # 优势 / 短板文字
    strengths_html = "".join(insight_card(d, "strength") for d in a.strengths)
    weaknesses_html = "".join(insight_card(d, "weakness") for d in a.weaknesses)

    strength_names = "、".join(d.name for d in a.strengths)
    weak_names = "、".join(d.name for d in a.weaknesses)
    persona_text = (f"你的突出能力是 <b>{esc(strength_names)}</b>，目前最值得补的是 <b>{esc(weak_names)}</b>。"
                    f"{esc(a.persona_desc)}")

    # 曲包洞察
    pkg_notes = []
    if a.best_package:
        p = a.best_package
        pkg_notes.append(
            f"<b>最擅长的曲包：{esc(p.name)}</b> —— 已玩 {p.played} 个谱面，平均单曲 RKS {p.avg_rks:.2f}"
            f"（比当前 RKS 高 {p.delta:+.2f}），平均达成率 {p.avg_eff * 100:.1f}%。"
        )
    if a.worst_package and a.worst_package is not a.best_package:
        p = a.worst_package
        pkg_notes.append(
            f"<b>相对薄弱的曲包：{esc(p.name)}</b> —— 已玩 {p.played} 个谱面，平均单曲 RKS {p.avg_rks:.2f}"
            f"（比当前 RKS {p.delta:+.2f}），平均达成率 {p.avg_eff * 100:.1f}%，可以多花点时间。"
        )

    # 事实型补充观察
    notes = []
    if a.near_phi:
        notes.append(
            f"有 <b>{len(a.near_phi)}</b> 个谱面准确率已达 98% 以上但还不是 φ，"
            f"其中最高的差 {100 - a.near_phi[0].acc:.2f}% 就能收下——这是最快提分的方向之一。"
        )
    if a.unplayed_pool:
        notes.append(
            f"在定数 {rks - 1:.1f} ~ {rks + 0.5:.1f} 的「可上分曲池」里还有 <b>{len(a.unplayed_pool)}</b> 个谱面从未游玩。"
        )
    if counts.get("attempted"):
        notes.append(f"另有 {counts['attempted']} 条低于 70% 准确率的记录（未计分）。")

    # 推荐分类卡片（每类展示前 3 首）
    cat_cards = []
    for cat, name in CATEGORY_NAMES.items():
        group = [r for r in recs if r.category == cat]
        if not group:
            continue
        items = []
        for r in group[:3]:
            cur = "未游玩" if r.current_acc is None else f"{r.current_acc:.2f}%"
            gain = f'<span class="gain">+{r.gain:.3f} RKS</span>' if r.gain > 0 else '<span class="muted">主要练手</span>'
            items.append(
                f"<li><b>{esc(r.title)}</b> {diff_badge(r.diff, r.constant)}"
                f'<div class="li-meta">当前 {cur} → {esc(r.target_label)} · {gain}</div></li>'
            )
        cat_cards.append(
            f'<div class="cat-card"><h3>{esc(name)} <span>共 {len(group)} 首</span></h3>'
            f'<ol>{"".join(items)}</ol></div>'
        )

    top_recs = recs[:top_n]

    warnings_html = ""
    if a.warnings:
        items = "".join(f"<li>{esc(w)}</li>" for w in a.warnings)
        warnings_html = f'<div class="note-box"><b>数据提示</b><ul style="margin:6px 0 0;padding-left:20px">{items}</ul></div>'

    source_label = {
        "save_zip": "Phigros 备份存档（zip）",
        "raw_record": "解密后的 gameRecord 二进制",
        "json": "成绩 JSON",
        "taptap": "TapTap 账号 · Phigros 云存档",
        "phi_plugin_json": "phi-plugin 风格 save.json",
        "demo": "示例账号（离线合成，非真实玩家）",
    }.get(a.source_kind, a.source_kind or "未知来源")

    dim_table_rows = "".join(
        f'<tr><td>{esc(d.name)}</td><td class="num">{d.score:.0f}</td><td>{esc(d.raw)}</td></tr>'
        for d in sorted(a.dimensions, key=lambda x: -x.score)
    )

    kpis = [
        ("有效成绩", f"{counts['played']}", f"共 {counts['records']} 条记录"),
        ("FC / φ", f"{counts['fc']} / {counts['phi']}", f"FC 率 {counts['fc'] / max(1, counts['played']) * 100:.0f}%"),
        ("最高定数", f"{counts['max_constant']:.1f}", f"通关谱面所达最高难度"),
        ("已玩曲目", f"{counts['songs']}", f"曲库共 {counts['songs_total']} 首 / {counts['charts_total']} 谱面"),
        ("B19 均值", f"{a.b19.best19_sum / max(1, len(a.b19.best19)):.2f}", f"φ 加成 {a.b19.phi_rks:.2f}"),
        ("B19 门槛", f"{a.b19.cutoff:.2f}", "第 19 名单曲 RKS"),
    ]
    kpi_html = "".join(
        f'<div class="kpi"><div class="kpi-label">{esc(label)}</div>'
        f'<div class="kpi-value">{esc(value)}</div><div class="kpi-sub">{esc(sub)}</div></div>'
        for label, value, sub in kpis
    )

    body = f"""
<header class="topbar">
  <div class="brand"><span class="brand-dot"></span>Phigros 账号分析报告</div>
  <button id="theme-toggle" class="theme-btn" type="button">切换到深色</button>
</header>
<main>
  <section class="card hero">
    <div>
      <div class="eyebrow">Ranking Score</div>
      <div class="hero-value">{rks:.3f}</div>
      <div class="hero-meta"><b>{esc(a.player_name)}</b> · 分析时间 {esc(a.generated_at)}<br>数据来源：{esc(source_label)}</div>
    </div>
    <div class="kpi-row">{kpi_html}</div>
  </section>

  <section class="card persona">
    <h2>{esc(a.persona)}<span class="tag">账号画像</span></h2>
    <p>{persona_text}</p>
    {('<div class="note-box">' + '<br>'.join(notes) + '</div>') if notes else ''}
    {warnings_html}
  </section>

  <div class="grid-2">
    <section class="card">
      <h2>能力六维</h2>
      <p class="sub">0–100 分是与当前 RKS 水平相对的画像指标（非官方数据），越靠外越强；悬停或聚焦数据点可查看原始指标。</p>
      {radar_svg(a.dimensions)}
      <details><summary>查看数据表</summary>
        <div class="table-wrap"><table class="data"><thead><tr><th>维度</th><th class="num">得分</th><th>原始指标</th></tr></thead><tbody>{dim_table_rows}</tbody></table></div>
      </details>
    </section>
    <section class="card">
      <h2>优势与短板</h2>
      <p class="sub">取自六维中得分最高与最低的两项，并给出对应的数字依据与练习建议。</p>
      {strengths_html}
      {weaknesses_html}
    </section>
  </div>

  <section class="card">
    <h2>B19 最佳成绩</h2>
    <p class="sub">单曲 RKS = 定数 × ((准确率 − 55) / 45)²；总 RKS = (B19 之和 + 最高 φ 单曲) / 20。最后一行是计入总分的 φ 加成。</p>
    {b19_table(a)}
  </section>

  <section class="card">
    <h2>各定数段表现</h2>
    <p class="sub">平均达成率 = 该分段已游玩谱面的「单曲 RKS / 定数」平均值，100% 即 φ（约合 100% 准确率），85% 约合 96.5% 准确率。</p>
    {band_bar_svg(a)}
    <details><summary>查看数据表</summary>{band_table(a)}</details>
  </section>

  <section class="card">
    <h2>曲包表现排行</h2>
    <p class="sub">只统计游玩谱面数 ≥ 3 的曲包，按「平均单曲 RKS」从高到低排列；虚线是你的当前 RKS，柱子越过虚线说明这个曲包是你的舒适区。</p>
    {package_bar_svg(a)}
    {('<div class="note-box">' + '<br>'.join(pkg_notes) + '</div>') if pkg_notes else ''}
    <details><summary>查看全部曲包数据表</summary>{package_table(a)}</details>
  </section>

  <section class="card">
    <h2>练习推荐 · 今日 Top {len(top_recs)}</h2>
    <p class="sub">用你的成绩拟合「定数 → 达成率」个人曲线，为每个谱面估算现实可达的目标准确率，并精确重算 RKS 得到「预计 RKS 提升」；
    排名综合了预计提升与当前最弱维度。全部 {len(recs)} 条推荐已导出为 CSV / Markdown。</p>
    {rec_table(top_recs)}
    <div class="cat-grid">{''.join(cat_cards)}</div>
    <div class="note-box"><b>怎么用这份推荐：</b>每天开打前先挑 2~3 首「收歌·冲φ」热身，再练 2~3 首「推分 / 补池」曲目；
    觉得枯燥时用「越级·高难挑战」换换口味。预计 RKS 提升只是基于个人曲线的估算，不代表保证。</div>
  </section>

  <footer>
    <div>由 <b>phigros-analyzer v{esc(__version__)}</b> 生成 · 非官方工具，与 Pigeon Games 无关</div>
    <div>曲目定数、曲包等数据整理自社区（phi-plugin / Phigros_Songinfo），版权归 Pigeon Games 及各曲师所有 · 本报告仅用于个人学习与练习参考</div>
  </footer>
</main>
<div id="tooltip" role="tooltip"></div>
"""

    return (
        "<!doctype html>\n"
        '<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>Phigros 账号分析报告 · {esc(a.player_name)}</title>\n"
        f"<style>{CSS}</style>\n</head>\n"
        f'<body class="viz-root">\n{body}\n<script>{JS}</script>\n</body>\n</html>\n'
    )


def write_report(analysis: AnalysisResult, recs: list[Recommendation], out_dir: str | Path,
                 filename: str = "report.html", top_n: int = 10) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / filename
    path.write_text(build_report(analysis, recs, top_n), encoding="utf-8")
    return path
