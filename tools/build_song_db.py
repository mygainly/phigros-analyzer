#!/usr/bin/env python3
"""把两份社区整理的曲目资料合并成分析器使用的 data/songs.json。

数据来源
--------
1. 曲目定数 / 曲师 / 谱师表（info.csv）
   来源：https://github.com/Catrong/phi-plugin （resources/info/info.csv）
   字段：id, song, composer, illustrator, EZC, HDC, INC, ATC, EZ, HD, IN, AT
   说明：定数（难度常数）是游戏《Phigros》的事实数据，随游戏版本更新。

2. 中文曲包、别名、B 站攻略链接（songlist.json）
   来源：https://github.com/V-Wndr/Phigros_Songinfo （songlist.json）

两份资料以「曲名」做归一化匹配后合并；匹配不上的会列在输出里，方便人工补充。

用法
----
    # 用本地已下载的原始文件生成
    python tools/build_song_db.py --info info.csv --songlist songlist.json

    # 直接从 GitHub API 拉取最新原始文件（需要能访问 api.github.com）
    python tools/build_song_db.py --fetch

    # 只是检查当前 data/songs.json 是否与原始文件一致 / 看匹配情况
    python tools/build_song_db.py --info info.csv --songlist songlist.json --dry-run
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import unicodedata
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / "phigros_analyzer" / "data" / "songs.json"

INFO_URL = "https://api.github.com/repos/Catrong/phi-plugin/contents/resources/info/info.csv"
SONGLIST_URL = "https://api.github.com/repos/V-Wndr/Phigros_Songinfo/contents/songlist.json"

# 曲名略有出入、无法靠归一化匹配上的，人工指定映射：
# info.csv 的曲名 -> songlist.json 的曲名
TITLE_OVERRIDES = {
    "The Mountain Eater": "The Mountain Eater from MUSYNC",
}

DIFFS = ("EZ", "HD", "IN", "AT")


def norm_title(text: str) -> str:
    """把曲名归一化到可比较的形式：全角转半角、小写、去掉空白和标点（保留假名等所有文字）。"""
    text = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[\W_]+", "", text)


def _difficulty_distance(a: dict, b: dict) -> float:
    """比较两份难度定数的接近程度，用来在同名曲目之间消歧。"""
    total = 0.0
    for label in DIFFS:
        x, y = a.get(label), b.get(label)
        x = float(x) if isinstance(x, (int, float)) and x else None
        y = float(y) if isinstance(y, (int, float)) and y else None
        if x is None and y is None:
            continue
        if x is None or y is None:
            total += 10.0
        else:
            total += abs(x - y)
    return total


def fetch_github_file(url: str) -> bytes:
    """通过 GitHub API 下载文件（raw.githubusercontent.com 在部分网络环境下不可达）。"""
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github.raw"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
    # 某些情况下 API 返回的是 JSON + base64，做个兜底
    if data[:1] in (b"{", b"["):
        try:
            obj = json.loads(data.decode("utf-8"))
            if isinstance(obj, dict) and "content" in obj:
                return base64.b64decode(obj["content"])
        except (ValueError, UnicodeDecodeError):
            pass
    return data


def load_info(text: str) -> list[dict]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise ValueError("info.csv 为空")
    header = lines[0].split("\t")
    expected = ["id", "song", "composer", "illustrator", "EZC", "HDC", "INC", "ATC", "EZ", "HD", "IN", "AT"]
    if header[: len(expected)] != expected:
        raise ValueError(f"info.csv 表头不符合预期: {header}")
    songs = []
    for ln in lines[1:]:
        cols = ln.split("\t")
        cols += [""] * (len(expected) - len(cols))
        (sid, song, composer, illustrator,
         ezc, hdc, inc, atc, ez, hd, inn, at) = cols[: len(expected)]
        difficulty = {}
        for label, raw in zip(DIFFS, (ez, hd, inn, at)):
            raw = raw.strip()
            difficulty[label] = float(raw) if raw else None
        songs.append({
            "id": sid.strip(),
            "title": song.strip(),
            "composer": composer.strip(),
            "illustrator": illustrator.strip(),
            "charters": {"EZ": ezc.strip(), "HD": hdc.strip(), "IN": inc.strip(), "AT": atc.strip()},
            "difficulty": difficulty,
        })
    return songs


def load_songlist(text: str) -> list[dict]:
    data = json.loads(text)
    if isinstance(data, dict) and "data" in data:
        data = data["data"]
    if not isinstance(data, list):
        raise ValueError("songlist.json 结构不符合预期")
    return data


def build(info_text: str, songlist_text: str) -> tuple[dict, list[str], list[str]]:
    info_songs = load_info(info_text)
    extras = load_songlist(songlist_text)

    by_norm: dict[str, list[dict]] = {}
    for item in extras:
        by_norm.setdefault(norm_title(str(item.get("标题", ""))), []).append(item)

    matched_extras: set[int] = set()
    missing_extra: list[str] = []
    songs = []
    for s in info_songs:
        title = TITLE_OVERRIDES.get(s["title"], s["title"])
        candidates = [e for e in by_norm.get(norm_title(title), []) if id(e) not in matched_extras]
        extra = None
        if candidates:
            # 同名曲目（如 Another Me 有两首）按定数最接近的那条配对
            def distance(e: dict) -> float:
                d = e.get("难度") or {}
                other = {k.upper(): v for k, v in d.items()}
                return _difficulty_distance(s["difficulty"], other)

            extra = min(candidates, key=distance)
        package = ""
        aliases: list[str] = []
        guide: dict[str, str] = {}
        bpm = None
        if extra is not None:
            matched_extras.add(id(extra))
            package = str(extra.get("曲包", "") or "").strip()
            aliases = [str(a).strip() for a in (extra.get("别称") or []) if str(a).strip()]
            guide = {k.lower(): str(v).strip() for k, v in (extra.get("攻略链接") or {}).items() if str(v).strip()}
            if extra.get("bpm"):
                bpm = extra.get("bpm")
        else:
            missing_extra.append(s["title"])
        item = dict(s)
        item["package"] = package or "未归类"
        item["aliases"] = aliases
        item["guide"] = guide
        if bpm:
            item["bpm"] = bpm
        songs.append(item)

    unused = [str(e.get("标题", "")) for e in extras if id(e) not in matched_extras]

    db = {
        "schema": 1,
        "updated": date.today().isoformat(),
        "sources": [
            {"name": "曲目定数/曲师/谱师表 info.csv", "url": "https://github.com/Catrong/phi-plugin"},
            {"name": "中文曲包/别名/攻略链接 songlist.json", "url": "https://github.com/V-Wndr/Phigros_Songinfo"},
        ],
        "note": "曲目名称、定数等事实数据整理自社区，版权归 Pigeon Games 及各曲师所有；本文件仅用于非商业的成绩分析。",
        "song_count": len(songs),
        "songs": songs,
    }
    return db, missing_extra, unused


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--info", help="本地 info.csv 路径")
    parser.add_argument("--songlist", help="本地 songlist.json 路径")
    parser.add_argument("--fetch", action="store_true", help="从 GitHub API 下载最新原始文件")
    parser.add_argument("--out", default=str(OUT_PATH), help="输出路径（默认 phigros_analyzer/data/songs.json）")
    parser.add_argument("--dry-run", action="store_true", help="只检查，不写文件")
    args = parser.parse_args(argv)

    if args.fetch:
        if not (args.info and args.songlist):
            print("正在从 GitHub API 拉取 info.csv 与 songlist.json ...", file=sys.stderr)
        info_text = (Path(args.info).read_text(encoding="utf-8-sig")
                     if args.info else fetch_github_file(INFO_URL).decode("utf-8-sig"))
        songlist_text = (Path(args.songlist).read_text(encoding="utf-8-sig")
                         if args.songlist else fetch_github_file(SONGLIST_URL).decode("utf-8-sig"))
    else:
        if not (args.info and args.songlist):
            parser.error("需要同时提供 --info 与 --songlist，或使用 --fetch")
        info_text = Path(args.info).read_text(encoding="utf-8-sig")
        songlist_text = Path(args.songlist).read_text(encoding="utf-8-sig")

    db, missing_extra, unused = build(info_text, songlist_text)
    print(f"曲目总数: {db['song_count']}")
    print(f"有中文曲包/别名资料: {db['song_count'] - len(missing_extra)}")
    if missing_extra:
        print(f"未匹配到 songlist.json 的曲目 ({len(missing_extra)}): {', '.join(missing_extra)}")
    if unused:
        print(f"songlist.json 中未用到的条目 ({len(unused)}): {', '.join(unused)}")

    if not args.dry_run:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(db, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
