"""纯 Python 实现的 AES-256-CBC（带 PKCS#7 填充）与 Phigros 存档条目加解密。

不依赖 `cryptography` 等第三方库，方便直接 `python main.py` 运行。

Phigros 备份存档（zip）里的每个条目格式为::

    +---------+--------------------------------------+
    | version | AES-256-CBC(明文 + PKCS#7 填充)      |
    | 1 字节  | 其余全部字节                         |
    +---------+--------------------------------------+

首个字节是明文版本号，不参与加密。

AES 密钥与 IV 是社区逆向得到的固定值（所有 Phigros 存档共用），
之所以是固定值是因为游戏客户端本身需要离线解密自己的存档，并不是用户密钥。
"""

from __future__ import annotations

import base64

# AES-256 密钥（32 字节）与 CBC 初始向量（16 字节）
PHIGROS_KEY = base64.b64decode("6Jaa0qVAJZuXkZCLiOa/Ax5tIZVu+taKUN1V1nqwkks=")
PHIGROS_IV = base64.b64decode("Kk/wisgNYwcAV8WVGMgyUw==")

BLOCK_SIZE = 16


class CryptoError(ValueError):
    """解密失败（密钥不对、数据损坏或填充不合法）。"""


# ---------------------------------------------------------------------------
# AES 基础运算
# ---------------------------------------------------------------------------

def _xtime(a: int) -> int:
    a <<= 1
    if a & 0x100:
        a ^= 0x11B
    return a & 0xFF


def _gmul(a: int, b: int) -> int:
    """GF(2^8) 上的乘法（模多项式 x^8 + x^4 + x^3 + x + 1）。"""
    result = 0
    while b:
        if b & 1:
            result ^= a
        a = _xtime(a)
        b >>= 1
    return result


def _gf_inverse(x: int) -> int:
    """GF(2^8) 上的乘法逆元（0 的逆元约定为 0）。"""
    if x == 0:
        return 0
    for y in range(1, 256):
        if _gmul(x, y) == 1:
            return y
    raise AssertionError("GF(2^8) 中一定存在逆元")


def _rotl8(x: int, n: int) -> int:
    return ((x << n) | (x >> (8 - n))) & 0xFF


def _build_sbox() -> tuple[list[int], list[int]]:
    """按定义生成 AES S 盒：GF(2^8) 求逆后做仿射变换，再取逆盒。"""
    sbox = [0] * 256
    for x in range(256):
        inv = _gf_inverse(x)
        sbox[x] = inv ^ _rotl8(inv, 1) ^ _rotl8(inv, 2) ^ _rotl8(inv, 3) ^ _rotl8(inv, 4) ^ 0x63
    inv_sbox = [0] * 256
    for i, v in enumerate(sbox):
        inv_sbox[v] = i
    return sbox, inv_sbox


_SBOX, _INV_SBOX = _build_sbox()
_RCON = [0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _expand_key_256(key: bytes) -> list[list[int]]:
    """AES-256 密钥扩展，返回 (Nr+1) 个 16 字节轮密钥。"""
    if len(key) != 32:
        raise ValueError("AES-256 需要 32 字节密钥")
    nk, nr = 8, 14
    words = [list(key[i:i + 4]) for i in range(0, 32, 4)]
    for i in range(nk, 4 * (nr + 1)):
        temp = list(words[i - 1])
        if i % nk == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= _RCON[i // nk]
        elif i % nk == 4:
            temp = [_SBOX[b] for b in temp]
        words.append([a ^ b for a, b in zip(words[i - nk], temp)])
    round_keys = []
    for r in range(nr + 1):
        rk = []
        for w in words[4 * r: 4 * r + 4]:
            rk.extend(w)
        round_keys.append(rk)
    return round_keys


def _add_round_key(state: list[int], rk: list[int]) -> None:
    for i in range(16):
        state[i] ^= rk[i]


def _encrypt_block(block: bytes, round_keys: list[list[int]]) -> bytes:
    state = list(block)
    _add_round_key(state, round_keys[0])
    for rnd in range(1, 15):
        state = [_SBOX[b] for b in state]
        # ShiftRows（列主序：state[r + 4c]）
        state = [
            state[0], state[5], state[10], state[15],
            state[4], state[9], state[14], state[3],
            state[8], state[13], state[2], state[7],
            state[12], state[1], state[6], state[11],
        ]
        if rnd != 14:
            new = [0] * 16
            for c in range(4):
                a0, a1, a2, a3 = state[4 * c: 4 * c + 4]
                new[4 * c + 0] = _gmul(a0, 2) ^ _gmul(a1, 3) ^ a2 ^ a3
                new[4 * c + 1] = a0 ^ _gmul(a1, 2) ^ _gmul(a2, 3) ^ a3
                new[4 * c + 2] = a0 ^ a1 ^ _gmul(a2, 2) ^ _gmul(a3, 3)
                new[4 * c + 3] = _gmul(a0, 3) ^ a1 ^ a2 ^ _gmul(a3, 2)
            state = new
        _add_round_key(state, round_keys[rnd])
    return bytes(state)


def _decrypt_block(block: bytes, round_keys: list[list[int]]) -> bytes:
    state = list(block)
    _add_round_key(state, round_keys[14])
    for rnd in range(13, -1, -1):
        # InvShiftRows
        state = [
            state[0], state[13], state[10], state[7],
            state[4], state[1], state[14], state[11],
            state[8], state[5], state[2], state[15],
            state[12], state[9], state[6], state[3],
        ]
        state = [_INV_SBOX[b] for b in state]
        _add_round_key(state, round_keys[rnd])
        if rnd != 0:
            new = [0] * 16
            for c in range(4):
                a0, a1, a2, a3 = state[4 * c: 4 * c + 4]
                new[4 * c + 0] = _gmul(a0, 14) ^ _gmul(a1, 11) ^ _gmul(a2, 13) ^ _gmul(a3, 9)
                new[4 * c + 1] = _gmul(a0, 9) ^ _gmul(a1, 14) ^ _gmul(a2, 11) ^ _gmul(a3, 13)
                new[4 * c + 2] = _gmul(a0, 13) ^ _gmul(a1, 9) ^ _gmul(a2, 14) ^ _gmul(a3, 11)
                new[4 * c + 3] = _gmul(a0, 11) ^ _gmul(a1, 13) ^ _gmul(a2, 9) ^ _gmul(a3, 14)
            state = new
    return bytes(state)


# ---------------------------------------------------------------------------
# CBC + PKCS#7
# ---------------------------------------------------------------------------

def _pkcs7_pad(data: bytes) -> bytes:
    pad = BLOCK_SIZE - (len(data) % BLOCK_SIZE)
    return data + bytes([pad]) * pad


def _pkcs7_unpad(data: bytes) -> bytes:
    if not data or len(data) % BLOCK_SIZE != 0:
        raise CryptoError("密文长度不是 16 的正整数倍")
    pad = data[-1]
    if pad < 1 or pad > BLOCK_SIZE or data[-pad:] != bytes([pad]) * pad:
        raise CryptoError("填充不合法：密钥不匹配或存档已损坏")
    return data[:-pad]


def aes_cbc_encrypt(plaintext: bytes, key: bytes = PHIGROS_KEY, iv: bytes = PHIGROS_IV) -> bytes:
    round_keys = _expand_key_256(key)
    data = _pkcs7_pad(plaintext)
    prev = bytes(iv)
    out = bytearray()
    for i in range(0, len(data), BLOCK_SIZE):
        block = bytes(a ^ b for a, b in zip(data[i:i + BLOCK_SIZE], prev))
        enc = _encrypt_block(block, round_keys)
        out.extend(enc)
        prev = enc
    return bytes(out)


def aes_cbc_decrypt(ciphertext: bytes, key: bytes = PHIGROS_KEY, iv: bytes = PHIGROS_IV) -> bytes:
    if len(ciphertext) == 0 or len(ciphertext) % BLOCK_SIZE != 0:
        raise CryptoError("密文长度不是 16 的正整数倍")
    round_keys = _expand_key_256(key)
    prev = bytes(iv)
    out = bytearray()
    for i in range(0, len(ciphertext), BLOCK_SIZE):
        block = ciphertext[i:i + BLOCK_SIZE]
        dec = _decrypt_block(block, round_keys)
        out.extend(a ^ b for a, b in zip(dec, prev))
        prev = block
    return _pkcs7_unpad(bytes(out))


# ---------------------------------------------------------------------------
# Phigros 存档条目
# ---------------------------------------------------------------------------

def decrypt_entry(raw: bytes) -> tuple[int, bytes]:
    """解析存档条目：返回 (版本号, 解密后的明文)。"""
    if len(raw) < 2:
        raise CryptoError("存档条目太短")
    version = raw[0]
    return version, aes_cbc_decrypt(raw[1:])


def encrypt_entry(version: int, plaintext: bytes) -> bytes:
    """打包存档条目：明文版本号 + AES-256-CBC 密文。"""
    if not 0 <= version <= 255:
        raise ValueError("版本号必须在 0..255 之间")
    return bytes([version]) + aes_cbc_encrypt(plaintext)
