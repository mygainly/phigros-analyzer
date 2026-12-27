import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from phigros_analyzer import taptap
from phigros_analyzer.records import LoadedSave
from phigros_analyzer.sample import make_demo_scores, scores_to_save_records
from phigros_analyzer.savefile import build_save_zip
from phigros_analyzer.songs import SongDB
from phigros_analyzer.webserver import ImportManager, _build_summary, create_server


class FakeClient:
    """模拟 TapTapClient：不联网，用 Event 控制「用户何时在手机上确认」。"""

    def __init__(self, zip_bytes, *, valid_token="SESS", token_ready=False, expires_in=300,
                 save_error=None):
        self.zip_bytes = zip_bytes
        self.valid_token = valid_token
        self.token_ready = threading.Event()
        if token_ready:
            self.token_ready.set()
        self.expires_in = expires_in
        self.save_error = save_error
        self.qr_requests = 0
        self.save_queries = 0
        self.downloads = 0

    # -- TapTap 登录 --------------------------------------------------------
    def request_qr_code(self):
        self.qr_requests += 1
        return taptap.QrCodeData(
            device_code="DC", device_id="D",
            url=f"https://accounts.taptap.cn/device?qrcode=1&user_code=CODE{self.qr_requests}",
            user_code=f"CODE{self.qr_requests}", verification_url="https://accounts.taptap.cn/device",
            expires_in=self.expires_in, interval=1, created_at=self._clock(),
        )

    def poll_token(self, qr):
        if self.token_ready.is_set():
            return "ok", taptap.TapTapToken(kid="K", access_token="AT", mac_key="MK",
                                            payload={"access_token": "AT"}, scope="public_profile")
        return "pending", None

    def get_profile(self, token):
        return {"name": "Web玩家", "id": "P1"}

    def exchange_session_token(self, profile, token_payload):
        return taptap.LoginResult(session_token=self.valid_token, profile=dict(profile),
                                  region=taptap.get_region("china"), user_id="OID",
                                  nickname="Web玩家")

    # -- 云存档 -------------------------------------------------------------
    def get_nickname(self, session_token):
        return "Web玩家"

    def get_save_record(self, session_token):
        self.save_queries += 1
        if session_token != self.valid_token:
            raise taptap.LeanCloudError("invalid session token", 211)
        if self.save_error is not None:
            raise self.save_error
        return {"object_id": "OBJ", "download_url": "https://files.example.invalid/save.zip",
                "updated_at": "2026-12-20T00:00:00Z", "user_id": "OID", "nickname": "Web玩家"}

    def download_save(self, url):
        self.downloads += 1
        return self.zip_bytes

    # -- 时钟 / 等待 --------------------------------------------------------
    def _clock(self):
        return time.time()

    def _sleep(self, seconds):
        time.sleep(0.02)


def wait_for(predicate, timeout=8.0, interval=0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("等待超时")


class WebUITestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SongDB.load()
        cls._zip_dir = tempfile.TemporaryDirectory()
        cls.zip_path = build_save_zip(
            Path(cls._zip_dir.name) / "demo.zip",
            scores_to_save_records(make_demo_scores(cls.db, "casual")),
        )
        cls.zip_bytes = cls.zip_path.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls._zip_dir.cleanup()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.out = self.tmp / "out"
        self._old_home = os.environ.get("PHIGROS_ANALYZER_HOME")
        os.environ["PHIGROS_ANALYZER_HOME"] = str(self.tmp / "home")

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("PHIGROS_ANALYZER_HOME", None)
        else:
            os.environ["PHIGROS_ANALYZER_HOME"] = self._old_home
        self._tmp.cleanup()

    def make_manager(self, clients):
        it = iter(clients)

        def factory():
            try:
                return next(it)
            except StopIteration:
                return clients[-1]

        return ImportManager(self.db, self.out, client_factory=factory)


class TestImportManager(WebUITestBase):
    def test_auto_import_with_saved_session(self):
        taptap.save_session("china", "SESS", nickname="Web玩家")
        client = FakeClient(self.zip_bytes)
        manager = self.make_manager([client])
        manager.start(relogin=False)
        wait_for(lambda: manager.snapshot()["stage"] == "done")
        state = manager.snapshot()
        self.assertEqual(state["error"], "")
        self.assertIsNone(state["qr"])
        summary = state["summary"]
        self.assertEqual(summary["player_name"], "Web玩家")
        self.assertGreater(summary["rks"], 5.0)
        self.assertEqual(len(summary["top_recs"]), 5)
        self.assertEqual(len(summary["strengths"]), 2)
        self.assertEqual(len(summary["weaknesses"]), 2)
        self.assertEqual(client.qr_requests, 0)   # 复用了本机保存的会话，没有重新扫码
        self.assertEqual(client.downloads, 1)
        for name in ("report.html", "recommendations.csv", "recommendations.md", "cloud_save_backup.zip"):
            self.assertTrue((self.out / name).exists(), name)
        # 名字来自 TapTap 昵称（除非 --name 覆盖）
        self.assertIn("Web玩家", (self.out / "report.html").read_text(encoding="utf-8"))

    def test_name_override(self):
        taptap.save_session("china", "SESS", nickname="Web玩家")
        manager = ImportManager(self.db, self.out, name="自定义", client_factory=lambda: FakeClient(self.zip_bytes))
        manager.start()
        wait_for(lambda: manager.snapshot()["stage"] == "done")
        self.assertEqual(manager.snapshot()["summary"]["player_name"], "自定义")

    def test_login_flow_qr_then_done(self):
        client = FakeClient(self.zip_bytes)
        manager = self.make_manager([client])
        manager.start(relogin=False)
        # 没有会话：先进入等待扫码，状态里带二维码信息
        wait_for(lambda: manager.snapshot()["stage"] == "waiting" and manager.snapshot()["qr"])
        qr = manager.snapshot()["qr"]
        self.assertIn("accounts.taptap.cn/device", qr["url"])
        self.assertEqual(qr["user_code"], "CODE1")
        self.assertGreater(qr["expires_at"], time.time())
        self.assertEqual(manager.snapshot()["summary"], None)

        client.token_ready.set()   # 模拟用户在手机上点了确认
        wait_for(lambda: manager.snapshot()["stage"] == "done")
        self.assertEqual(client.qr_requests, 1)
        self.assertEqual(taptap.load_session("china")["session_token"], "SESS")
        self.assertEqual(taptap.load_session("china")["nickname"], "Web玩家")

    def test_expired_qr_then_refresh(self):
        expired = FakeClient(self.zip_bytes, expires_in=0)
        fresh = FakeClient(self.zip_bytes, token_ready=True, expires_in=300)
        manager = self.make_manager([expired, fresh])
        manager.start(relogin=False)
        wait_for(lambda: manager.snapshot()["stage"] == "error")
        state = manager.snapshot()
        self.assertIn("过期", state["error"])
        self.assertIsNone(state["qr"])
        # 刷新二维码（相当于页面点「重新获取二维码」）
        manager.start(relogin=True)
        wait_for(lambda: manager.snapshot()["stage"] == "done")
        self.assertEqual(fresh.qr_requests, 1)

    def test_no_cloud_save_error(self):
        taptap.save_session("china", "SESS", nickname="Web玩家")
        client = FakeClient(self.zip_bytes, save_error=taptap.TapTapSaveError("这个账号还没有 Phigros 云存档。"))
        manager = self.make_manager([client])
        manager.start(relogin=False)
        wait_for(lambda: manager.snapshot()["stage"] == "error")
        self.assertIn("云存档", manager.snapshot()["error"])
        # 会话仍保留（有效只是没存档）
        self.assertIsNotNone(taptap.load_session("china"))

    def test_expired_saved_session_falls_back_to_login(self):
        taptap.save_session("china", "OLD_TOKEN", nickname="旧会话")
        client = FakeClient(self.zip_bytes, valid_token="SESS", token_ready=True)
        manager = self.make_manager([client])
        manager.start(relogin=False)
        wait_for(lambda: manager.snapshot()["stage"] == "done")
        self.assertEqual(client.qr_requests, 1)
        self.assertEqual(taptap.load_session("china")["session_token"], "SESS")

    def test_relogin_while_waiting_replaces_qr(self):
        c1 = FakeClient(self.zip_bytes, token_ready=False)   # 一直不确认
        c2 = FakeClient(self.zip_bytes, token_ready=True)
        manager = self.make_manager([c1, c2])
        manager.start(relogin=False)
        wait_for(lambda: manager.snapshot()["stage"] == "waiting" and manager.snapshot()["qr"])
        self.assertEqual(manager.snapshot()["qr"]["user_code"], "CODE1")
        manager.start(relogin=True)   # 点击刷新二维码
        wait_for(lambda: manager.snapshot()["stage"] == "done")
        summary = manager.snapshot()["summary"]
        self.assertGreater(summary["rks"], 0)

    def test_unexpected_error_is_reported(self):
        class BrokenClient(FakeClient):
            def download_save(self, url):
                raise RuntimeError("boom")

        taptap.save_session("china", "SESS")
        manager = self.make_manager([BrokenClient(self.zip_bytes)])
        manager.start(relogin=False)
        wait_for(lambda: manager.snapshot()["stage"] == "error")
        self.assertIn("boom", manager.snapshot()["error"])


class TestWebServer(WebUITestBase):
    def start_server(self, manager):
        httpd = create_server(manager, port=0)
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close(), thread.join(timeout=2)))
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        return httpd, base

    def get(self, url, method="GET"):
        req = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read(), dict(resp.headers)

    def test_http_routes_and_full_flow(self):
        client = FakeClient(self.zip_bytes)
        manager = self.make_manager([client])
        httpd, base = self.start_server(manager)
        manager.start(relogin=False)

        status, body, headers = self.get(base + "/")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertIn("Phigros 账号分析器", page)
        self.assertIn("直接授权登录", page)
        self.assertIn("用二维码授权", page)
        self.assertIn("openDirectLogin", page)
        self.assertIn("直接授权登录（打开 TapTap 授权页）", page)
        self.assertIn("显示二维码授权", page)
        self.assertIn("btn-direct-done", page)
        self.assertIn("btn-qr-done", page)
        self.assertIn('/static/qrcode.min.js', page)
        self.assertIn("/api/state", page)
        self.assertIn("text/html", headers["Content-Type"])

        status, body, headers = self.get(base + "/static/qrcode.min.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers["Content-Type"])
        self.assertIn(b"QRCode", body)

        # 等待扫码状态
        def state():
            _, data, _ = self.get(base + "/api/state")
            return json.loads(data)

        wait_for(lambda: state().get("stage") == "waiting" and state().get("qr"))
        s = state()
        self.assertIn("user_code", s["qr"])
        self.assertIn("/device?qrcode=1", s["qr"]["url"])

        # 报告还没生成时 /report 应为 404
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get(base + "/report")
        self.assertEqual(ctx.exception.code, 404)

        client.token_ready.set()
        wait_for(lambda: state().get("stage") == "done", timeout=8)
        s = state()
        self.assertIn("summary", s)
        self.assertEqual(s["summary"]["top_recs"][0]["rank"], 1)

        status, body, _ = self.get(base + "/report")
        self.assertEqual(status, 200)
        self.assertIn("Web玩家", body.decode("utf-8"))
        status, body, headers = self.get(base + "/recommendations.csv")
        self.assertTrue(body.startswith("\ufeff".encode("utf-8")))
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        status, body, _ = self.get(base + "/recommendations.md")
        self.assertIn("# Phigros 练习推荐".encode("utf-8"), body)

        # POST /api/start 在完成后可重新导入
        status, body, _ = self.get(base + "/api/start", method="POST")
        self.assertEqual(status, 200)
        wait_for(lambda: state().get("stage") == "done")

        # 关闭服务
        status, body, _ = self.get(base + "/api/shutdown", method="POST")
        self.assertEqual(status, 200)
        self.assertTrue(manager.snapshot()["stage"] == "done")

    def test_post_login_button_starts_new_authorization(self):
        taptap.save_session("china", "SESS", nickname="Web玩家")
        c1 = FakeClient(self.zip_bytes, valid_token="SESS")   # 用会话直接导入完成
        c2 = FakeClient(self.zip_bytes, token_ready=True, valid_token="SESS2")
        manager = self.make_manager([c1, c2])
        httpd, base = self.start_server(manager)
        manager.start(relogin=False)

        def state():
            _, data, _ = self.get(base + "/api/state")
            return json.loads(data)

        wait_for(lambda: state().get("stage") == "done")
        # 点「重新授权（切换账号）」
        status, body, _ = self.get(base + "/api/login", method="POST")
        self.assertEqual(status, 200)
        wait_for(lambda: state().get("stage") == "done" and state()["summary"] is not None
                 and taptap.load_session("china")["session_token"] == "SESS2")
        self.assertEqual(c2.qr_requests, 1)

    def test_login_api_returns_ready_qr_for_direct_open(self):
        client = FakeClient(self.zip_bytes, token_ready=False)
        manager = self.make_manager([client])
        httpd, base = self.start_server(manager)
        manager.start(relogin=False)

        def state():
            _, data, _ = self.get(base + "/api/state")
            return json.loads(data)

        wait_for(lambda: state().get("stage") == "waiting" and state().get("qr"))
        self.assertEqual(state()["qr"]["user_code"], "CODE1")
        # 点击「直接授权登录」：POST /api/login 会在拿到二维码后立即返回，前端据此跳转 TapTap 授权页
        status, body, _ = self.get(base + "/api/login", method="POST")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["stage"], "waiting")
        self.assertIsNotNone(payload.get("qr"))
        self.assertEqual(payload["qr"]["user_code"], "CODE2")
        self.assertIn("accounts.taptap.cn/device", payload["qr"]["url"])
        client.token_ready.set()
        wait_for(lambda: state().get("stage") == "done")

    def test_cors_allows_github_pages_origin(self):
        taptap.save_session("china", "SESS", nickname="Web玩家")
        manager = self.make_manager([FakeClient(self.zip_bytes)])
        httpd, base = self.start_server(manager)
        manager.start(relogin=False)

        def request(url, method="GET", origin=None):
            headers = {"Origin": origin} if origin else {}
            req = urllib.request.Request(url, method=method, headers=headers,
                                         data=b"" if method == "POST" else None)
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return resp.status, dict(resp.headers), resp.read()
            except urllib.error.HTTPError as exc:
                return exc.code, dict(exc.headers), exc.read()

        # 允许 GitHub Pages 来源跨域读取状态、发起授权
        status, headers, _ = request(base + "/api/state", origin="https://mygainly.github.io")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "https://mygainly.github.io")
        self.assertEqual(headers.get("Access-Control-Allow-Private-Network"), "true")

        # 预检请求
        status, headers, _ = request(base + "/api/login", method="OPTIONS",
                                     origin="https://mygainly.github.io")
        self.assertEqual(status, 204)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "https://mygainly.github.io")
        self.assertIn("POST", headers.get("Access-Control-Allow-Methods", ""))
        self.assertEqual(headers.get("Access-Control-Allow-Private-Network"), "true")

        # 本机来源也允许
        status, headers, _ = request(base + "/api/state", origin="http://127.0.0.1:8899")
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "http://127.0.0.1:8899")

        # 其它网站不允许
        status, headers, _ = request(base + "/api/state", origin="https://evil.example.com")
        self.assertEqual(status, 200)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

        # 远程页面不能关闭本地服务
        wait_for(lambda: json.loads(request(base + "/api/state")[2]).get("stage") == "done")
        status, _, _ = request(base + "/api/shutdown", method="POST", origin="https://mygainly.github.io")
        self.assertEqual(status, 403)
        status, _, _ = request(base + "/api/shutdown", method="POST")
        self.assertEqual(status, 200)

    def test_lan_url_and_phone_card(self):
        taptap.save_session("china", "SESS", nickname="Web玩家")
        manager = self.make_manager([FakeClient(self.zip_bytes)])
        httpd = create_server(manager, port=0, lan_url="http://192.168.0.5:8765/")
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close(), thread.join(timeout=2)))
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        manager.start(relogin=False)
        status, body, _ = self.get(base + "/api/state")
        state = json.loads(body)
        self.assertEqual(state.get("lan_url"), "http://192.168.0.5:8765/")
        status, body, _ = self.get(base + "/")
        page = body.decode("utf-8")
        self.assertIn("用手机（iPhone / Android）授权", page)
        self.assertIn('id="lan-card"', page)
        self.assertIn('id="lan-qr"', page)
        self.assertIn("max-width: 560px", page)   # 手机浏览器适配样式
        wait_for(lambda: manager.snapshot()["stage"] == "done")

    def test_static_whitelist_and_404(self):
        manager = self.make_manager([FakeClient(self.zip_bytes)])
        httpd, base = self.start_server(manager)
        for path in ("/static/../taptap.py", "/static/taptap.py", "/nope", "/report"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.get(base + path)
            self.assertEqual(ctx.exception.code, 404, path)
        status, body, _ = self.get(base + "/favicon.ico")
        self.assertEqual(status, 204)


class TestPagesSite(unittest.TestCase):
    def test_docs_pages_files(self):
        root = Path(__file__).resolve().parent.parent
        index = (root / "docs" / "index.html").read_text(encoding="utf-8")
        # 网页直接授权（无需下载）相关入口
        self.assertIn("直接授权登录（网页版）", index)
        self.assertIn("用二维码授权（网页版）", index)
        self.assertIn("检测本机服务", index)
        self.assertIn("http://127.0.0.1:8765", index)
        self.assertIn("直接授权登录", index)
        self.assertIn("qrcode.min.js", index)
        self.assertIn("phigros-core.js", index)
        self.assertIn("PROFILE_RELAY", index)
        self.assertIn("webStart", index)
        self.assertIn("demo.html", index)
        self.assertTrue((root / "docs" / "phigros-core.js").exists())
        self.assertTrue((root / "docs" / "songs.json").exists())
        # PWA / iPhone 主屏幕安装支持
        self.assertIn('rel="manifest"', index)
        self.assertIn("apple-mobile-web-app-capable", index)
        self.assertIn("apple-touch-icon", index)
        self.assertIn("serviceWorker", index)
        self.assertIn("添加到主屏幕", index)
        manifest = json.loads((root / "docs" / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(manifest["display"], "standalone")
        self.assertTrue(any(i["sizes"] == "192x192" for i in manifest["icons"]))
        self.assertTrue((root / "docs" / "sw.js").exists())
        for icon in ("icon-192.png", "icon-512.png", "apple-touch-icon.png"):
            self.assertTrue((root / "docs" / icon).exists(), icon)
        self.assertTrue((root / "wrangler.toml").exists())
        self.assertTrue((root / "package.json").exists())
        wrangler = (root / "wrangler.toml").read_text(encoding="utf-8")
        self.assertIn("serverless/cloudflare-worker.mjs", wrangler)
        sw = (root / "docs" / "sw.js").read_text(encoding="utf-8")
        self.assertIn("index.html", sw)
        self.assertIn("phigros-core.js", sw)
        core_js = (root / "docs" / "phigros-core.js").read_text(encoding="utf-8")
        for fn in ("parseSaveZip", "analyzeSaveZip", "recsToCsv", "md5", "decryptEntry"):
            self.assertIn(fn, core_js)
        self.assertTrue((root / "docs" / "demo.html").exists())
        self.assertTrue((root / "docs" / "qrcode.min.js").exists())
        demo = (root / "docs" / "demo.html").read_text(encoding="utf-8")
        self.assertIn("Phigros 账号分析报告", demo)

    def test_no_builtin_birdfish_data(self):
        root = Path(__file__).resolve().parent.parent
        docs = root / "docs"
        index = (docs / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("birdfish", index.lower())
        self.assertNotIn("builtin-card", index)
        for name in ("birdfish.html", "birdfish.json", "birdfish_recommendations.csv", "birdfish_recommendations.md"):
            self.assertFalse((docs / name).exists(), name)
        # 不应把原始云存档或会话凭据放进公开的 docs 目录
        self.assertFalse((docs / "cloud_save_backup.zip").exists())
        self.assertFalse((docs / "session.json").exists())


class TestSummary(unittest.TestCase):
    def test_build_summary_fields(self):
        db = SongDB.load()
        from phigros_analyzer.analysis import analyze
        from phigros_analyzer.recommend import recommend
        from phigros_analyzer.records import LoadedSave, entries_from_raw

        entries, _ = entries_from_raw(_demo_raw(db), db)
        result = analyze(LoadedSave(entries=entries, player_name="摘要测试"), db)
        recs = recommend(result)
        summary = _build_summary(result, recs, Path("out"))
        self.assertEqual(summary["player_name"], "摘要测试")
        self.assertEqual(summary["played"], result.counts["played"])
        self.assertEqual(len(summary["top_recs"]), min(5, len(recs)))
        for key in ("rank", "title", "diff", "constant", "category", "current", "target", "gain"):
            self.assertIn(key, summary["top_recs"][0])
        self.assertEqual(summary["files"]["report"], "/report")
        json.dumps(summary, ensure_ascii=False)  # 必须可 JSON 序列化


def _demo_raw(db):
    from phigros_analyzer.records import RawScore
    from phigros_analyzer.sample import make_demo_scores
    return make_demo_scores(db, "casual")


if __name__ == "__main__":
    unittest.main()
