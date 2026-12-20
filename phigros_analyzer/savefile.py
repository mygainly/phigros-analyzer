"""Phigros 备份存档（zip）的解密与二进制解析。

存档 zip 内包含若干条目：``gameRecord``、``gameProgress``、``gameKey``、
``settings``、``user``。每个条目都是「1 字节版本号 + AES-256-CBC 密文」，
解密后的内容是游戏自己的二进制结构（小端序）。

这里实现的是只读解析：
* ``gameRecord`` —— 每首曲子各难度的最高成绩（分析的核心数据）
* ``user``       —— 玩家昵称、签名、头像等
* ``gameProgress`` —— 课题模式段位等进度信息（解析失败不影响主流程）

二进制读取约定（与游戏一致）：
* ``byte`` 1 字节、``short`` 2 字节、``int`` 4 字节、``float`` 4 字节，均为小端
* ``varshort`` 变长整数：最高位为 1 表示后跟第二个字节（首字节低 7 位 + 次字节 << 7）
* ``string`` = varshort 字节长度 + UTF-8 内容
* 多个 ``bool`` 会打包进同一个字节（低位在前）
"""

from __future__ import annotations

import io
import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .crypto import CryptoError, decrypt_entry, encrypt_entry

DIFF_LABELS = ("EZ", "HD", "IN", "AT")

# 各条目对应的存档版本号（游戏目前使用的值）。仅用于生成存档时的写入。
SAVE_VERSIONS = {
    "gameRecord": 1,
    "gameProgress": 3,
    "gameKey": 2,
    "settings": 1,
    "user": 1,
}


class SaveFormatError(ValueError):
    """存档内容不符合预期格式。"""


# ---------------------------------------------------------------------------
# 二进制读取
# ---------------------------------------------------------------------------

class BinaryReader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def remaining(self) -> int:
        return len(self.data) - self.pos

    def read(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise SaveFormatError(f"数据提前结束（需要 {n} 字节，位置 {self.pos}/{len(self.data)}）")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def byte(self) -> int:
        return self.read(1)[0]

    def short(self) -> int:
        return struct.unpack("<H", self.read(2))[0]

    def int32(self) -> int:
        return struct.unpack("<i", self.read(4))[0]

    def uint32(self) -> int:
        return struct.unpack("<I", self.read(4))[0]

    def float32(self) -> float:
        return struct.unpack("<f", self.read(4))[0]

    def varshort(self) -> int:
        first = self.byte()
        if first & 0x80:
            second = self.byte()
            return (first & 0x7F) + (second << 7)
        return first

    def string(self) -> str:
        length = self.varshort()
        if length == 0:
            return ""
        return self.read(length).decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class RawLevel:
    """某一首曲目在单个难度上的最好成绩。"""
    score: int
    accuracy: float  # 百分比 0~100


@dataclass
class RawRecord:
    """gameRecord 里的一条记录（一首曲子，最多 4 个难度）。"""
    key: str                    # 存档内的键，例如 "Glaciaxion.SunsetRay.0"
    levels: list[RawLevel | None] = field(default_factory=list)  # 下标 0..3 = EZ/HD/IN/AT
    fc_mask: int = 0            # 第 i 位为 1 表示难度 i 达成 Full Combo
    exist_mask: int = 0         # 第 i 位为 1 表示难度 i 有成绩数据

    @property
    def song_id(self) -> str:
        """去掉结尾的版本后缀（通常是 ".0"），得到曲目 id。"""
        return strip_record_suffix(self.key)


@dataclass
class SaveData:
    """一份解析完成的存档。"""
    records: list[RawRecord] = field(default_factory=list)
    user: dict = field(default_factory=dict)
    progress: dict = field(default_factory=dict)
    source: str = ""
    versions: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def strip_record_suffix(key: str) -> str:
    """存档里的曲目键形如 ``SongsId.0``，去掉末尾的 ``.数字`` 后缀。"""
    return re.sub(r"\.\d+$", "", key.strip())


# ---------------------------------------------------------------------------
# gameRecord 解析
# ---------------------------------------------------------------------------

def parse_game_record(plain: bytes) -> list[RawRecord]:
    """解析解密后的 gameRecord 二进制。"""
    reader = BinaryReader(plain)
    try:
        count = reader.varshort()
    except SaveFormatError as exc:
        raise SaveFormatError(f"gameRecord 为空或已损坏：{exc}") from exc
    if count > 20000:
        raise SaveFormatError(f"gameRecord 记录数异常（{count}），可能不是有效的存档")

    records: list[RawRecord] = []
    for _ in range(count):
        key = reader.string()
        body_len = reader.byte()
        body_start = reader.pos
        body_end = body_start + body_len
        if body_end > len(plain):
            # 长度字段损坏时尽量按顺序读完当前这条
            body_end = len(plain)

        exist_mask = reader.byte()
        fc_mask = reader.byte()
        levels: list[RawLevel | None] = [None, None, None, None]
        for diff_index in range(4):
            if not (exist_mask & (1 << diff_index)):
                continue
            if reader.pos + 8 > body_end:
                # 记录被截断：保留已读到的部分
                levels = [None, None, None, None]
                break
            score = reader.uint32()
            acc = reader.float32()
            levels[diff_index] = RawLevel(score=score, accuracy=acc)

        # 块长度字段用于跳过未来版本可能追加的未知尾部字节
        reader.pos = body_end
        records.append(RawRecord(key=key, levels=levels, fc_mask=fc_mask, exist_mask=exist_mask))

    return records


# ---------------------------------------------------------------------------
# user / gameProgress 解析
# ---------------------------------------------------------------------------

def parse_user(plain: bytes) -> dict:
    """解析解密后的 user 二进制：显示 ID 开关 + 签名 + 头像 + 背景。"""
    reader = BinaryReader(plain)
    flags = reader.byte()  # 多个 bool 打包在同一字节，最低位是 showPlayerId
    return {
        "show_player_id": bool(flags & 1),
        "self_intro": reader.string(),
        "avatar": reader.string(),
        "background": reader.string(),
    }


def parse_progress(plain: bytes) -> dict:
    """解析 gameProgress 的前半部分（课题模式段位等）。失败时抛 SaveFormatError。"""
    reader = BinaryReader(plain)
    flags = reader.byte()  # isFirstRun, legacyChapterFinished, ... 四个 bool 打包
    completed = reader.string()
    song_update_info = reader.byte()
    challenge_mode_rank = reader.short()
    return {
        "is_first_run": bool(flags & 1),
        "completed": completed,
        "song_update_info": song_update_info,
        "challenge_mode_rank": challenge_mode_rank,
    }


# ---------------------------------------------------------------------------
# 写入（用于测试与生成示例存档）
# ---------------------------------------------------------------------------

class BinaryWriter:
    def __init__(self):
        self.buf = bytearray()

    def byte(self, value: int) -> None:
        self.buf.append(value & 0xFF)

    def short(self, value: int) -> None:
        self.buf += struct.pack("<H", value & 0xFFFF)

    def int32(self, value: int) -> None:
        self.buf += struct.pack("<i", value)

    def uint32(self, value: int) -> None:
        self.buf += struct.pack("<I", value)

    def float32(self, value: float) -> None:
        self.buf += struct.pack("<f", value)

    def varshort(self, value: int) -> None:
        if value < 0 or value > 0x7FFF:
            raise ValueError("varshort 超出范围")
        if value < 0x80:
            self.byte(value)
        else:
            self.byte((value & 0x7F) | 0x80)
            self.byte(value >> 7)

    def string(self, text: str) -> None:
        raw = text.encode("utf-8")
        self.varshort(len(raw))
        self.buf += raw

    def getvalue(self) -> bytes:
        return bytes(self.buf)


def write_game_record(records: list[dict]) -> bytes:
    """把记录列表写成 gameRecord 二进制。

    ``records`` 每项形如::

        {"key": "Glaciaxion.SunsetRay.0",
         "levels": {"EZ": (1000000, 100.0), "IN": (996000, 99.2)},
         "fc_mask": 0b0111}
    """
    w = BinaryWriter()
    w.varshort(len(records))
    for rec in records:
        w.string(rec["key"])
        levels = rec.get("levels", {})
        exist = 0
        body = BinaryWriter()
        for i, label in enumerate(DIFF_LABELS):
            level = levels.get(label)
            if level is not None:
                exist |= 1 << i
        fc_mask = rec.get("fc_mask", exist if rec.get("all_fc") else 0)
        body.byte(exist)
        body.byte(fc_mask)
        for label in DIFF_LABELS:
            level = levels.get(label)
            if level is not None:
                score, acc = level
                body.uint32(int(score))
                body.float32(float(acc))
        raw = body.getvalue()
        w.byte(len(raw))
        w.buf += raw
    return w.getvalue()


def write_user(show_player_id: bool = True, self_intro: str = "", avatar: str = "",
               background: str = "") -> bytes:
    w = BinaryWriter()
    w.byte(1 if show_player_id else 0)
    w.string(self_intro)
    w.string(avatar)
    w.string(background)
    return w.getvalue()


def write_progress(challenge_mode_rank: int = 0, completed: str = "") -> bytes:
    w = BinaryWriter()
    w.byte(0b1111)  # isFirstRun 等四个 bool 全为 true
    w.string(completed)
    w.byte(0)       # songUpdateInfo
    w.short(challenge_mode_rank)
    return w.getvalue()


def build_save_zip(dest: str | Path, records: list[dict], *, user: dict | None = None,
                   challenge_mode_rank: int = 0) -> Path:
    """生成一份可被本工具（以及游戏）识别的加密备份 zip。"""
    dest = Path(dest)
    entries = {
        "gameRecord": write_game_record(records),
        "user": write_user(**{k: v for k, v in (user or {}).items()
                              if k in ("show_player_id", "self_intro", "avatar", "background")}),
        "gameProgress": write_progress(challenge_mode_rank),
    }
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, plain in entries.items():
            zf.writestr(name, encrypt_entry(SAVE_VERSIONS[name], plain))
    return dest


# ---------------------------------------------------------------------------
# 读取入口
# ---------------------------------------------------------------------------

def _find_entry(names: list[str], target: str) -> str | None:
    for name in names:
        if name == target or name.rsplit("/", 1)[-1] == target:
            return name
    return None


def load_save_zip(source: str | Path | bytes | bytearray, source_label: str = "") -> SaveData:
    """读取 Phigros 备份存档 zip（文件路径或 zip 字节），解密并解析各条目。"""
    is_bytes = isinstance(source, (bytes, bytearray))
    if is_bytes:
        if not zipfile.is_zipfile(io.BytesIO(source)):
            raise SaveFormatError("下载到的内容不是有效的 zip 备份存档。")
        save = SaveData(source=source_label or "存档字节")
        try:
            zf = zipfile.ZipFile(io.BytesIO(source))
        except zipfile.BadZipFile as exc:
            raise SaveFormatError(f"无法打开 zip：{exc}") from exc
    else:
        path = Path(source)
        if not path.exists():
            raise FileNotFoundError(f"找不到存档文件：{path}")
        if not zipfile.is_zipfile(path):
            raise SaveFormatError(
                "这不是有效的 zip 备份存档。"
                "请确认传入的是 Phigros 的备份 zip，或改用 --json 传入成绩 JSON。"
            )
        save = SaveData(source=str(path))
        try:
            zf = zipfile.ZipFile(path)
        except zipfile.BadZipFile as exc:
            raise SaveFormatError(f"无法打开 zip：{exc}") from exc

    with zf:
        names = zf.namelist()
        record_name = _find_entry(names, "gameRecord")
        if record_name is None:
            raise SaveFormatError(
                "zip 里没有 gameRecord 条目，这不像是 Phigros 的备份存档"
                f"（现有条目：{', '.join(names) or '空'}）"
            )

        for entry_name, handler in (
            ("gameRecord", "records"),
            ("user", "user"),
            ("gameProgress", "progress"),
        ):
            name = _find_entry(names, entry_name)
            if name is None:
                continue
            raw = zf.read(name)
            try:
                version, plain = decrypt_entry(raw)
            except CryptoError:
                # 少数情况下备份里的条目本身就是明文（例如被其他工具解包过）
                version, plain = 0, raw
            save.versions[entry_name] = version

            if handler == "records":
                save.records = parse_game_record(plain)
            elif handler == "user":
                try:
                    save.user = parse_user(plain)
                except SaveFormatError as exc:
                    save.warnings.append(f"user 条目解析失败：{exc}")
            else:
                try:
                    save.progress = parse_progress(plain)
                except SaveFormatError as exc:
                    save.warnings.append(f"gameProgress 条目解析失败：{exc}")

    if not save.records:
        save.warnings.append("存档中没有读取到任何成绩记录")
    return save


def load_raw_game_record(path: str | Path) -> SaveData:
    """读取已经解密出来的 gameRecord 二进制文件（或 zip 解包后的该文件）。"""
    path = Path(path)
    data = path.read_bytes()
    # 如果用户传进来的其实是加密条目（首字节为版本号且后面是 16 的倍数密文），先尝试解密
    plain = data
    version = None
    if len(data) > 17 and (len(data) - 1) % 16 == 0:
        try:
            version, plain = decrypt_entry(data)
        except CryptoError:
            plain = data
    save = SaveData(source=str(path), records=parse_game_record(plain))
    if version is not None:
        save.versions["gameRecord"] = version
    if not save.records:
        save.warnings.append("文件中没有读取到任何成绩记录")
    return save
