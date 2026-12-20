import base64
import unittest

from phigros_analyzer.crypto import (
    CryptoError,
    PHIGROS_IV,
    PHIGROS_KEY,
    _decrypt_block,
    _encrypt_block,
    _expand_key_256,
    _gmul,
    _SBOX,
    aes_cbc_decrypt,
    aes_cbc_encrypt,
    decrypt_entry,
    encrypt_entry,
)


class TestAesPrimitives(unittest.TestCase):
    def test_sbox_known_values(self):
        self.assertEqual(_SBOX[0x00], 0x63)
        self.assertEqual(_SBOX[0x01], 0x7C)
        self.assertEqual(_SBOX[0x53], 0xED)
        self.assertEqual(_SBOX[0xFF], 0x16)

    def test_gmul(self):
        self.assertEqual(_gmul(0x57, 0x83), 0xC1)
        self.assertEqual(_gmul(0x57, 0x13), 0xFE)

    def test_fips197_aes256_block_vector(self):
        key = bytes(range(32))
        plain = bytes.fromhex("00112233445566778899aabbccddeeff")
        expected = bytes.fromhex("8ea2b7ca516745bfeafc49904b496089")
        rk = _expand_key_256(key)
        cipher = _encrypt_block(plain, rk)
        self.assertEqual(cipher, expected)
        self.assertEqual(_decrypt_block(cipher, rk), plain)


class TestCbcAndEntries(unittest.TestCase):
    def test_phigros_reference_vector(self):
        # 来自社区逆向库 phigros-save-manager 的测试向量：
        # 游戏里 gameProgress 明文（20 字节）-> 存档条目（版本号 0x03 + 32 字节 AES-256-CBC 密文）
        plain = base64.b64decode("BwMzLjAEAABjY2NjYwICAgAAAxs=")
        expected = base64.b64decode("A2zRnOnCJwHYB6XAjTZ/8QXXswuag51MvNypgWe2i1Z/")
        self.assertEqual(encrypt_entry(3, plain), expected)
        version, decrypted = decrypt_entry(expected)
        self.assertEqual(version, 3)
        self.assertEqual(decrypted, plain)
        # 纯 CBC 部分（去掉版本号）
        self.assertEqual(aes_cbc_encrypt(plain, PHIGROS_KEY, PHIGROS_IV), expected[1:])
        self.assertEqual(aes_cbc_decrypt(expected[1:], PHIGROS_KEY, PHIGROS_IV), plain)

    def test_roundtrip_various_lengths(self):
        for length in (0, 1, 15, 16, 17, 31, 32, 33, 300):
            data = bytes((i * 37 + 11) & 0xFF for i in range(length))
            enc = aes_cbc_encrypt(data)
            self.assertEqual(len(enc) % 16, 0)
            self.assertEqual(aes_cbc_decrypt(enc), data)

    def test_wrong_key_or_corrupt_data_raises(self):
        enc = aes_cbc_encrypt(b"hello phigros")
        enc_bad = enc[:-1] + bytes([enc[-1] ^ 0xFF])
        with self.assertRaises(CryptoError):
            aes_cbc_decrypt(enc_bad, key=bytes(32))
        with self.assertRaises(CryptoError):
            aes_cbc_decrypt(enc[:-3])
        with self.assertRaises(CryptoError):
            aes_cbc_decrypt(b"")

    def test_entry_roundtrip_keeps_version(self):
        raw = encrypt_entry(3, b"progress data")
        self.assertEqual(raw[0], 3)
        version, plain = decrypt_entry(raw)
        self.assertEqual(version, 3)
        self.assertEqual(plain, b"progress data")


if __name__ == "__main__":
    unittest.main()
