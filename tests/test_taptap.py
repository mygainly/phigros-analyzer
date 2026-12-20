import base64
import hashlib
import hmac
import json
import os
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from phigros_analyzer import taptap
from phigros_analyzer.sample import make_demo_scores, scores_to_save_records
from phigros_analyzer.savefile import build_save_zip
from phigros_analyzer.songs import SongDB


class FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def close(self):
        pass


class FakeOpener:
    """按 URL 路由的假网络层，记录所有请求。"""

    def __init__(self, routes):
        self.routes = routes
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        url = request.full_url
        # 优先匹配更长的路由键，避免 "users" 抢走 "users/me" 这类情况
        for key in sorted(self.routes, key=len, reverse=True):
            handler = self.routes[key]
            if key in url:
                result = handler(request) if callable(handler) else handler
                if isinstance(result, Exception):
                    raise result
                if isinstance(result, (dict, list)):
                    return FakeResponse(json.dumps(result).encode("utf-8"))
                if isinstance(result, str):
                    return FakeResponse(result.encode("utf-8"))
                return FakeResponse(result)
        raise AssertionError(f"未预期的请求：{url}")


def find_request(opener, fragment):
    for req in opener.requests:
        if fragment in req.full_url:
            return req
    return None


class TestSigning(unittest.TestCase):
    def test_mac_signature_base(self):
        base = taptap.build_mac_signature_base(
            "https://open.tapapis.cn/account/profile/v1?client_id=abc", "GET", 1700000000, "NONCE")
        self.assertEqual(
            base,
            "1700000000\nNONCE\nGET\n/account/profile/v1?client_id=abc\nopen.tapapis.cn\n443\n\n",
        )
        # 时间戳左侧补零到 10 位；http 默认端口 80
        base2 = taptap.build_mac_signature_base("http://example.com/x", "post", 42, "n")
        self.assertEqual(base2, "0000000042\nn\nPOST\n/x\nexample.com\n80\n\n")

    def test_authorization_header(self):
        header = taptap.create_authorization_header(
            "https://open.tapapis.cn/account/profile/v1?client_id=abc", "GET", "kid1", "secret",
            1700000000, "NONCE")
        base = taptap.build_mac_signature_base(
            "https://open.tapapis.cn/account/profile/v1?client_id=abc", "GET", 1700000000, "NONCE")
        mac = base64.b64encode(hmac.new(b"secret", base.encode(), hashlib.sha1).digest()).decode()
        self.assertEqual(header, f'MAC id="kid1", ts="1700000000", nonce="NONCE", mac="{mac}"')


class TestTapTapClient(unittest.TestCase):
    def make_client(self, routes, clock=None, sleep=None):
        opener = FakeOpener(routes)
        client = taptap.TapTapClient("china", opener=opener, clock=clock or (lambda: 1000.0),
                                     sleep=sleep or (lambda s: None))
        return client, opener

    def test_request_qr_code(self):
        payload = {"data": {"device_code": "DC", "user_code": "AB12", "qrcode_url": "https://accounts.taptap.cn/device?qrcode=1&user_code=AB12",
                            "verification_url": "https://accounts.taptap.cn/device", "expires_in": 300, "interval": 1},
                   "success": True}
        client, opener = self.make_client({"device/code": payload})
        qr = client.request_qr_code()
        self.assertEqual(qr.device_code, "DC")
        self.assertEqual(qr.user_code, "AB12")
        self.assertIn("qrcode=1", qr.url)
        self.assertEqual(qr.expires_in, 300)
        self.assertEqual(qr.interval, 1)
        req = opener.requests[0]
        self.assertEqual(req.get_method(), "POST")
        self.assertIn("multipart/form-data", req.get_header("Content-type"))
        body = req.data.decode()
        for expected in ("client_id", taptap.TAPTAP_CLIENT_ID, "device_code", "public_profile", "device_id"):
            self.assertIn(expected, body)

    def test_request_qr_code_error(self):
        client, _ = self.make_client({"device/code": {"error": "invalid_client", "data": {}}})
        with self.assertRaises(taptap.TapTapAuthError):
            client.request_qr_code()

    def test_poll_token_statuses(self):
        qr = taptap.QrCodeData(device_code="DC", device_id="d", url="u", created_at=1000.0)
        token_payload = {"data": {"access_token": "AT", "mac_key": "MK", "kid": "K", "scope": "public_profile"},
                         "success": True}
        pending = {"data": {"error": "authorization_pending", "error_description": "oauth2 pending"}, "success": False}
        slow = {"data": {"error": "slow_down"}, "success": False}
        terminal = {"data": {"error": "invalid_grant_code"}, "success": False}

        for payload, expect in ((pending, ("pending", None)), (slow, ("slow_down", None))):
            client, _ = self.make_client({"oauth2/v1/token": payload})
            status, token = client.poll_token(qr)
            self.assertEqual((status, token), expect)

        client, _ = self.make_client({"oauth2/v1/token": token_payload})
        status, token = client.poll_token(qr)
        self.assertEqual(status, "ok")
        self.assertEqual(token.access_token, "AT")
        self.assertEqual(token.mac_key, "MK")
        self.assertTrue(token.has_profile_scope)

        client, _ = self.make_client({"oauth2/v1/token": terminal})
        with self.assertRaises(taptap.TapTapAuthError):
            client.poll_token(qr)

    def test_wait_for_token_expires(self):
        now = [1000.0]

        def sleep(seconds):
            now[0] += seconds

        pending = {"data": {"error": "authorization_pending"}, "success": False}
        client, _ = self.make_client({"oauth2/v1/token": pending}, clock=lambda: now[0], sleep=sleep)
        qr = taptap.QrCodeData(device_code="DC", device_id="d", url="u", created_at=1000.0,
                               expires_in=3, interval=1)
        statuses = []
        with self.assertRaises(taptap.TapTapAuthError):
            client.wait_for_token(qr, on_status=lambda s, r: statuses.append(s))
        self.assertGreaterEqual(len(statuses), 2)
        self.assertTrue(all(s == "pending" for s in statuses))
        self.assertAlmostEqual(now[0], 1003.0)

    def test_get_profile_sends_mac_header(self):
        token = taptap.TapTapToken(kid="K", access_token="AT", mac_key="MK", scope="public_profile")
        client, opener = self.make_client({"account/profile/v1": {"data": {"name": "测试昵称", "id": "1"}}},
                                          clock=lambda: 1700000000.0)
        profile = client.get_profile(token)
        self.assertEqual(profile["name"], "测试昵称")
        req = opener.requests[0]
        auth = req.get_header("Authorization")
        self.assertTrue(auth.startswith('MAC id="K", ts="1700000000", nonce="'))
        self.assertIn("mac=", auth)

        no_scope = taptap.TapTapToken(kid="K", access_token="AT", mac_key="MK", scope="")
        with self.assertRaises(taptap.TapTapAuthError):
            client.get_profile(no_scope)

    def test_exchange_session_token(self):
        client, opener = self.make_client({"1.1/users": {"sessionToken": "SESS", "objectId": "OID", "username": "u"}},
                                          clock=lambda: 1700000000.0)
        profile = {"name": "Nick", "id": "p1"}
        token_payload = {"access_token": "AT", "mac_key": "MK", "kid": "K"}
        result = client.exchange_session_token(profile, token_payload)
        self.assertEqual(result.session_token, "SESS")
        self.assertEqual(result.user_id, "OID")
        self.assertEqual(result.nickname, "Nick")
        req = opener.requests[0]
        self.assertEqual(req.get_method(), "POST")
        body = json.loads(req.data)
        self.assertEqual(body["authData"]["taptap"]["access_token"], "AT")
        self.assertEqual(body["authData"]["taptap"]["name"], "Nick")
        self.assertEqual(req.get_header("X-lc-id"), taptap.REGIONS["china"].app_id)
        sign = req.get_header("X-lc-sign")
        digest, ts = sign.split(",")
        self.assertEqual(ts, "1700000000")
        expected = hashlib.md5(("1700000000" + taptap.REGIONS["china"].app_key).encode()).hexdigest()
        self.assertEqual(digest, expected)

    def test_exchange_session_token_error(self):
        client, _ = self.make_client({"1.1/users": {"error": "user exists", "code": 202}})
        with self.assertRaises(taptap.TapTapAuthError):
            client.exchange_session_token({}, {})

    def test_get_save_record_filters_by_current_user(self):
        me = {"objectId": "U1", "nickname": "我"}
        record_payload = {"results": [{
            "objectId": "OBJ", "updatedAt": "2026-12-20T00:00:00.000Z",
            "summary": "U1VNTUFSWQ==", "user": {"objectId": "U1"},
            "gameFile": {"objectId": "F1", "url": "https://example.invalid/save.zip"},
        }]}
        client, opener = self.make_client({"users/me": me, "classes/_GameSave": record_payload})
        record = client.get_save_record("SESS")
        self.assertEqual(record["download_url"], "https://example.invalid/save.zip")
        self.assertEqual(record["object_id"], "OBJ")
        self.assertEqual(record["user_id"], "U1")
        self.assertEqual(record["nickname"], "我")
        # 先查 users/me，再按自己的 objectId + 更新时间倒序查存档
        self.assertIn("users/me", opener.requests[0].full_url)
        save_req = find_request(opener, "_GameSave")
        self.assertIn("order=-updatedAt", save_req.full_url)
        self.assertIn('"objectId":"U1"', urllib.parse.unquote(save_req.full_url))
        self.assertEqual(save_req.get_header("X-lc-session"), "SESS")
        self.assertEqual(save_req.get_header("X-lc-key"), taptap.REGIONS["china"].app_key)

    def test_get_save_record_empty_and_errors(self):
        me = {"objectId": "U1"}
        client, _ = self.make_client({"users/me": me, "classes/_GameSave": {"results": []}})
        with self.assertRaises(taptap.TapTapSaveError):
            client.get_save_record("SESS")

        client, _ = self.make_client({"users/me": me, "classes/_GameSave": {"error": "invalid session", "code": 211}})
        with self.assertRaises(taptap.LeanCloudError) as ctx:
            client.get_save_record("SESS")
        self.assertEqual(ctx.exception.code, 211)

    def test_get_save_record_rejects_someone_elses_save(self):
        # 防御：即使服务端返回了不属于自己的存档，也绝不使用
        me = {"objectId": "U1"}
        record_payload = {"results": [{
            "objectId": "OBJ", "user": {"objectId": "OTHER"},
            "gameFile": {"url": "https://example.invalid/save.zip"},
        }]}
        client, _ = self.make_client({"users/me": me, "classes/_GameSave": record_payload})
        with self.assertRaises(taptap.TapTapSaveError):
            client.get_save_record("SESS")

    def test_download_save(self):
        client, _ = self.make_client({"save.zip": b"PK\x03\x04binary"})
        data = client.download_save("https://example.invalid/save.zip")
        self.assertEqual(data, b"PK\x03\x04binary")
        with self.assertRaises(taptap.TapTapSaveError):
            self.make_client({"save.zip": b""})[0].download_save("https://example.invalid/save.zip")


class TestSessionStorage(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("PHIGROS_ANALYZER_HOME")
        os.environ["PHIGROS_ANALYZER_HOME"] = self._tmp.name

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("PHIGROS_ANALYZER_HOME", None)
        else:
            os.environ["PHIGROS_ANALYZER_HOME"] = self._old_home
        self._tmp.cleanup()

    def test_save_load_clear(self):
        self.assertIsNone(taptap.load_session("china"))
        path = taptap.save_session("china", "TOKEN1", nickname="昵称", user_id="U1")
        self.assertTrue(path.exists())
        entry = taptap.load_session("china")
        self.assertEqual(entry["session_token"], "TOKEN1")
        self.assertEqual(entry["nickname"], "昵称")
        self.assertIsNone(taptap.load_session("global"))

        taptap.save_session("global", "TOKEN2", nickname="g")
        self.assertEqual(taptap.load_session("china")["session_token"], "TOKEN1")
        self.assertEqual(taptap.load_session("global")["session_token"], "TOKEN2")

        self.assertTrue(taptap.clear_session("china"))
        self.assertIsNone(taptap.load_session("china"))
        self.assertEqual(taptap.load_session("global")["session_token"], "TOKEN2")
        self.assertTrue(taptap.clear_session())
        self.assertFalse(taptap.clear_session())

    def test_corrupt_session_file(self):
        path = taptap.session_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not json", encoding="utf-8")
        self.assertIsNone(taptap.load_session("china"))
        # 写入时能覆盖损坏的文件
        taptap.save_session("china", "T")
        self.assertEqual(taptap.load_session("china")["session_token"], "T")


class TestImportFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SongDB.load()
        cls._tmp_zip = tempfile.TemporaryDirectory()
        cls.zip_path = build_save_zip(Path(cls._tmp_zip.name) / "demo.zip",
                                      scores_to_save_records(make_demo_scores(cls.db, "casual")),
                                      user={"self_intro": "tap"})
        cls.zip_bytes = cls.zip_path.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls._tmp_zip.cleanup()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("PHIGROS_ANALYZER_HOME")
        os.environ["PHIGROS_ANALYZER_HOME"] = self._tmp.name

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("PHIGROS_ANALYZER_HOME", None)
        else:
            os.environ["PHIGROS_ANALYZER_HOME"] = self._old_home
        self._tmp.cleanup()

    def login_routes(self, save_url="https://files.example.invalid/save.zip"):
        return {
            "device/code": {"data": {"device_code": "DC", "user_code": "CODE", "qrcode_url": "https://accounts.taptap.cn/device?qrcode=1&user_code=CODE",
                                     "verification_url": "https://accounts.taptap.cn/device", "expires_in": 300, "interval": 1}, "success": True},
            "oauth2/v1/token": {"data": {"access_token": "AT", "mac_key": "MK", "kid": "K", "scope": "public_profile"}, "success": True},
            "account/profile/v1": {"data": {"name": "云玩家", "id": "P1"}},
            "1.1/users/me": {"objectId": "OID", "nickname": "云玩家"},
            "1.1/users": {"sessionToken": "SESS", "objectId": "OID", "username": "u"},
            "classes/_GameSave": {"results": [{"objectId": "OBJ", "updatedAt": "2026-12-20T00:00:00Z",
                                               "summary": "c3VtbQ==", "user": {"objectId": "OID"},
                                               "gameFile": {"url": save_url}}]},
            "save.zip": self.zip_bytes,
        }

    def test_full_login_flow(self):
        opener = FakeOpener(self.login_routes())
        logs = []
        imported = taptap.import_via_taptap(
            self.db, "china", open_browser=False, log=logs.append, opener=opener,
            clock=lambda: 1700000000.0, sleep=lambda s: None)
        self.assertFalse(imported.used_saved_session)
        self.assertEqual(imported.nickname, "云玩家")
        self.assertEqual(imported.loaded.player_name, "云玩家")
        self.assertEqual(imported.loaded.source_kind, "taptap")
        self.assertGreater(len(imported.loaded.entries), 50)
        self.assertTrue(all(e.known for e in imported.loaded.entries))
        self.assertEqual(imported.zip_bytes, self.zip_bytes)
        joined = "\n".join(logs)
        self.assertIn("qr", joined.lower())
        self.assertIn("登录成功", joined)
        self.assertNotIn("SESS", joined)          # 会话令牌不应打印出来
        self.assertNotIn("MK", joined.replace("扫码", ""))
        # 会话已保存
        self.assertEqual(taptap.load_session("china")["session_token"], "SESS")
        self.assertEqual(taptap.load_session("china")["nickname"], "云玩家")

        # 第二次运行：直接用保存的会话，不再请求设备码 / 令牌
        opener2 = FakeOpener({
            "1.1/users/me": {"objectId": "OID", "nickname": "云玩家"},
            "classes/_GameSave": {"results": [{"objectId": "OBJ", "updatedAt": "x", "user": {"objectId": "OID"},
                                               "gameFile": {"url": "https://files.example.invalid/save.zip"}}]},
            "save.zip": self.zip_bytes,
        })
        logs2 = []
        imported2 = taptap.import_via_taptap(
            self.db, "china", open_browser=False, log=logs2.append, opener=opener2,
            clock=lambda: 1700000000.0, sleep=lambda s: None)
        self.assertTrue(imported2.used_saved_session)
        self.assertEqual(imported2.nickname, "云玩家")
        self.assertIsNone(find_request(opener2, "device/code"))

    def test_expired_saved_session_relogins(self):
        taptap.save_session("china", "OLD", nickname="旧会话")
        routes = self.login_routes()
        valid_record = routes["classes/_GameSave"]
        routes["classes/_GameSave"] = lambda req: (
            {"error": "invalid session", "code": 211} if req.get_header("X-lc-session") == "OLD"
            else valid_record)
        opener = FakeOpener(routes)
        logs = []
        imported = taptap.import_via_taptap(
            self.db, "china", open_browser=False, log=logs.append, opener=opener,
            clock=lambda: 1700000000.0, sleep=lambda s: None)
        self.assertFalse(imported.used_saved_session)
        self.assertIsNotNone(find_request(opener, "device/code"))
        self.assertIn("已失效", "\n".join(logs))
        self.assertEqual(taptap.load_session("china")["session_token"], "SESS")

    def test_force_login_skips_saved_session(self):
        taptap.save_session("china", "OLD", nickname="旧会话")
        opener = FakeOpener(self.login_routes())
        taptap.import_via_taptap(self.db, "china", force_login=True, open_browser=False, log=lambda m: None,
                                 opener=opener, clock=lambda: 1700000000.0, sleep=lambda s: None)
        self.assertIsNotNone(find_request(opener, "device/code"))

    def test_no_cloud_save_message(self):
        opener = FakeOpener(self.login_routes())
        opener.routes["classes/_GameSave"] = {"results": []}
        with self.assertRaises(taptap.TapTapSaveError) as ctx:
            taptap.import_via_taptap(self.db, "china", open_browser=False, log=lambda m: None,
                                     opener=opener, clock=lambda: 1700000000.0, sleep=lambda s: None)
        self.assertIn("云存档", str(ctx.exception))

    def test_global_region_uses_global_endpoints(self):
        self.assertEqual(taptap.get_region("国服").key, "china")
        self.assertEqual(taptap.get_region("global").app_id, "kviehleldgxsagpozb")
        with self.assertRaises(ValueError):
            taptap.get_region("mars")


if __name__ == "__main__":
    unittest.main()
