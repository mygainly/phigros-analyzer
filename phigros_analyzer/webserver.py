"""本地网页授权界面：在浏览器里点按钮完成 TapTap 授权并直接查看分析结果。

只监听 127.0.0.1，是一个临时的本机页面：
* 打开页面后自动检查本机保存的 TapTap 会话，有则直接导入分析
* 没有会话时显示「使用 TapTap 账号授权」按钮：点击后页面里直接出现二维码，
  用 TapTap App 扫码即可；也可以点按钮跳转到 TapTap 官方授权页登录并确认
* 授权成功后自动下载云存档、生成报告，并在页面上显示 RKS / 画像 / 推荐摘要

HTTP 接口（仅供本地页面使用）：
    GET  /               页面
    GET  /api/state      当前进度（JSON）
    POST /api/start      复用本机会话重试导入
    POST /api/login      重新发起 TapTap 授权（换账号 / 二维码过期）
    GET  /report         生成好的 report.html
    GET  /recommendations.csv|md
"""

from __future__ import annotations

import json
import socket
import threading
import time
import webbrowser
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import taptap
from .analysis import analyze
from .recommend import recommend, to_csv, to_markdown
from .records import loaded_from_save_data
from .report import write_report
from .savefile import load_save_zip
from .songs import SongDB

STATIC_DIR = Path(__file__).resolve().parent / "web"
_ALLOWED_STATIC = {"qrcode.min.js": "application/javascript; charset=utf-8"}
_MAX_BODY = 64 * 1024

# 允许跨域调用本地接口的页面来源：
# * 本仓库的 GitHub Pages 页面（docs/index.html 会检测本机服务并复用授权界面）
# * 任意 localhost / 127.0.0.1 页面（例如本地预览或测试）
ALLOWED_REMOTE_ORIGINS = {"https://mygainly.github.io"}


# ---------------------------------------------------------------------------
# 导入流程（后台线程）
# ---------------------------------------------------------------------------

class ImportManager:
    """管理「TapTap 授权 → 下载云存档 → 分析 → 生成报告」的状态机。"""

    def __init__(self, db: SongDB, out_dir: str | Path, region: str = "china", name: str = "",
                 client_factory=None):
        self.db = db
        self.out_dir = Path(out_dir)
        self.region = taptap.get_region(region).key
        self.name = name
        self._client_factory = client_factory or (lambda: taptap.TapTapClient(self.region))
        self._lock = threading.RLock()
        self._gen = 0
        self._busy = False
        self._state: dict = {
            "stage": "starting",
            "message": "正在检查本机保存的 TapTap 登录状态…",
            "error": "",
            "qr": None,
            "nickname": "",
            "summary": None,
            "updated_at": time.time(),
        }

    # -- 状态读写 -----------------------------------------------------------

    def snapshot(self) -> dict:
        with self._lock:
            return deepcopy(self._state)

    def _set(self, gen: int, **changes) -> bool:
        """只有最新一代任务可以改状态；返回是否生效。"""
        with self._lock:
            if gen != self._gen:
                return False
            changes["updated_at"] = time.time()
            self._state.update(changes)
            return True

    # -- 任务入口 -----------------------------------------------------------

    def start(self, relogin: bool = False) -> dict:
        """启动一次导入。relogin=True 时忽略本机会话，重新走 TapTap 授权。"""
        with self._lock:
            stage = self._state.get("stage")
            if self._busy and stage not in ("waiting", "need_auth", "done", "error"):
                return deepcopy(self._state)
            self._gen += 1
            gen = self._gen
            self._busy = True
            self._state = {
                "stage": "waiting" if relogin else "starting",
                "message": "正在发起 TapTap 授权…" if relogin else "正在检查本机保存的 TapTap 登录状态…",
                "error": "",
                "qr": None,
                "nickname": "",
                "summary": None,
                "updated_at": time.time(),
            }
            initial = deepcopy(self._state)
        thread = threading.Thread(target=self._run, args=(gen, relogin), daemon=True)
        thread.start()
        return initial

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._busy

    # -- 主流程 -------------------------------------------------------------

    def _run(self, gen: int, relogin: bool) -> None:
        try:
            client = self._client_factory()
            session_token: str | None = None
            nickname = ""
            record: dict | None = None

            if not relogin:
                saved = taptap.load_session(self.region)
                if saved:
                    try:
                        record = client.get_save_record(saved["session_token"])
                    except (taptap.TapTapAuthError, taptap.LeanCloudError):
                        pass
                    except taptap.TapTapSaveError as exc:
                        # 会话有效，但账号确实还没有云存档
                        self._set(gen, stage="error", message="没有找到云存档", error=str(exc))
                        return
                    else:
                        session_token = saved["session_token"]
                        nickname = str(saved.get("nickname") or "")

            if session_token is None:
                ok = self._set(gen, stage="waiting", message="请使用 TapTap App 扫码，或在 TapTap 授权页中登录并点击确认")
                if not ok:
                    return
                try:
                    qr = client.request_qr_code()
                except taptap.TapTapError as exc:
                    self._set(gen, stage="error", message="获取授权二维码失败", error=str(exc), qr=None)
                    return
                if not self._set(gen, stage="waiting", qr={
                    "url": qr.url,
                    "user_code": qr.user_code,
                    "expires_at": qr.created_at + qr.expires_in,
                    "expires_in": qr.expires_in,
                }):
                    return

                token = None
                while token is None:
                    if gen != self._gen:
                        return
                    try:
                        status, tok = client.poll_token(qr)
                    except taptap.TapTapAuthError as exc:
                        self._set(gen, stage="error", message="授权失败", error=str(exc), qr=None)
                        return
                    if tok is not None:
                        token = tok
                        break
                    if qr.is_expired(client._clock()):
                        self._set(gen, stage="error", message="二维码已过期",
                                  error="二维码已过期，请点击「重新获取二维码」再扫一次。", qr=None)
                        return
                    interval = qr.interval + (1 if status == "slow_down" else 0)
                    client._sleep(max(0.0, min(interval, qr.remaining(client._clock()))))

                if gen != self._gen:
                    return
                self._set(gen, stage="authorizing", message="TapTap 已确认，正在登录 Phigros 云端…", qr=None)
                profile = client.get_profile(token)
                login = client.exchange_session_token(profile, token.payload)
                session_token = login.session_token
                nickname = login.nickname or ""
                try:
                    taptap.save_session(self.region, session_token, nickname=nickname, user_id=login.user_id or "")
                except OSError:
                    pass  # 保存不了会话不影响本次导入

            if not self._set(gen, stage="fetching", message="正在下载你的 Phigros 云存档…", qr=None):
                return
            if record is None:
                record = client.get_save_record(session_token)
            zip_bytes = client.download_save(record["download_url"])
            if not nickname:
                nickname = str(record.get("nickname") or "")

            self._set(gen, stage="analyzing", message="正在分析成绩并生成报告…")
            save = load_save_zip(zip_bytes, source_label="TapTap 云存档")
            loaded = loaded_from_save_data(save, self.db, "taptap")
            if self.name:
                loaded.player_name = self.name
            elif nickname:
                loaded.player_name = nickname
            if not loaded.entries:
                raise taptap.TapTapSaveError("云存档里没有读取到任何成绩记录，请确认游戏内已经同步过成绩。")

            result = analyze(loaded, self.db)
            recs = recommend(result)

            self.out_dir.mkdir(parents=True, exist_ok=True)
            (self.out_dir / "cloud_save_backup.zip").write_bytes(zip_bytes)
            write_report(result, recs, self.out_dir, top_n=10)
            (self.out_dir / "recommendations.csv").write_text(to_csv(recs), encoding="utf-8")
            (self.out_dir / "recommendations.md").write_text(to_markdown(recs, result, top_n=10), encoding="utf-8")

            if not self._set(gen, stage="done", message="分析完成！", nickname=result.player_name,
                             qr=None, error="", summary=_build_summary(result, recs, self.out_dir)):
                return
        except taptap.TapTapError as exc:
            self._set(gen, stage="error", message="导入失败", error=str(exc), qr=None)
        except Exception as exc:  # noqa: BLE001 - 后台线程里兜底，避免页面一直转圈
            self._set(gen, stage="error", message="发生未预期的错误",
                      error=f"{type(exc).__name__}: {exc}", qr=None)
        finally:
            with self._lock:
                if gen == self._gen:
                    self._busy = False


def _build_summary(result, recs, out_dir: Path) -> dict:
    return {
        "player_name": result.player_name,
        "rks": round(result.b19.rks, 3),
        "played": result.counts["played"],
        "fc": result.counts["fc"],
        "phi": result.counts["phi"],
        "songs": result.counts["songs"],
        "persona": result.persona,
        "persona_desc": result.persona_desc,
        "strengths": [{"name": d.name, "score": round(d.score), "text": d.strength} for d in result.strengths],
        "weaknesses": [{"name": d.name, "score": round(d.score), "text": d.weakness} for d in result.weaknesses],
        "top_recs": [
            {
                "rank": r.rank, "title": r.title, "diff": r.diff, "constant": f"{r.constant:.1f}",
                "category": r.category_name,
                "current": "未游玩" if r.current_acc is None else f"{r.current_acc:.2f}%",
                "target": r.target_label, "gain": round(r.gain, 3),
            }
            for r in recs[:5]
        ],
        "files": {
            "out_dir": str(out_dir),
            "report": "/report",
            "csv": "/recommendations.csv",
            "md": "/recommendations.md",
        },
    }


# ---------------------------------------------------------------------------
# HTTP 服务
# ---------------------------------------------------------------------------

def make_handler(manager: ImportManager, out_dir: Path, server_ref: dict):
    out_dir = Path(out_dir)

    class Handler(BaseHTTPRequestHandler):
        server_version = "PhigrosAnalyzerWeb/1.0"

        def log_message(self, fmt, *args):  # 默认会把每个请求打到终端，这里保持安静
            return

        # -- 工具方法 -------------------------------------------------------

        def _origin(self) -> str:
            return self.headers.get("Origin") or ""

        def _is_local_origin(self, origin: str) -> bool:
            return (origin.startswith("http://127.0.0.1") or origin.startswith("http://localhost")
                    or origin.startswith("http://[::1]"))

        def _cors_headers(self) -> dict:
            origin = self._origin()
            if not origin:
                return {}
            if origin in ALLOWED_REMOTE_ORIGINS or self._is_local_origin(origin):
                return {
                    "Access-Control-Allow-Origin": origin,
                    "Vary": "Origin",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type",
                    # 新版 Chrome / Edge 的 Private Network / Local Network Access 预检需要
                    "Access-Control-Allow-Private-Network": "true",
                    "Access-Control-Allow-Local-Network": "true",
                }
            return {}

        def _send(self, status: int, body: bytes, content_type: str, extra_headers: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            headers = self._cors_headers()
            headers.update(extra_headers or {})
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def _json(self, status: int, payload) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def _not_found(self) -> None:
            self._send(404, b"Not Found", "text/plain; charset=utf-8")

        # -- GET ------------------------------------------------------------

        def do_GET(self):  # noqa: N802 (BaseHTTPRequestHandler 约定)
            path = urlsplit(self.path).path
            if path in ("/", "/index.html"):
                self._send(200, PAGE_HTML.encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/api/state":
                state = manager.snapshot()
                current_lan_url = server_ref.get("lan_url") or ""
                if current_lan_url:
                    state["lan_url"] = current_lan_url
                self._json(200, state)
            elif path.startswith("/static/"):
                name = path[len("/static/"):]
                if name in _ALLOWED_STATIC:
                    file_path = STATIC_DIR / name
                    if file_path.exists():
                        self._send(200, file_path.read_bytes(), _ALLOWED_STATIC[name])
                        return
                self._not_found()
            elif path == "/report":
                file_path = out_dir / "report.html"
                if file_path.exists():
                    self._send(200, file_path.read_bytes(), "text/html; charset=utf-8")
                else:
                    self._not_found()
            elif path in ("/recommendations.csv", "/recommendations.md"):
                file_path = out_dir / path.lstrip("/")
                if file_path.exists():
                    ctype = "text/csv; charset=utf-8" if path.endswith(".csv") else "text/markdown; charset=utf-8"
                    self._send(200, file_path.read_bytes(), ctype,
                               {"Content-Disposition": f'attachment; filename="{path.lstrip("/")}"'})
                else:
                    self._not_found()
            elif path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
            else:
                self._not_found()

        do_HEAD = do_GET

        def do_OPTIONS(self):  # noqa: N802 - CORS 预检
            self.send_response(204)
            for key, value in self._cors_headers().items():
                self.send_header(key, value)
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Content-Length", "0")
            self.end_headers()

        # -- POST -----------------------------------------------------------

        def do_POST(self):  # noqa: N802
            path = urlsplit(self.path).path
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length > _MAX_BODY:
                self._json(413, {"error": "request too large"})
                return
            if length:
                try:
                    self.rfile.read(length)
                except OSError:
                    pass
            if path == "/api/login":
                state = manager.start(relogin=True)
                # 稍等片刻，让后台线程拿到二维码链接后再返回；前端拿到 qr.url 就能直接跳转授权页
                deadline = time.time() + 8.0
                while state.get("stage") == "waiting" and not state.get("qr") and time.time() < deadline:
                    time.sleep(0.05)
                    state = manager.snapshot()
                self._json(200, state)
            elif path == "/api/start":
                self._json(200, manager.start(relogin=False))
            elif path == "/api/shutdown":
                if self._origin() in ALLOWED_REMOTE_ORIGINS:
                    self._json(403, {"error": "forbidden"})
                    return
                self._json(200, {"ok": True})
                server = server_ref.get("server")
                if server is not None:
                    threading.Thread(target=server.shutdown, daemon=True).start()
            else:
                self._not_found()

    return Handler


def create_server(manager: ImportManager, host: str = "127.0.0.1", port: int = 0,
                  lan_url: str = "") -> ThreadingHTTPServer:
    """创建本地 HTTP 服务（port=0 表示自动挑选空闲端口）。"""
    server_ref: dict = {"lan_url": lan_url}
    handler = make_handler(manager, manager.out_dir, server_ref)
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    server_ref["server"] = httpd
    httpd._phigros_ref = server_ref  # type: ignore[attr-defined]
    return httpd


def detect_lan_ip() -> str:
    """猜一个本机在局域网里的 IPv4 地址（不发送任何数据）；失败返回空字符串。"""
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        sock.connect(("223.5.5.5", 80))  # UDP connect 不会真的发包，只用来选路由
        ip = sock.getsockname()[0]
        return "" if not ip or ip.startswith("127.") else ip
    except OSError:
        return ""
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def serve_web(db: SongDB, out_dir: str | Path, region: str = "china", name: str = "",
              open_browser: bool = True, port: int = 8765, lan: bool = False) -> int:
    """启动网页授权界面并阻塞运行，直到用户关闭服务（Ctrl+C 或页面上的关闭按钮）。

    lan=True 时监听 0.0.0.0，同一 Wi-Fi 下的手机（iPhone / Android）也能打开授权页面。
    """
    manager = ImportManager(db, out_dir, region=region, name=name)
    bind_host = "0.0.0.0" if lan else "127.0.0.1"
    try:
        httpd = create_server(manager, host=bind_host, port=port)
    except OSError:
        httpd = create_server(manager, host=bind_host, port=0)
    actual_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    lan_ip = detect_lan_ip() if lan else ""
    lan_url = f"http://{lan_ip}:{actual_port}/" if lan_ip else ""
    print("=" * 58)
    print(" Phigros 账号分析器 · 网页授权")
    if open_browser:
        print(f" 已在浏览器打开：{url}")
        print(" 如果浏览器没有自动打开，请手动复制上面的地址访问。")
    else:
        print(f" 请在浏览器中打开：{url}")
    if lan:
        if lan_url:
            print(f" 手机（iPhone / Android）授权：同一 Wi-Fi 下用手机打开 {lan_url}")
            print(" （电脑页面里也有对应二维码，用手机相机扫一下即可；首次可能需要在防火墙提示中点允许）")
        else:
            print(" 已开启局域网访问（--lan），但没有检测到局域网 IP；请在手机浏览器输入电脑的局域网地址加端口。")
    print(" 在页面中点击「使用 TapTap 账号授权」或「直接授权登录」并完成确认即可。")
    print(" 完成后可关闭页面；按 Ctrl+C（或页面上的「关闭本地服务」）退出。")
    print("=" * 58, flush=True)
    # 实际端口要等绑定后才知道，这里把最终的手机访问地址补进服务引用
    httpd._phigros_ref["lan_url"] = lan_url  # type: ignore[attr-defined]
    manager.start(relogin=False)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("\n已关闭本地服务。")
    finally:
        httpd.server_close()
    return 0


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------

PAGE_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Phigros 账号分析器 · TapTap 授权导入</title>
<style>
:root { color-scheme: light dark; }
body {
  --page: #f4f5f7; --surface: #ffffff; --surface-2: #f3f4f6; --ink: #191919; --ink-2: #666666;
  --line: rgba(11, 11, 11, 0.10); --accent: #257de0; --accent-ink: #ffffff; --good-text: #006c10; --bad-text: #b2491a;
  --shadow: 0 1px 2px rgba(0,0,0,.04), 0 8px 24px rgba(0,0,0,.06);
  margin: 0; background: var(--page); color: var(--ink);
  font-family: system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
  font-size: 15px; line-height: 1.6; -webkit-font-smoothing: antialiased; -webkit-text-size-adjust: 100%;
}
@media (prefers-color-scheme: dark) {
  body { --page: #0b0b0b; --surface: #191919; --surface-2: #222222; --ink: #efefef; --ink-2: #9c9c9c;
         --line: rgba(255,255,255,.10); --accent: #338ced; --good-text: #53c556; --bad-text: #f3a67f; --shadow: none; }
}
* { box-sizing: border-box; }
[hidden] { display: none !important; }
.wrap { max-width: 820px; margin: 0 auto; padding: 28px 18px 40px; }
.head { display: flex; align-items: center; gap: 14px; margin-bottom: 18px; }
.logo { width: 42px; height: 42px; border-radius: 12px; background: var(--accent); flex: 0 0 auto;
  display: flex; align-items: center; justify-content: center; color: #fff; font-weight: 800; font-size: 20px; }
h1 { font-size: 21px; margin: 0; }
.sub { margin: 2px 0 0; color: var(--ink-2); font-size: 13px; }
.card { background: var(--surface); border: 1px solid var(--line); border-radius: 16px; padding: 20px 22px;
  margin: 14px 0; box-shadow: var(--shadow); }
h2 { font-size: 16px; margin: 0 0 10px; }
h3 { font-size: 14px; margin: 16px 0 6px; }
.status-line { display: flex; align-items: center; gap: 10px; font-weight: 600; font-size: 16px; }
.status-message { min-height: 1.5em; }
.spinner { width: 18px; height: 18px; border-radius: 50%; border: 2px solid var(--line); border-top-color: var(--accent);
  animation: spin .8s linear infinite; flex: 0 0 auto; }
@keyframes spin { to { transform: rotate(360deg); } }
.status-icon { width: 22px; height: 22px; border-radius: 50%; background: var(--good-text); color: #fff; display: none;
  align-items: center; justify-content: center; font-size: 13px; font-weight: 700; flex: 0 0 auto; }
body[data-stage="done"] .status-icon { display: inline-flex; }
.status-icon::after { content: "✓"; }
.hint { color: var(--ink-2); font-size: 13px; margin: 8px 0 0; }
.error { background: rgba(220, 60, 61, 0.10); border: 1px solid rgba(220, 60, 61, 0.35); color: var(--ink);
  border-radius: 10px; padding: 10px 12px; margin: 12px 0 0; font-size: 14px; }
.actions { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 14px; align-items: center; }
.btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; border-radius: 10px;
  padding: 10px 18px; font: inherit; font-weight: 600; font-size: 14px; cursor: pointer; text-decoration: none;
  border: 1px solid var(--line); background: var(--surface); color: var(--ink); }
.btn.primary { background: var(--accent); border-color: var(--accent); color: var(--accent-ink); }
.btn.primary:hover { filter: brightness(1.06); }
.btn.ghost:hover { background: var(--surface-2); }
.btn[disabled] { opacity: .55; cursor: default; }
.qr-row { display: flex; gap: 22px; align-items: center; flex-wrap: wrap; }
.qr-box { width: 208px; height: 208px; background: #fff; border-radius: 12px; padding: 0; flex: 0 0 auto;
  display: flex; align-items: center; justify-content: center; overflow: hidden; border: 1px solid var(--line); }
.qr-box img, .qr-box canvas { display: block; }
.qr-side { flex: 1 1 260px; min-width: 240px; }
.code-label { color: var(--ink-2); font-size: 13px; margin: 0; }
.qr-code { font-size: 34px; font-weight: 800; letter-spacing: 4px; line-height: 1.25; margin: 2px 0; }
.expire { font-size: 13px; color: var(--ink-2); margin: 0 0 10px; }
.btn.wide { width: 100%; }
.done-head { display: flex; gap: 18px; align-items: flex-end; flex-wrap: wrap; justify-content: space-between; }
.eyebrow { color: var(--ink-2); font-size: 13px; margin: 0; font-weight: 600; }
.hero { font-size: 52px; font-weight: 800; line-height: 1.05; letter-spacing: -0.02em; margin-top: 2px; }
.hero small { font-size: 14px; font-weight: 600; color: var(--ink-2); margin-left: 6px; letter-spacing: 0; }
.kpis { display: grid; grid-template-columns: repeat(4, minmax(74px, 1fr)); gap: 8px; }
.kpi { background: var(--surface-2); border-radius: 10px; padding: 8px 10px; text-align: center; }
.kpi-label { font-size: 12px; color: var(--ink-2); }
.kpi-value { font-size: 19px; font-weight: 700; }
.persona { margin: 12px 0 0; }
.persona span { color: var(--ink-2); font-size: 13px; margin-left: 8px; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
@media (max-width: 620px) { .grid2 { grid-template-columns: 1fr; } }
.bullets { margin: 0; padding-left: 18px; font-size: 13.5px; }
.bullets li { margin: 4px 0; }
.recs { margin: 4px 0 0; padding-left: 22px; font-size: 13.5px; }
.recs li { margin: 5px 0; }
.recs .meta { color: var(--ink-2); font-size: 12.5px; }
.reauth-row { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--line); align-items: center; }
.reauth-label { margin: 0 4px 0 0; }
.lan-url { font-size: 16px; font-weight: 700; word-break: break-all; margin: 4px 0 6px; }
@media (max-width: 560px) {
  .wrap { padding: 16px 12px 30px; }
  .card { padding: 16px 14px; }
  h1 { font-size: 18px; }
  .logo { width: 38px; height: 38px; font-size: 18px; border-radius: 10px; }
  .hero { font-size: 44px; }
  .kpis { grid-template-columns: repeat(2, minmax(70px, 1fr)); }
  .qr-row { flex-direction: column; align-items: flex-start; }
  .qr-side { flex: 0 0 auto; min-width: 0; width: 100%; }
  .actions .btn { flex: 1 1 auto; }
  .btn.wide { width: 100%; }
}
.foot { color: var(--ink-2); font-size: 12px; text-align: center; margin-top: 18px; }
.foot p { margin: 3px 0; }
</style>
</head>
<body data-stage="starting">
<main class="wrap">
  <header class="head">
    <div class="logo" aria-hidden="true">P</div>
    <div>
      <h1>Phigros 账号分析器</h1>
      <p class="sub">通过 TapTap 账号授权，一键导入自己的云存档并生成分析报告</p>
    </div>
  </header>

  <section class="card">
    <div class="status-line">
      <span class="spinner" id="spinner" aria-hidden="true"></span>
      <span class="status-icon" id="status-icon" aria-hidden="true"></span>
      <span class="status-message" id="status-message">正在启动…</span>
    </div>
    <p class="error" id="error-box" hidden></p>
    <div class="actions">
      <button id="btn-login" type="button" class="btn primary" data-when="need_auth error" hidden>直接授权登录</button>
      <button id="btn-qr" type="button" class="btn ghost" data-when="need_auth error" hidden>用二维码授权</button>
      <button id="btn-retry" type="button" class="btn ghost" data-when="error" hidden>重试</button>
      <button id="btn-refresh" type="button" class="btn ghost" data-when="waiting" hidden>重新获取二维码</button>
      <button id="btn-shutdown" type="button" class="btn ghost" data-when="done error need_auth" hidden>关闭本地服务</button>
    </div>
    <p class="hint" data-when="need_auth error" hidden>点击「直接授权登录」会打开 TapTap 官方授权页：在页面上登录并点击确认即可自动完成导入；也可以选「用二维码授权」。</p>
  </section>

  <section class="card" id="lan-card" hidden>
    <h2>用手机（iPhone / Android）授权</h2>
    <div class="qr-row">
      <div id="lan-qr" class="qr-box" aria-label="手机访问二维码"></div>
      <div class="qr-side">
        <p class="code-label">手机与电脑连接同一个 Wi-Fi，用手机相机扫左边二维码（或用手机浏览器打开下面的地址）：</p>
        <div id="lan-url" class="lan-url">—</div>
        <p class="hint">在手机上点「直接授权登录」，在 TapTap 页面登录并确认授权即可，电脑上的状态会自动同步。首次使用若 Windows 弹出防火墙提示，请点「允许访问」。</p>
      </div>
    </div>
  </section>

  <section class="card" data-when="waiting" hidden>
    <h2>用 TapTap App 扫码授权</h2>
    <div class="qr-row">
      <div id="qr-box" class="qr-box" aria-label="TapTap 授权二维码"></div>
      <div class="qr-side">
        <p class="code-label">或在手机上打开 TapTap 输入验证码</p>
        <div id="qr-code" class="qr-code">—</div>
        <p class="expire" id="qr-expire"></p>
        <a id="qr-link" class="btn primary wide" target="_blank" rel="noopener noreferrer">直接授权登录（打开 TapTap 授权页）↗</a>
        <p class="hint">点击上面的按钮会打开 TapTap 官方授权页：登录 TapTap 账号并点击确认授权即可（打开后页面右上角的扫码图标也能切换成扫码）。也可以直接用 TapTap App 扫描左侧二维码。</p>
      </div>
    </div>
  </section>

  <section class="card" data-when="done" hidden>
    <div class="done-head">
      <div>
        <p class="eyebrow">分析完成 · <span id="res-name">玩家</span></p>
        <div class="hero"><span id="res-rks">0.000</span><small>RKS</small></div>
      </div>
      <div class="kpis">
        <div class="kpi"><div class="kpi-label">有效成绩</div><div class="kpi-value" id="res-played">-</div></div>
        <div class="kpi"><div class="kpi-label">FC</div><div class="kpi-value" id="res-fc">-</div></div>
        <div class="kpi"><div class="kpi-label">φ</div><div class="kpi-value" id="res-phi">-</div></div>
        <div class="kpi"><div class="kpi-label">已玩曲目</div><div class="kpi-value" id="res-songs">-</div></div>
      </div>
    </div>
    <p class="persona"><b id="res-persona">—</b><span id="res-persona-desc"></span></p>
    <div class="grid2">
      <div><h3>优势</h3><ul id="res-strengths" class="bullets"></ul></div>
      <div><h3>待提升</h3><ul id="res-weaknesses" class="bullets"></ul></div>
    </div>
    <h3>今日练习推荐 Top 5</h3>
    <ol id="res-recs" class="recs"></ol>
    <div class="actions">
      <a class="btn primary" href="/report" target="_blank" rel="noopener">打开完整报告 ↗</a>
      <a class="btn ghost" href="/recommendations.csv" download>下载推荐 CSV</a>
      <a class="btn ghost" href="/recommendations.md" download>下载推荐 Markdown</a>
    </div>
    <div class="actions reauth-row">
      <span class="hint reauth-label">需要重新授权 / 切换账号？</span>
      <button id="btn-direct-done" type="button" class="btn ghost">直接授权登录</button>
      <button id="btn-qr-done" type="button" class="btn ghost">显示二维码授权</button>
    </div>
    <p class="hint" id="res-files"></p>
  </section>

  <footer class="foot">
    <p>本页面只运行在你的电脑上（127.0.0.1），关闭终端窗口或按 Ctrl+C 即可结束本地服务。</p>
    <p>非官方工具，与 Pigeon Games 无关 · 只以只读方式访问 TapTap / Phigros 官方云端接口读取你自己的存档</p>
  </footer>
</main>
<script src="/static/qrcode.min.js"></script>
<script>
(function () {
  var lastQrUrl = null;
  var currentQr = null;
  var lastDoneKey = "";
  var pendingWindow = null;
  var lastLanUrl = "";

  function $(id) { return document.getElementById(id); }

  function post(url) {
    return fetch(url, { method: "POST" }).then(function (r) { return r.json(); }).catch(function () {});
  }

  function applyVisibility(stage) {
    var nodes = document.querySelectorAll("[data-when]");
    for (var i = 0; i < nodes.length; i++) {
      var list = nodes[i].getAttribute("data-when").split(/\s+/);
      nodes[i].hidden = list.indexOf(stage) < 0;
    }
  }

  function updateCountdown() {
    var el = $("qr-expire");
    if (!currentQr) { el.textContent = ""; return; }
    var left = Math.round(currentQr.expires_at - Date.now() / 1000);
    if (left <= 0) { el.textContent = "二维码已过期，请点击「重新获取二维码」"; return; }
    var m = Math.floor(left / 60), s = left % 60;
    el.textContent = "二维码有效期剩余 " + m + ":" + (s < 10 ? "0" : "") + s;
  }

  function fillList(el, items, fmt) {
    while (el.firstChild) el.removeChild(el.firstChild);
    for (var i = 0; i < items.length; i++) {
      var li = document.createElement("li");
      li.textContent = fmt(items[i]);
      el.appendChild(li);
    }
  }

  function renderSummary(sm) {
    $("res-name").textContent = sm.player_name || "玩家";
    $("res-rks").textContent = Number(sm.rks).toFixed(3);
    $("res-played").textContent = sm.played;
    $("res-fc").textContent = sm.fc;
    $("res-phi").textContent = sm.phi;
    $("res-songs").textContent = sm.songs;
    $("res-persona").textContent = sm.persona;
    $("res-persona-desc").textContent = sm.persona_desc;
    fillList($("res-strengths"), sm.strengths || [], function (d) { return "【" + d.name + "】" + d.text; });
    fillList($("res-weaknesses"), sm.weaknesses || [], function (d) { return "【" + d.name + "】" + d.text; });
    var ol = $("res-recs");
    while (ol.firstChild) ol.removeChild(ol.firstChild);
    var recs = sm.top_recs || [];
    for (var i = 0; i < recs.length; i++) {
      var r = recs[i];
      var li = document.createElement("li");
      var name = document.createElement("b");
      name.textContent = r.title + " [" + r.diff + " " + r.constant + "]";
      var meta = document.createElement("span");
      meta.className = "meta";
      meta.textContent = " · " + r.category + " · 当前 " + r.current + " → " + r.target +
        (r.gain > 0 ? " · 预计 +" + Number(r.gain).toFixed(3) + " RKS" : "");
      li.appendChild(name);
      li.appendChild(meta);
      ol.appendChild(li);
    }
    $("res-files").textContent = "报告与推荐文件已保存到：" + (sm.files && sm.files.out_dir ? sm.files.out_dir : "out");
  }

  function openDirectLogin() {
    // 在点击事件的同步阶段先开一个新标签页（否则容易被浏览器拦截弹窗），
    // 等服务器返回二维码链接后，再让这个标签页直接跳到 TapTap 授权页。
    var w = null;
    try { w = window.open("about:blank", "_blank"); } catch (e) { w = null; }
    if (w) {
      try {
        w.document.write("<p style='font-family:sans-serif;padding:24px;color:#333'>正在打开 TapTap 授权页…</p>");
      } catch (e) {}
    }
    pendingWindow = w;
    post("/api/login").then(function (s) { if (s) render(s); poll(); });
  }

  function render(s) {
    applyVisibility(s.stage);
    document.body.setAttribute("data-stage", s.stage);
    $("status-message").textContent = s.message || "";
    var busy = ["starting", "waiting", "authorizing", "fetching", "analyzing"].indexOf(s.stage) >= 0;
    $("spinner").style.display = busy ? "" : "none";
    var errBox = $("error-box");
    if (s.error) { errBox.hidden = false; errBox.textContent = s.error; }
    else { errBox.hidden = true; errBox.textContent = ""; }

    if (s.qr && s.qr.url) {
      currentQr = s.qr;
      if (s.qr.url !== lastQrUrl) {
        lastQrUrl = s.qr.url;
        var box = $("qr-box");
        while (box.firstChild) box.removeChild(box.firstChild);
        try {
          new QRCode(box, { text: s.qr.url, width: 208, height: 208, correctLevel: QRCode.CorrectLevel.M });
        } catch (e) { /* 二维码库异常时仍可用下方链接授权 */ }
        $("qr-link").href = s.qr.url;
        $("qr-code").textContent = s.qr.user_code || "—";
      }
      if (pendingWindow) {
        var win = pendingWindow;
        pendingWindow = null;
        try { if (win && !win.closed) win.location.href = s.qr.url; } catch (e) {}
      }
      updateCountdown();
    } else {
      currentQr = null;
      if (s.stage !== "waiting") { lastQrUrl = null; $("qr-code").textContent = "—"; $("qr-expire").textContent = ""; }
      if (pendingWindow && s.stage === "error") {
        try { if (!pendingWindow.closed) pendingWindow.close(); } catch (e) {}
        pendingWindow = null;
      }
    }

    if (s.stage === "done" && s.summary) {
      var key = JSON.stringify(s.summary);
      if (key !== lastDoneKey) { lastDoneKey = key; renderSummary(s.summary); }
    }

    if (s.lan_url) {
      $("lan-card").hidden = false;
      if (s.lan_url !== lastLanUrl) {
        lastLanUrl = s.lan_url;
        var lbox = $("lan-qr");
        while (lbox.firstChild) lbox.removeChild(lbox.firstChild);
        try { new QRCode(lbox, { text: s.lan_url, width: 208, height: 208, correctLevel: QRCode.CorrectLevel.M }); } catch (e) {}
        $("lan-url").textContent = s.lan_url;
      }
    } else {
      $("lan-card").hidden = true;
    }
  }

  function poll() {
    fetch("/api/state", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(render)
      .catch(function () {});
  }

  function startQrOnly() {
    post("/api/login").then(function (s) { if (s) render(s); poll(); });
  }
  $("btn-login").addEventListener("click", openDirectLogin);
  $("btn-qr").addEventListener("click", startQrOnly);
  $("btn-refresh").addEventListener("click", startQrOnly);
  $("btn-retry").addEventListener("click", function () { post("/api/start").then(poll); });
  $("btn-direct-done").addEventListener("click", openDirectLogin);
  $("btn-qr-done").addEventListener("click", startQrOnly);
  $("btn-shutdown").addEventListener("click", function () {
    post("/api/shutdown").then(function () {
      $("status-message").textContent = "本地服务已关闭，可以关闭此页面了。";
      applyVisibility("shutdown");
      $("spinner").style.display = "none";
    });
  });

  setInterval(updateCountdown, 500);
  setInterval(poll, 1000);
  poll();
})();
</script>
</body>
</html>
"""
