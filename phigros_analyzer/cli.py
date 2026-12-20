"""命令行入口：读取存档 / 成绩 JSON，分析并输出报告与练习推荐。"""

from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

from . import __version__
from .analysis import analyze
from .recommend import CATEGORY_NAMES, to_csv, to_markdown, recommend
from .records import load_input
from .report import write_report
from .sample import PROFILES, demo_entries
from .songs import SongDB


def _ensure_utf8_stdio() -> None:
    """Windows 控制台默认可能是 GBK，尽量切到 UTF-8 避免中文/特殊字符报错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phigros-analyzer",
        description="分析 Phigros 账号：计算 RKS/B19、可视化优势与短板，并导出应该练习的曲子推荐。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python main.py save.zip              # 分析 Phigros 备份存档\n"
            "  python main.py examples/sample_scores.json -o out\n"
            "  python main.py --demo                # 用合成的示例账号预览效果\n"
            "  python main.py --demo --profile pushing --open\n"
        ),
    )
    parser.add_argument("input", nargs="?", help="输入文件：Phigros 备份存档 zip / 成绩 JSON / 解密后的 gameRecord")
    parser.add_argument("--demo", action="store_true", help="使用离线合成的示例账号（不需要任何存档）")
    parser.add_argument("--profile", choices=sorted(PROFILES), default="balanced", help="示例账号的玩家画像（配合 --demo）")
    parser.add_argument("--name", default="", help="显示在报告里的玩家名称")
    parser.add_argument("-o", "--output", default="out", help="输出目录（默认 out）")
    parser.add_argument("--top", type=int, default=10, help="今日推荐展示的条数（默认 10）")
    parser.add_argument("--open", action="store_true", help="生成后用浏览器打开报告")
    parser.add_argument("--quiet", action="store_true", help="不在终端打印摘要")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def run(args: argparse.Namespace) -> int:
    db = SongDB.load()

    if args.demo:
        loaded, _ = demo_entries(db, args.profile)
        if args.name:
            loaded.player_name = args.name
    elif args.input:
        try:
            loaded = load_input(args.input, db)
        except (FileNotFoundError, ValueError, OSError) as exc:
            print(f"[错误] {exc}", file=sys.stderr)
            return 2
        if args.name:
            loaded.player_name = args.name
    else:
        print("[错误] 请提供输入文件，或使用 --demo 预览示例账号。运行 --help 查看用法。", file=sys.stderr)
        return 2

    if not loaded.entries:
        print("[错误] 没有读取到任何成绩记录，请检查输入文件是否正确。", file=sys.stderr)
        return 2

    result = analyze(loaded, db)
    recs = recommend(result)
    top_n = max(1, args.top)

    out_dir = Path(args.output)
    html_path = write_report(result, recs, out_dir, top_n=top_n)
    csv_path = out_dir / "recommendations.csv"
    md_path = out_dir / "recommendations.md"
    csv_path.write_text(to_csv(recs), encoding="utf-8")
    md_path.write_text(to_markdown(recs, result, top_n=top_n), encoding="utf-8")

    if not args.quiet:
        print_summary(result, recs, top_n, html_path, csv_path, md_path)

    if args.open:
        try:
            webbrowser.open(html_path.resolve().as_uri())
        except OSError:
            pass
    return 0


def print_summary(result, recs, top_n, html_path, csv_path, md_path) -> None:
    b19 = result.b19
    c = result.counts
    line = "=" * 58
    print(line)
    print(f" Phigros 账号分析 · {result.player_name} · {result.generated_at}")
    print(line)
    print(f" RKS {b19.rks:.3f}   (B19 门槛 {b19.cutoff:.2f}，φ 加成 {b19.phi_rks:.2f})")
    print(f" 有效成绩 {c['played']} | FC {c['fc']} | φ {c['phi']} | 最高定数 {c['max_constant']:.1f} | 已玩曲目 {c['songs']}")
    print(f" 账号画像：{result.persona} —— {result.persona_desc}")
    if result.strengths:
        print(" 优势：" + "；".join(f"{d.name} {d.score:.0f} 分（{d.raw}）" for d in result.strengths))
    if result.weaknesses:
        print(" 短板：" + "；".join(f"{d.name} {d.score:.0f} 分（{d.raw}）" for d in result.weaknesses))
    if result.warnings:
        for w in result.warnings:
            print(f" [提示] {w}")
    if recs:
        print("-" * 58)
        print(f" 今日练习推荐 Top {min(top_n, len(recs))}：")
        for r in recs[:top_n]:
            gain = f"+{r.gain:.3f} RKS" if r.gain > 0 else "练手"
            cur = "未游玩" if r.current_acc is None else f"{r.current_acc:.2f}%"
            print(f"  {r.rank:>2}. [{r.category_name}] {r.title} [{r.diff} {r.constant:.1f}]  "
                  f"{cur} → {r.target_label}  ({gain})")
        counts = []
        for cat, name in CATEGORY_NAMES.items():
            n = sum(1 for r in recs if r.category == cat)
            if n:
                counts.append(f"{name} {n}")
        print(" 全部推荐：" + "，".join(counts))
    print("-" * 58)
    print(f" HTML 报告：{html_path}")
    print(f" 推荐 CSV ：{csv_path}")
    print(f" 推荐 MD  ：{md_path}")
    print(line)


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
