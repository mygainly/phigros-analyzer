"""通过 TapTap 账号导入 Phigros 云存档（纯标准库实现）。

流程（社区公开的 OAuth2 设备码 + LeanCloud 登录协议）：

1. 向 TapTap 申请设备码，得到二维码链接（在浏览器打开即可看到二维码，用 TapTap App 扫码）
2. 轮询令牌接口，等待用户在手机上确认登录
3. 用访问令牌拉取 TapTap 账号资料（请求带 MAC 签名）
4. 把账号资料提交给 Phigros 使用的 LeanCloud 服务，换取 ``sessionToken``
5. 用 ``sessionToken`` 查询云端存档记录，下载存档 zip（加密），再交给 ``savefile`` 解析

成功登录后的 ``sessionToken`` 会保存在本机 ``~/.phigros_analyzer/session.json``，
下次运行 ``--taptap`` 直接复用，不必重新扫码；可用 ``--logout`` 清除。

隐私说明：
* 只读取云端存档，不会修改、上传任何游戏数据；
* 除了 TapTap / Phigros 官方使用的接口外不与任何第三方通信；
* ``sessionToken`` 相当于云存档的读取凭证，请勿分享 session.json。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import quote, urlsplit

from .records import LoadedSave, loaded_from_save_data
from .savefile import load_save_zip
from .songs import SongDB

# ---- TapTap OAuth2 设备码流程使用的公开参数（来自游戏客户端） ----------------
TAPTAP_CLIENT_ID = "rAK3FfdieFob2Nn8Am"
_SDK_VERSION = "2.1"
_TOKEN_VERSION = "1.0"
_PLATFORM = "unity"
MAC_ALGORITHM = "hmac-sha-1"
_MULTIPART_BOUNDARY = "----PhigrosAnalyzerBoundary"
_LC_USER_AGENT = "LeanCloud-CSharp-SDK/1.0.3"


class TapTapError(Exception):
    """TapTap 导入过程中的通用错误。"""


class TapTapNetworkError(TapTapError):
    """网络请求失败。"""


class TapTapAuthError(TapTapError):
    """登录失败、二维码过期或会话失效。"""


class TapTapSaveError(TapTapError):
    """云端没有可用的 Phigros 存档。"""


class LeanCloudError(TapTapError):
    """LeanCloud 接口返回了错误。"""

    def __init__(self, message: str, code: Any = None):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Region:
    """一个区服对应的 TapTap / LeanCloud 端点与应用配置。"""
    key: str
    name: str
    web_host: str       # TapTap 账号服务
    api_host: str       # TapTap 开放平台（账号资料）
    lc_base: str        # LeanCloud 接口根地址（以 / 结尾）
    app_id: str         # LeanCloud AppId
    app_key: str        # LeanCloud AppKey

    @property
    def device_code_url(self) -> str:
        return f"{self.web_host}/oauth2/v1/device/code"

    @property
    def token_url(self) -> str:
        return f"{self.web_host}/oauth2/v1/token"

    @property
    def profile_url(self) -> str:
        return f"{self.api_host}/account/profile/v1?client_id={TAPTAP_CLIENT_ID}"


REGIONS: dict[str, Region] = {
    "china": Region(
        key="china", name="国服",
        web_host="https://accounts.tapapis.cn",
        api_host="https://open.tapapis.cn",
        lc_base="https://rak3ffdi.cloud.tds1.tapapis.cn/1.1/",
        app_id="rAK3FfdieFob2Nn8Am",
        app_key="Qr9AEqtuoSVS3zeD6iVbM4ZC0AtkJcQ89tywVyi0",
    ),
    "global": Region(
        key="global", name="国际服",
        web_host="https://accounts.tapapis.com",
        api_host="https://open.tapapis.com",
        lc_base="https://kviehlel.cloud.ap-sg.tapapis.com/1.1/",
        app_id="kviehleldgxsagpozb",
        app_key="tG9CTm0LDD736k9HMM9lBZrbeBGRmUkjSfNLDNib",
    ),
}


def get_region(name: str) -> Region:
    normalized = (name or "china").strip().lower()
    if normalized in ("china", "cn", "tapcn", "国服"):
        return REGIONS["china"]
    if normalized in ("global", "gb", "tapio", "国际服"):
        return REGIONS["global"]
    raise ValueError(f"无法识别的区服 {name!r}，可选 china 或 global")


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class QrCodeData:
    device_code: str
    device_id: str
    url: str                 # 二维码内容（在浏览器打开会显示二维码）
    user_code: str = ""      # 手动输入的验证码
    verification_url: str = ""
    expires_in: int = 300
    interval: int = 2
    created_at: float = 0.0

    def remaining(self, now: float) -> float:
        return max(0.0, self.created_at + self.expires_in - now)

    def is_expired(self, now: float) -> bool:
        return now >= self.created_at + self.expires_in


@dataclass
class TapTapToken:
    kid: str
    access_token: str
    mac_key: str
    payload: dict = field(default_factory=dict)
    token_type: str = "mac"
    mac_algorithm: str = MAC_ALGORITHM
    scope: str = ""

    @property
    def has_profile_scope(self) -> bool:
        return "public_profile" in self.scope.replace(",", " ").split()


@dataclass
class LoginResult:
    session_token: str
    profile: dict = field(default_factory=dict)
    region: Region = REGIONS["china"]
    user_id: str | None = None
    username: str | None = None
    nickname: str | None = None


@dataclass
class TapTapImport:
    """一次 --taptap 导入的结果。"""
    loaded: LoadedSave
    nickname: str
    region: str
    zip_bytes: bytes
    record: dict = field(default_factory=dict)
    used_saved_session: bool = False


# ---------------------------------------------------------------------------
# 底层工具
# ---------------------------------------------------------------------------

def _default_opener(request: urllib.request.Request, timeout: float):
    return urllib.request.urlopen(request, timeout=timeout)


def _encode_multipart(fields: Mapping[str, str]) -> bytes:
    parts: list[str] = []
    for name, value in fields.items():
        parts.append(f"--{_MULTIPART_BOUNDARY}\r\n")
        parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n')
        parts.append(f"{value}\r\n")
    parts.append(f"--{_MULTIPART_BOUNDARY}--\r\n")
    return "".join(parts).encode("utf-8")


def build_mac_signature_base(url: str, method: str, timestamp: int, nonce: str) -> str:
    """TapTap MAC 签名原文：时间戳 / nonce / 方法 / 路径+查询 / 主机 / 端口 / 空行。"""
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    path_and_query = parts.path + (f"?{parts.query}" if parts.query else "")
    time_text = str(int(timestamp)).rjust(10, "0")
    return f"{time_text}\n{nonce}\n{method.upper()}\n{path_and_query}\n{parts.hostname}\n{port}\n\n"


def create_authorization_header(url: str, method: str, key_id: str, mac_key: str,
                                timestamp: int, nonce: str) -> str:
    """生成 TapTap 开放平台的 ``Authorization`` 头（MAC 方案，HMAC-SHA1）。"""
    base = build_mac_signature_base(url, method, timestamp, nonce)
    mac = base64.b64encode(
        hmac.new(mac_key.encode("utf-8"), base.encode("utf-8"), hashlib.sha1).digest()
    ).decode("ascii")
    time_text = str(int(timestamp)).rjust(10, "0")
    return f'MAC id="{key_id}", ts="{time_text}", nonce="{nonce}", mac="{mac}"'


def create_nonce() -> str:
    return base64.b64encode(os.urandom(16)).decode("ascii")


def _as_str(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _as_int(value: Any, fallback: int) -> int:
    if isinstance(value, bool):
        return fallback
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return fallback
    return fallback


def _extract_error(payload: Mapping[str, Any]) -> str:
    """错误信息可能在顶层，也可能嵌在 data 里，两处都看。"""
    inner = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    for source in (payload, inner):
        err = _as_str(source.get("error")) or _as_str(source.get("error_description"))
        if err:
            return err
    return ""


def _request_json(opener: Callable, request: urllib.request.Request, timeout: float,
                  context: str) -> dict:
    """发送请求并解析 JSON 对象；HTTP 错误响应中的 JSON 也会解析出来交给上层判断。"""
    try:
        response = opener(request, timeout)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
            payload = json.loads(body)
        except Exception:
            payload = None
        if isinstance(payload, dict) and payload:
            return payload
        raise TapTapNetworkError(f"请求{context}失败：HTTP {exc.code} {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise TapTapNetworkError(f"请求{context}失败，请检查网络连接（{exc.reason}）") from exc
    except TimeoutError as exc:
        raise TapTapNetworkError(f"请求{context}超时，请稍后重试") from exc
    except OSError as exc:
        raise TapTapNetworkError(f"请求{context}失败：{exc}") from exc
    try:
        body = response.read()
    finally:
        try:
            response.close()
        except Exception:
            pass
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise TapTapNetworkError(f"{context}返回了非 JSON 内容") from exc
    if not isinstance(payload, dict):
        raise TapTapNetworkError(f"{context}返回的不是 JSON 对象")
    return payload


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------

class TapTapClient:
    """TapTap 扫码登录 + Phigros 云存档下载。"""

    def __init__(self, region: Region | str = "china", timeout: float = 30.0,
                 opener: Callable | None = None, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep):
        self.region = region if isinstance(region, Region) else get_region(region)
        self.timeout = timeout
        self._opener = opener or _default_opener
        self._clock = clock
        self._sleep = sleep

    # -- TapTap 登录 --------------------------------------------------------

    def request_qr_code(self) -> QrCodeData:
        """申请设备码，返回二维码内容与轮询所需信息。"""
        device_id = uuid.uuid4().hex
        payload = self._post_form(self.region.device_code_url, {
            "client_id": TAPTAP_CLIENT_ID,
            "response_type": "device_code",
            "scope": "public_profile",
            "version": _SDK_VERSION,
            "platform": _PLATFORM,
            "info": json.dumps({"device_id": device_id}, separators=(",", ":")),
        }, "TapTap")
        inner = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        device_code = _as_str(inner.get("device_code"))
        url = _as_str(inner.get("qrcode_url")) or _as_str(inner.get("verification_uri_complete"))
        if not device_code or not url:
            error = _extract_error(payload)
            if error:
                raise TapTapAuthError(f"TapTap 拒绝了登录请求：{error}")
            raise TapTapAuthError(f"TapTap 没有返回设备码，请稍后重试（响应：{json.dumps(payload, ensure_ascii=False)[:200]}）")
        return QrCodeData(
            device_code=device_code,
            device_id=device_id,
            url=url,
            user_code=_as_str(inner.get("user_code")),
            verification_url=_as_str(inner.get("verification_url")),
            expires_in=_as_int(inner.get("expires_in"), 300),
            interval=max(1, _as_int(inner.get("interval"), 2)),
            created_at=self._clock(),
        )

    def poll_token(self, qr: QrCodeData) -> tuple[str, TapTapToken | None]:
        """轮询一次令牌。返回 ("ok", token) / ("pending", None) / ("slow_down", None)。"""
        payload = self._post_form(self.region.token_url, {
            "grant_type": "device_token",
            "client_id": TAPTAP_CLIENT_ID,
            "secret_type": MAC_ALGORITHM,
            "code": qr.device_code,
            "version": _TOKEN_VERSION,
            "platform": _PLATFORM,
            "info": json.dumps({"device_id": qr.device_id}, separators=(",", ":")),
        }, "TapTap")
        token = _parse_token(payload)
        if token is not None:
            return "ok", token
        error = _extract_error(payload)
        low = error.lower()
        if "slow_down" in low:
            return "slow_down", None
        if any(word in low for word in ("expired", "denied", "invalid", "unauthorized", "revoked")):
            raise TapTapAuthError(f"TapTap 登录失败：{error}")
        return "pending", None

    def wait_for_token(self, qr: QrCodeData, on_status: Callable | None = None) -> TapTapToken:
        """轮询直到用户确认登录或二维码过期。"""
        interval = qr.interval
        while True:
            now = self._clock()
            if qr.is_expired(now):
                raise TapTapAuthError("二维码已过期，请重新运行命令发起登录。")
            status, token = self.poll_token(qr)
            if token is not None:
                return token
            if status == "slow_down":
                interval += 1
            if on_status is not None:
                on_status(status, qr.remaining(self._clock()))
            self._sleep(max(0.0, min(interval, qr.remaining(self._clock()))))

    def get_profile(self, token: TapTapToken) -> dict:
        """用访问令牌拉取 TapTap 账号资料（带 MAC 签名）。"""
        if not token.has_profile_scope:
            raise TapTapAuthError(f"令牌缺少 public_profile 权限（当前为 {token.scope!r}），无法读取账号资料")
        timestamp = int(self._clock())
        request = urllib.request.Request(self.region.profile_url, method="GET")
        request.add_header("Authorization", create_authorization_header(
            self.region.profile_url, "GET", token.kid, token.mac_key, timestamp, create_nonce()))
        payload = _request_json(self._opener, request, self.timeout, "TapTap")
        error = _extract_error(payload)
        if error:
            raise TapTapAuthError(f"TapTap 拒绝读取账号资料：{error}")
        inner = payload.get("data")
        return inner if isinstance(inner, dict) else payload

    def exchange_session_token(self, profile: Mapping[str, Any],
                               token_payload: Mapping[str, Any]) -> LoginResult:
        """把 TapTap 账号资料提交给 LeanCloud，换取 sessionToken。"""
        auth_data = {**dict(profile), **dict(token_payload)}
        body = json.dumps({"authData": {"taptap": auth_data}}).encode("utf-8")
        request = urllib.request.Request(self.region.lc_base + "users", data=body, method="POST")
        request.add_header("Content-Type", "application/json")
        request.add_header("X-LC-Id", self.region.app_id)
        request.add_header("X-LC-Sign", self._create_sign())
        request.add_header("User-Agent", _LC_USER_AGENT)
        payload = _request_json(self._opener, request, self.timeout, "LeanCloud")
        if _as_str(payload.get("error")):
            code = payload.get("code")
            suffix = f"（code {code}）" if code is not None else ""
            raise TapTapAuthError(f"Phigros 云端登录被拒绝：{payload.get('error')}{suffix}")
        session_token = _as_str(payload.get("sessionToken"))
        if not session_token:
            raise TapTapAuthError("LeanCloud 没有返回 sessionToken，登录失败")
        nickname = (_as_str(profile.get("name")) or _as_str(profile.get("nickname"))
                    or _as_str(payload.get("nickname")) or None)
        return LoginResult(
            session_token=session_token,
            profile=dict(profile),
            region=self.region,
            user_id=_as_str(payload.get("objectId")) or None,
            username=_as_str(payload.get("username")) or None,
            nickname=nickname,
        )

    def _create_sign(self) -> str:
        timestamp = int(self._clock())
        digest = hashlib.md5(f"{timestamp}{self.region.app_key}".encode("utf-8")).hexdigest()
        return f"{digest},{timestamp}"

    # -- 云存档读取 ---------------------------------------------------------

    def get_nickname(self, session_token: str) -> str:
        return _as_str(self.get_me(session_token).get("nickname"))

    def get_me(self, session_token: str) -> dict:
        """取当前登录用户（LeanCloud ``_User``）的信息：objectId、nickname 等。"""
        if not session_token:
            raise TapTapAuthError("缺少 sessionToken")
        return self._get_json("users/me", session_token)

    def get_save_record(self, session_token: str) -> dict:
        """查询**当前登录用户自己**的云端存档记录。

        注意：``_GameSave`` 表里存着所有玩家的存档，直接 ``limit=1`` 会拿到别人的记录；
        必须先用 ``users/me`` 拿到自己的 objectId，再用 ``where`` 按 user 指针过滤，
        并按更新时间倒序取最新的一条。
        """
        me = self.get_me(session_token)
        my_id = _as_str(me.get("objectId"))
        if not my_id:
            raise TapTapAuthError("无法获取当前 TapTap 账号的用户 id")
        where = json.dumps(
            {"user": {"__type": "Pointer", "className": "_User", "objectId": my_id}},
            separators=(",", ":"),
        )
        relative = "classes/_GameSave?limit=1&order=-updatedAt&where=" + quote(where, safe="")
        payload = self._get_json(relative, session_token)
        results = payload.get("results")
        if not isinstance(results, list) or not results:
            raise TapTapSaveError(
                "这个账号还没有 Phigros 云存档。请先在游戏内登录 TapTap 并完成一次云存档同步，再回来重试。"
            )
        result = results[0]
        user = result.get("user") if isinstance(result.get("user"), Mapping) else {}
        owner_id = _as_str(user.get("objectId"))
        if not owner_id or owner_id != my_id:
            # 正常情况下上面按 user 过滤后不会走到这里；留作防御，绝不使用别人的存档
            raise TapTapSaveError("云端返回的存档不属于当前登录的 TapTap 账号，已中止导入")
        game_file = result.get("gameFile") if isinstance(result.get("gameFile"), Mapping) else {}
        url = _as_str(game_file.get("url"))
        if not url:
            raise TapTapSaveError("云端存档记录缺少下载地址（gameFile.url）")
        return {
            "object_id": _as_str(result.get("objectId")),
            "summary": _as_str(result.get("summary")),
            "download_url": url,
            "updated_at": _as_str(result.get("updatedAt")),
            "user_id": owner_id,
            "nickname": _as_str(me.get("nickname")),
        }

    def download_save(self, url: str) -> bytes:
        """下载存档 zip 的原始字节。"""
        request = urllib.request.Request(url, method="GET")
        request.add_header("User-Agent", _LC_USER_AGENT)
        try:
            response = self._opener(request, self.timeout)
        except urllib.error.HTTPError as exc:
            raise TapTapNetworkError(f"下载存档失败：HTTP {exc.code} {exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise TapTapNetworkError(f"下载存档失败，请检查网络连接（{exc.reason}）") from exc
        except TimeoutError as exc:
            raise TapTapNetworkError("下载存档超时，请稍后重试") from exc
        try:
            data = response.read()
        except OSError as exc:
            raise TapTapNetworkError(f"下载存档失败：{exc}") from exc
        finally:
            try:
                response.close()
            except Exception:
                pass
        if not data:
            raise TapTapSaveError("云端返回了空的存档文件")
        return data

    # -- 内部请求 -----------------------------------------------------------

    def _post_form(self, url: str, fields: Mapping[str, str], context: str) -> dict:
        body = _encode_multipart(fields)
        request = urllib.request.Request(url, data=body, method="POST")
        request.add_header("Content-Type", f"multipart/form-data; boundary={_MULTIPART_BOUNDARY}")
        return _request_json(self._opener, request, self.timeout, context)

    def _get_json(self, relative_url: str, session_token: str) -> dict:
        request = urllib.request.Request(self.region.lc_base + relative_url, method="GET")
        request.add_header("X-LC-Id", self.region.app_id)
        request.add_header("X-LC-Key", self.region.app_key)
        request.add_header("X-LC-Session", session_token)
        request.add_header("Accept", "application/json")
        request.add_header("User-Agent", _LC_USER_AGENT)
        payload = _request_json(self._opener, request, self.timeout, "Phigros 云端")
        error = _as_str(payload.get("error"))
        if error:
            raise LeanCloudError(f"Phigros 云端返回错误：{error}", payload.get("code"))
        return payload


def _parse_token(payload: Mapping[str, Any]) -> TapTapToken | None:
    inner = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    access_token = _as_str(inner.get("access_token"))
    mac_key = _as_str(inner.get("mac_key"))
    if not access_token or not mac_key:
        return None
    return TapTapToken(
        kid=_as_str(inner.get("kid")),
        access_token=access_token,
        mac_key=mac_key,
        payload=dict(inner),
        token_type=_as_str(inner.get("token_type")) or "mac",
        mac_algorithm=_as_str(inner.get("mac_algorithm")) or MAC_ALGORITHM,
        scope=_as_str(inner.get("scope")),
    )


# ---------------------------------------------------------------------------
# 本地会话保存（免重复扫码）
# ---------------------------------------------------------------------------

def config_dir() -> Path:
    """保存会话的目录：默认 ~/.phigros_analyzer，可用环境变量 PHIGROS_ANALYZER_HOME 覆盖。"""
    override = os.environ.get("PHIGROS_ANALYZER_HOME")
    base = Path(override) if override else Path.home()
    return base / ".phigros_analyzer"


def session_path() -> Path:
    return config_dir() / "session.json"


def _read_session_file() -> dict:
    path = session_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_session(region_key: str) -> dict | None:
    sessions = _read_session_file().get("sessions")
    if not isinstance(sessions, dict):
        return None
    entry = sessions.get(region_key)
    if isinstance(entry, dict) and entry.get("session_token"):
        return entry
    return None


def save_session(region_key: str, session_token: str, nickname: str = "", user_id: str = "") -> Path:
    """保存 LeanCloud sessionToken 到本机（仅当前用户可读写）。"""
    dir_path = config_dir()
    dir_path.mkdir(parents=True, exist_ok=True)
    data = _read_session_file()
    sessions = data.get("sessions") if isinstance(data.get("sessions"), dict) else {}
    sessions[region_key] = {
        "session_token": session_token,
        "nickname": nickname,
        "user_id": user_id,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    data["sessions"] = sessions
    path = session_path()
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def clear_session(region_key: str | None = None) -> bool:
    """清除本机保存的会话；返回是否确实删除了内容。"""
    path = session_path()
    if not path.exists():
        return False
    if region_key is None:
        try:
            path.unlink()
        except OSError:
            return False
        return True
    data = _read_session_file()
    sessions = data.get("sessions") if isinstance(data.get("sessions"), dict) else {}
    if region_key not in sessions:
        return False
    sessions.pop(region_key, None)
    if sessions:
        data["sessions"] = sessions
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        path.unlink()
    return True


# ---------------------------------------------------------------------------
# 高层流程
# ---------------------------------------------------------------------------

def _try_print_terminal_qr(url: str, log: Callable[[str], None]) -> bool:
    """如果环境里恰好装了 qrcode 库，就在终端里也画一个二维码；没有也不影响使用。"""
    try:
        import qrcode  # type: ignore
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make(fit=True)
        lines: list[str] = []

        class _Collector:
            def write(self, text: str) -> None:
                lines.append(text)

            def flush(self) -> None:
                pass

        qr.print_ascii(out=_Collector(), invert=True)
        log("".join(lines))
        return True
    except Exception:
        return False


def login_interactive(client: TapTapClient, log: Callable[[str], None] = print,
                      open_browser: bool = True) -> LoginResult:
    """完整走一遍扫码登录：申请二维码 → 等确认 → 取资料 → 换 sessionToken。"""
    qr = client.request_qr_code()
    log("")
    log("=" * 58)
    log(" 请使用 TapTap App 扫码登录（授权后即可读取你的 Phigros 云存档）")
    log("=" * 58)
    if not _try_print_terminal_qr(qr.url, log):
        pass
    log(f" 二维码链接：{qr.url}")
    if qr.user_code:
        page = qr.verification_url or f"{client.region.web_host}/device"
        log(f" 手动验证码：{qr.user_code}（在手机打开 {page} 输入）")
    log(f" 有效期约 {qr.expires_in} 秒；等待确认中…（按 Ctrl+C 可取消）")
    opened = False
    if open_browser:
        try:
            opened = bool(webbrowser.open(qr.url))
        except Exception:
            opened = False
    if opened:
        log(" 已尝试在浏览器中打开 TapTap 登录页：在页面上登录并确认授权即可")
        log(" （点页面右上角的扫码图标可用 TapTap App 扫一扫，也可以直接用手机号 / 邮箱登录）。")
    else:
        log(" 请把上面的链接在浏览器中打开，登录 TapTap 账号并确认授权；")
        log(" 手机端也可以直接用 TapTap App 扫描该链接生成的二维码，或打开验证码页面输入上面的验证码。")

    last_note = [client._clock()]

    def on_status(status: str, remaining: float) -> None:
        if status == "slow_down":
            log(" 轮询过快，已自动放慢…")
        now = client._clock()
        if now - last_note[0] >= 15:
            last_note[0] = now
            log(f" 仍在等待扫码确认…（剩余约 {int(remaining)} 秒）")

    token = client.wait_for_token(qr, on_status=on_status)
    log("✓ TapTap 已确认登录，正在获取账号资料并登录 Phigros 云端…")
    profile = client.get_profile(token)
    result = client.exchange_session_token(profile, token.payload)
    log(f"✓ 登录成功：{result.nickname or '（未获取到 TapTap 昵称）'}")
    return result


def import_via_taptap(db: SongDB, region: str = "china", *, force_login: bool = False,
                      open_browser: bool = True, log: Callable[[str], None] = print,
                      timeout: float = 30.0, opener: Callable | None = None,
                      clock: Callable[[], float] = time.time,
                      sleep: Callable[[float], None] = time.sleep) -> TapTapImport:
    """通过 TapTap 账号读取 Phigros 云存档并解析为成绩。

    * 若本机保存过有效的 sessionToken，则直接复用（``force_login=True`` 可强制重新扫码）
    * 只读取云端数据，不修改任何内容
    """
    region_obj = get_region(region)
    client = TapTapClient(region_obj, timeout=timeout, opener=opener, clock=clock, sleep=sleep)

    session_token: str | None = None
    nickname = ""
    used_saved = False

    record: dict | None = None
    if not force_login:
        saved = load_session(region_obj.key)
        if saved:
            try:
                record = client.get_save_record(saved["session_token"])
            except (TapTapAuthError, LeanCloudError):
                log("本机保存的 TapTap 会话已失效，需要重新扫码登录。")
            except TapTapSaveError:
                # 会话本身有效，只是这个账号确实还没有云存档，不必再扫一次码
                raise
            else:
                session_token = saved["session_token"]
                nickname = str(saved.get("nickname") or "")
                used_saved = True
                log(f"✓ 已使用本机保存的会话（{nickname or '上次登录的 TapTap 账号'}），无需重新扫码")

    if session_token is None:
        login = login_interactive(client, log=log, open_browser=open_browser)
        session_token = login.session_token
        nickname = login.nickname or ""
        try:
            save_session(region_obj.key, session_token, nickname=nickname, user_id=login.user_id or "")
            log(f"✓ 登录会话已保存到 {session_path()}（下次免扫码；可用 --logout 清除）")
        except OSError as exc:
            log(f"（提示）登录会话保存失败：{exc}")

    log("正在读取 Phigros 云存档…")
    if record is None:
        record = client.get_save_record(session_token)
    if not nickname:
        nickname = _as_str(record.get("nickname"))
    log(f"✓ 找到云存档（更新于 {record.get('updated_at') or '未知时间'}），正在下载…")
    zip_bytes = client.download_save(record["download_url"])
    log(f"✓ 已下载存档（{len(zip_bytes)} 字节），正在解析…")

    save = load_save_zip(zip_bytes)
    loaded = loaded_from_save_data(save, db, "taptap")
    if nickname:
        loaded.player_name = nickname
    if not loaded.entries:
        raise TapTapSaveError("云存档里没有读取到任何成绩记录，请确认游戏内已经同步过成绩。")
    log(f"✓ 解析完成：{len(loaded.entries)} 条成绩")
    return TapTapImport(loaded=loaded, nickname=nickname, region=region_obj.key,
                        zip_bytes=zip_bytes, record=record, used_saved_session=used_saved)
