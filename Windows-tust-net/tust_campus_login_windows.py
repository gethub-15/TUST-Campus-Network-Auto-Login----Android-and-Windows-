import json
from dataclasses import dataclass
import http.client
import html
import hashlib
from queue import SimpleQueue
from urllib.request import ProxyHandler
import base64
import os
import re
import socket
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import ctypes
import random
import webbrowser
from http.cookiejar import CookieJar
from pathlib import Path
from tkinter import ttk, messagebox
from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse
from urllib.request import HTTPCookieProcessor, Request, build_opener


PORTAL_HOSTS = ("http://10.10.102.50", "http://59.67.0.245")
USS_HOSTS = ("http://59.67.5.95", "http://uss.tust.edu.cn")
USS_HOST = USS_HOSTS[0]
USS_LOGIN = USS_HOST + "/login/?302=LI"
AC_IP = "10.10.102.49"
AC_NAME = ""
HTTP_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0"

OPERATORS = [
    ("校园网", ""),
    ("中国联通", "@unicom"),
    ("中国移动", "@cmcc"),
    ("中国电信", "@telecom"),
]

APP_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "TustCampusLogin"
CONFIG_PATH = APP_DIR / "config.json"
DIAG_LOG_PATH = Path.home() / "Desktop" / "tust_campus_diag.log"
DIAG_LOG_ENABLED = False


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("ptr", ctypes.c_void_p)]


def _dpapi(raw, *, decrypt=False):
    """Current Windows user only, with no plaintext fallback."""
    if sys.platform != "win32":
        raise OSError("需要 Windows 用户密钥")
    api = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    blob_ptr = ctypes.POINTER(_DataBlob)
    fn.argtypes = (blob_ptr, ctypes.c_void_p, blob_ptr, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_uint32, blob_ptr)
    fn.restype = ctypes.c_int
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel.LocalFree.restype = ctypes.c_void_p
    buf = ctypes.create_string_buffer(raw)
    src = _DataBlob(len(raw), ctypes.addressof(buf))
    dst = _DataBlob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN, without CRYPTPROTECT_LOCAL_MACHINE.
        if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(dst.ptr, dst.size)
    finally:
        ctypes.memset(src.ptr, 0, src.size)
        if dst.ptr:
            ctypes.memset(dst.ptr, 0, dst.size)
            kernel.LocalFree(dst.ptr)


def read_accounts(path):
    obj = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError("无法识别账号文件")
    legacy = "protection" not in obj and "ciphertext" not in obj
    if not legacy:
        if obj.get("protection") != "dpapi-user-v1" or not isinstance(obj.get("ciphertext"), str):
            raise ValueError("不支持的加密格式")
        raw = _dpapi(base64.b64decode(obj["ciphertext"], validate=True), decrypt=True)
        obj = json.loads(raw.decode("utf8"))
    if not isinstance(obj, dict) or not ("account" in obj or "accounts" in obj):
        raise ValueError("账号文件缺少字段")
    if not isinstance(obj.get("accounts", {}), (dict, list)):
        raise ValueError("账号列表损坏")
    return obj, legacy


def save_accounts(path, record):
    import tempfile
    raw = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf8")
    encrypted = _dpapi(raw)
    if _dpapi(encrypted, decrypt=True) != raw:
        raise OSError("加密保存校验失败")
    envelope = {"protection": "dpapi-user-v1", "ciphertext": base64.b64encode(encrypted).decode("ascii")}
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent, delete=False) as f:
            temp_path = Path(f.name)
            json.dump(envelope, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def enable_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def resource_path(relative_path):
    base_path = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base_path / relative_path


def diag_log(title, **fields):
    if not DIAG_LOG_ENABLED:
        return
    try:
        DIAG_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        lines = [f"[{stamp}] {title}"]
        for key, value in fields.items():
            lines.append(f"  {key}: {safe_diag_value(value)}")
        with DIAG_LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except Exception:
        pass


def safe_diag_value(value):
    text = str(value)
    text = re.sub(r"(?i)(upass=)[^&\s]+", r"\1<redacted>", text)
    text = re.sub(r"(?i)(user_password=)[^&\s]+", r"\1<redacted>", text)
    text = re.sub(r"(?i)(password=)[^&\s]+", r"\1<redacted>", text)
    text = re.sub(r"(?i)(DDDDD=)\d+", r"\1<account>", text)
    text = re.sub(r"(?i)(account=)\d+", r"\1<account>", text)
    text = re.sub(r"(?i)(user_account=)(?:%2C0%2C)?[^&\s]+", r"\1<account>", text)
    return text


def sanitize_url(url):
    parsed = urlparse(url)
    query = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if key.lower() in {"upass", "user_password", "password"}:
            value = "<redacted>"
        elif key in {"DDDDD", "account", "user_account"}:
            value = "<account>"
        query.append((key, value))
    return urlunparse(parsed._replace(query=urlencode(query)))


def response_summary(text, limit=500):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return safe_diag_value(text[:limit])


PORTAL_HOST = PORTAL_HOSTS[0]
PORTAL_LOGIN = PORTAL_HOST + ":801/eportal/portal/login"
PORTAL_LOGOUT = PORTAL_HOST + ":801/eportal/portal/logout"


def portal_ipv4(page, fallback, query=""):
    # Portal term.ip is available on the login page even when uid is empty.
    params = dict(parse_qsl(query))
    for key in ("ip", "wlanuserip", "userip", "user-ip", "client_ip", "UserIP", "uip", "station_ip"):
        if is_valid_online_ip(params.get(key)):
            return params[key]
    page = re.sub(r"//[^\r\n]*", "", page)
    for name in ("v46ip", "ss5", "v4ip"):
        value = first_regex(page, rf"\b{name}\s*=\s*['\"]([0-9.]+)['\"]")
        if is_valid_online_ip(value):
            return value
    raw = first_regex(page, r"\bss3\s*=\s*['\"]([0-9a-fA-F]{8})['\"]")
    if raw:
        ip = ".".join(str(b) for b in bytes.fromhex(raw))
        if is_valid_online_ip(ip):
            return ip
    return fallback


def login_failure(reply, password, ip):
    data = parse_jsonp_object(reply)
    code = value_from_json(data, "ret_code") or value_from_json(data, "result") or "未知"
    reason = first_json_message(reply) or "未收到有效认证响应"
    message = f"（{code}）{reason}"
    if password:
        message = message.replace(password, "[隐藏]").replace(quote(password, safe=""), "[隐藏]")
    message = re.sub(r"(?i)(password|pwd|token|cookie)\s*[:=]\s*\S+", "[已隐藏]", message)
    return f"登录失败{trim_for_display(message)}，认证 IP {ip}"


def logout_failure(reply):
    data = parse_jsonp_object(reply)
    code = value_from_json(data, "result") or "未知"
    msg = first_json_message(reply) or "网关未返回明确结果"
    msg = re.sub(r"(?i)(password|pwd|token|cookie)\s*[:=]\s*\S+", "[已隐藏]", msg)
    return f"注销未成功（{code}）：{trim_for_display(msg)}"


ONLINE_TEXT = "当前账号已在线！"
OFFLINE_TEXT = "当前未登录，请点击联网按钮！"
LOGOUT_DONE = "已注销，请登录新账号！"
SWITCH_TEXT = "已在线，切换账号请先点击注销按钮！"
UNKNOWN_SESSION = "未能确认本机在线账号或联网方式，请刷新后重试"


@dataclass(frozen=True)
class PortalSession:
    uid: str
    ip: str

    @property
    def student(self):
        return self.uid.strip().removeprefix(",0,").partition("@")[0]

    @property
    def operator(self):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", self.student):
            return None
        domain = self.uid.strip().partition("@")[2].lower()
        return {"": 0, "tust": 0, "unicom": 1, "cmcc": 2, "telecom": 3}.get(domain)

    def matches(self, account, operator):
        return self.operator == operator and self.student == PortalSession(account, "").student

    def notice(self, account, operator):
        if not self.uid:
            return OFFLINE_TEXT if self.ip else UNKNOWN_SESSION
        if self.operator is None:
            return UNKNOWN_SESSION
        if self.matches(account, operator):
            return ONLINE_TEXT
        return f"当前{self.student}（{OPERATORS[self.operator][0]}）{SWITCH_TEXT}"


def unicom_student(account):
    return re.sub(r"@unicom$", "", account.strip().removeprefix(",0,"), flags=re.I)


def portal_success(response, success_text):
    start, end = response.find("{"), response.rfind("}")
    if 0 <= start < end:
        try:
            data = json.loads(response[start:end + 1])
        except ValueError:
            return False
        if "result" in data:
            return str(data["result"]) == "1"
    return success_text in response


def parse_plan(source):
    fields = {}
    rows = re.findall(r"<label\b[^>]*>([^<>]+)</label>\s*(?:</div>\s*)?<div\b[^>]*>(.*?)</div>",
                      source, re.I | re.S)
    for label, value in rows:
        key = re.sub(r"[\s：:]", "", html.unescape(label))
        text = re.sub(r"<small\b[^>]*>.*?</small>|<[^>]*>", " ", value, flags=re.I | re.S)
        fields[key] = " ".join(html.unescape(text).split())
    return fields


def format_unicom(source, account):
    fields = parse_plan(source)
    if not fields.get("账号") or unicom_student(fields["账号"]) != account:
        return f"账号：{account}\n状态：未知（未获取到该账号的套餐信息）\n流量：不限量"
    state = fields.get("状态")
    status = ("正常" if state == "正常" else "欠费") if state else "未知"
    lines = [f"账号：{fields['账号']}", f"状态：{status}", f"套餐：{fields.get('套餐') or '未知'}", "流量：不限量"]
    lines.extend(f"{k}：{fields.get(k) or '未知'}" for k in ("计费方式", "计费周期", "到期日期"))
    online = extract_json_mb(source, "ipCount")
    if online >= 0:
        lines.append(f"当前在线：{online} 台")
    return "\n".join(lines)


USS_LOCK_NOTICE = "由于连续多次登录失败，您的账号已被系统锁定，请于半小时后再次尝试操作或联系网管中心解除锁定！"


class UssRejected(RuntimeError):
    pass


class UssGuard:
    """Per-account USS cooldown, independent of the portal or wired login."""
    def __init__(self):
        self.deadlines = {}
        self.submitted = False
        self.last_warning = ""

    @staticmethod
    def key(account):
        student = account.strip().removeprefix(",0,").split("@", 1)[0]
        return hashlib.sha256(student.encode("utf-8")).hexdigest()

    def notice(self, account):
        key = self.key(account)
        file = APP_DIR / ("uss-pause-" + key)
        try:
            until = max(self.deadlines.get(key, 0), int(file.read_text("ascii")))
        except (OSError, ValueError):
            until = self.deadlines.get(key, 0)
        if until > time.time():
            return USS_LOCK_NOTICE
        if until:
            self.deadlines.pop(key, None)
            try:
                file.unlink(missing_ok=True)
            except OSError:
                pass
        return ""

    def begin(self, account):
        self.submitted = False
        self.last_warning = self.notice(account)
        if self.last_warning:
            raise UssRejected(self.last_warning)

    def check(self, page, account):
        text = re.sub(r"\s+", "", html.unescape(page))
        if re.search(r"(?:账号|账户)(?:已被系统|已被|已)锁定", text) and ("半小时" in text or "30分钟" in text):
            key = self.key(account)
            until = int(time.time()) + 1800
            self.deadlines[key] = until
            try:
                APP_DIR.mkdir(parents=True, exist_ok=True)
                (APP_DIR / ("uss-pause-" + key)).write_text(str(until), encoding="ascii")
            except OSError:
                pass  # Keep the in-memory cooldown even if the disk is unavailable.
            self.last_warning = self.notice(account)
        elif self.submitted and "login/verify" in text and "checkcode" in text:
            self.last_warning = "自助服务返回登录页，已停止重试。请先在学校自助服务网页确认登录状态。"
        if self.last_warning:
            raise UssRejected(self.last_warning)


class UnicomWifi:
    """Dedicated portal and USS session for WiFi only. Never handles a wired login."""
    def __init__(self):
        self.guard = UssGuard()
        self.cookies = CookieJar()
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(self.cookies))
        self.uss_account = None
        self.host = USS_HOSTS[1]
        self.portal_query = ""
        self.uss_path = ""

    def _request(self, url, timeout, form=None):
        # Use one cookie jar, language and client identity through the entire USS redirect chain.
        headers = {"User-Agent": HTTP_UA, "Accept": "*/*",
                   "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6", "Cache-Control": "no-cache"}
        if url.startswith(PORTAL_HOST + ":801/"):
            headers["Referer"] = PORTAL_HOST + "/"
        elif url.startswith(self.host + "/"):
            headers["Referer"] = self.host + "/login/"
        body = None
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            headers["Origin"] = self.host
            body = urlencode(form).encode("utf-8")
        with self.opener.open(Request(url, data=body, headers=headers), timeout=timeout) as response:
            final = urlparse(response.geturl())
            if url == PORTAL_HOST + "/":
                if response.status != 200 or final.hostname != portal_hostname(PORTAL_HOST):
                    return ""
                self.portal_query = final.query
            if url.startswith(self.host + "/"):
                self.uss_path = final.path
            raw = response.read()
            charset = response.headers.get_content_charset() or "utf-8"
            try:
                return raw.decode(charset)
            except (UnicodeDecodeError, LookupError):
                return raw.decode("gb18030", errors="replace")

    def get(self, url, timeout=10):
        return self._request(url, timeout)

    def post_form(self, url, data, timeout=12):
        return self._request(url, timeout, data)

    def login_url(self, ip, account, password, operator_index):
        suffix = OPERATORS[operator_index][1]
        unicom = operator_index == 1
        if unicom:
            account = unicom_student(account)
        params = {
            "callback": "dr1009" if unicom else "dr1239",
            "login_method": "1",
            "user_account": f",0,{account}{suffix}",
            "user_password": password,
            "wlan_user_ip": ip,
            "wlan_user_ipv6": "" if unicom else get_local_ipv6(),
            "wlan_user_mac": "000000000000",
            "wlan_ac_ip": AC_IP,
            "wlan_ac_name": AC_NAME,
            "jsVersion": "4.1.3",
            "terminal_type": "1",
            "lang": "zh-cn",
            "v": "5662" if unicom else "1873",
        }
        return PORTAL_LOGIN + "?" + urlencode(params) + ("&lang=zh" if unicom else "")

    def unbind_url(self, ip, account):
        params = {"callback": "dr1002", "user_account": unicom_student(account) + "@unicom",
                  "wlan_user_mac": "000000000000", "wlan_user_ip": str(ip_to_unsigned_int(ip)),
                  "jsVersion": "4.1.3", "v": "2056", "lang": "zh"}
        return PORTAL_LOGOUT.rsplit("/", 1)[0] + "/mac/unbind?" + urlencode(params)

    def logout_url(self, ip, operator_index=0):
        params = {
            "callback": "dr1003",
            "login_method": "1",
            "user_account": "drcom",
            "user_password": "123",
            "ac_logout": "1",
            "register_mode": "1",
            "wlan_user_ip": ip,
            "wlan_user_ipv6": "",
            "wlan_vlan_id": "1",
            "wlan_user_mac": "000000000000",
            "wlan_ac_ip": "",
            "wlan_ac_name": "",
            "jsVersion": "4.1.3",
            "v": "8864" if operator_index == 1 else "9016",
            "lang": "zh",
        }
        return PORTAL_LOGOUT + "?" + urlencode(params)

    def query_uss_flow(self, account, password):
        self.guard.begin(account)
        errors = []
        for host in (USS_HOSTS[1], USS_HOSTS[0]):
            if self.host != host or self.uss_account != account:
                self.cookies.clear()
            self.host, self.uss_account = host, account
            try:
                return self._query_host(account, password)
            except UssRejected:
                raise
            except ValueError as exc:
                errors.append(str(exc))
            except Exception as exc:
                errors.append("请求异常 " + type(exc).__name__)
            if self.guard.submitted:
                break
        raise RuntimeError(" / ".join(dict.fromkeys(errors)))

    def _query_host(self, account, password):
        login_page = self.get(self.host + "/login/", timeout=5)
        self.guard.check(login_page, account)
        if unicom_student(parse_plan(login_page).get("账号", "")) == account:
            return login_page
        checkcode = first_regex(login_page, r'name="checkcode"\s+value="([^"]*)"')
        action = first_regex(login_page, r'<form\s+action="([^"]*login/verify[^"]*)"') or "/login/verify"
        if not checkcode:
            raise ValueError("未取得自助服务登录表单")
        self.get(f"{self.host}/login/randomCode?t={int(time.time() * 1000)}", timeout=10)
        if urlparse(absolute_uss_url(action, self.host)).hostname != urlparse(self.host).hostname:
            raise ValueError("自助服务登录地址不符")
        self.guard.submitted = True
        dashboard = self.post_form(
            absolute_uss_url(action, self.host),
            {
                "foo": "",
                "bar": "",
                "checkcode": checkcode,
                "account": account,
                "password": password,
                "code": "",
            },
            timeout=12,
        )
        self.guard.check(dashboard, account)
        if not parse_plan(dashboard).get("账号") and not self.uss_path.startswith("/login"):
            dashboard = self.get(f"{self.host}/dashboard", timeout=6)
            self.guard.check(dashboard, account)
        owner = parse_plan(dashboard).get("账号")
        if not owner:
            self.cookies.clear()
            if self.uss_path.startswith("/login") or 'name="checkcode"' in dashboard:
                raise ValueError("自助服务返回登录页，未建立会话")
            raise ValueError("已收到页面，未识别到套餐账号")
        if unicom_student(owner) != account:
            self.cookies.clear()
            raise ValueError("自助服务返回了其他账号，未显示其套餐")
        return dashboard

    def _portal_session(self, local_ip):
        self.portal_query = ""
        try:
            page = self.get(PORTAL_HOST + "/", timeout=4)
        except Exception:
            return "", local_ip
        uid = extract_drcom_uid(page).strip()
        return uid, portal_ipv4(page, local_ip, self.portal_query)

    @staticmethod
    def _internet_available(local_ip):
        # Use the interface that routes to the portal. No USS cookies, proxy or redirects.
        conn = http.client.HTTPConnection("www.msftconnecttest.com", timeout=2,
                                          source_address=(local_ip, 0))
        try:
            conn.request("GET", "/connecttest.txt", headers={"Cache-Control": "no-cache"})
            response = conn.getresponse()
            return response.status == 200 and response.read(64).strip() == b"Microsoft Connect Test"
        except (OSError, http.client.HTTPException):
            return False
        finally:
            conn.close()

    def _confirm_session(self, expected, target, local_ip):
        # The portal can acknowledge login before the session becomes visible.
        # Only poll read-only endpoints. Never replay credentials while waiting.
        status = "网关尚未确认本机在线，请稍后重试联网"
        for delay in (0.4, 0.7, 1.1):
            time.sleep(delay)
            uid, ip = self._portal_session("")
            if uid and uid.lower().removeprefix(",0,") != expected:
                return False, PortalSession(uid, ip).notice(unicom_student(expected), 1)
            if ip and ip != target:
                return False, "网关地址已变化，请重新点击联网"
            if not uid or not ip:
                status = "网关尚未确认本机在线，请稍后重试联网"
                continue
            if self._internet_available(local_ip):
                return True, ""
            status = "网关显示本机在线，外网检测未通过，可刷新或重试联网"
        return False, status

    def session(self, retry=False):
        session = PortalSession(*self._portal_session(""))
        if retry and not session.ip:
            time.sleep(0.6)
            session = PortalSession(*self._portal_session(""))
        return session

    def disconnect(self, session):
        # Only use the freshly observed gateway session. USS lists can include other devices.
        if not session.uid and session.ip:
            return OFFLINE_TEXT, "等待登录结果", False
        if session.operator is None or not session.ip:
            return UNKNOWN_SESSION, "请重新检测后注销", bool(session.uid)
        if session.operator == 1:
            try:
                self.get(self.unbind_url(session.ip, session.student), timeout=4)
            except Exception:
                pass  # Missing MAC bindings do not prevent a Radius logout.
        try:
            reply = self.get(self.logout_url(session.ip, session.operator))
            if portal_success(reply, "注销成功"):
                return session.student + LOGOUT_DONE, "等待登录结果", False
            failure = logout_failure(reply)
        except Exception as exc:
            failure = "注销请求异常：" + type(exc).__name__
        after = self.session(retry=True)
        if after.uid and after.operator is not None:
            state = f"当前{after.student}（{OPERATORS[after.operator][0]}）仍在线"
        else:
            state = after.notice("", -1)
        return f"{failure}，{state}", "请核对网关状态", bool(after.uid or not after.ip)

    def login(self, account, password):
        account = unicom_student(account)
        if not account:
            return "请填写学号", "等待查询", False
        local_ip = get_route_ipv4(portal_hostname(PORTAL_HOST))
        session = self.session(retry=True)
        ip = session.ip
        expected = (account + "@unicom").lower()
        current = session.matches(account, 1)
        if session.uid and not current:
            return session.notice(account, 1), self.plan_detail(account, password), True
        if not ip:
            return "未取得校园网侧 IP，请稍后重试", "请检查路由器或 WiFi 连接", False
        active = bool(current and ip and self._internet_available(local_ip))
        problem_status = ""
        if current and not active:
            problem_status = ("网关显示本机在线，外网检测未通过，可刷新或重试联网"
                              if ip else "未取得校园网侧 IP，请刷新")
        submitted = not active
        if submitted:
            try:
                reply = self.get(self.login_url(ip, account, password, 1))
            except (OSError, http.client.HTTPException):
                # The server may have received a request whose reply was lost.
                reply = None
            if reply is not None and not portal_success(reply, "认证成功") and not is_already_online(reply):
                return login_failure(reply, password, ip), "未联网，暂不查询套餐", False
            active, problem_status = self._confirm_session(expected, ip, local_ip)
            if not active and reply is None:
                problem_status = "未收到认证响应，" + problem_status

        detail = self.plan_detail(account, password)
        return (ONLINE_TEXT if active else problem_status or OFFLINE_TEXT), detail, active or SWITCH_TEXT in problem_status

    def plan_detail(self, account, password):
        dashboard = ""
        problem = ""
        if password:
            try:
                dashboard = self.query_uss_flow(account, password)
            except RuntimeError as exc:
                problem = str(exc)
            except Exception:
                problem = "自助服务查询失败"
        detail = format_unicom(dashboard, account) if password else "请输入密码以查询套餐"
        if self.guard.last_warning and problem:
            detail = f"账号：{account}\n自助服务：{self.guard.last_warning}"
        elif problem and not dashboard:
            detail = f"账号：{account}\n状态：未知\n查询提示：{problem}"
        return detail


class CampusClient:
    def __init__(self):
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))
        self.portal_host = PORTAL_HOSTS[0]
        self.wifi = UnicomWifi()

    def get(self, url, timeout=10):
        text, _final_url = self.get_with_final_url(url, timeout=timeout)
        return text

    def get_with_final_url(self, url, timeout=10):
        headers = {
            "User-Agent": HTTP_UA,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
        }
        if self.is_drcom_portal() and portal_hostname(url) == portal_hostname(self.portal_host):
            headers["Referer"] = self.portal_plain_api("")
        req = Request(url, headers=headers)
        diag_log("HTTP GET start", portal_host=self.portal_host, url=sanitize_url(url), timeout=timeout, headers=headers)
        try:
            with self.opener.open(req, timeout=timeout) as res:
                text = res.read().decode("utf-8", errors="replace")
                final_url = res.geturl()
                diag_log(
                    "HTTP GET done",
                    status=getattr(res, "status", ""),
                    final_url=sanitize_url(final_url),
                    length=len(text),
                    body=response_summary(text),
                )
                return text, final_url
        except Exception as exc:
            diag_log("HTTP GET error", url=sanitize_url(url), error=safe_error_message(exc), raw_error=repr(exc))
            raise

    def post_form(self, url, data, timeout=12):
        body = urlencode(data).encode("utf-8")
        req = Request(
            url,
            data=body,
            headers={
                "User-Agent": HTTP_UA,
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": USS_LOGIN,
            },
        )
        safe_data = dict(data)
        if "password" in safe_data:
            safe_data["password"] = "<redacted>"
        diag_log("HTTP POST start", url=sanitize_url(url), data=safe_data, timeout=timeout)
        try:
            with self.opener.open(req, timeout=timeout) as res:
                text = res.read().decode("utf-8", errors="replace")
                diag_log("HTTP POST done", status=getattr(res, "status", ""), final_url=sanitize_url(res.geturl()), length=len(text), body=response_summary(text))
                return text
        except Exception as exc:
            diag_log("HTTP POST error", url=sanitize_url(url), error=safe_error_message(exc), raw_error=repr(exc))
            raise

    def portal_url(self, ip):
        return (
            f"{self.portal_host}/a79.htm?"
            f"wlanuserip={quote(ip)}&wlanacname={quote(AC_NAME)}&wlanacip={quote(AC_IP)}"
        )

    def login_page_url(self, ip=""):
        if self.is_drcom_portal():
            return self.portal_plain_api("a79.htm")
        return self.portal_url(ip) if ip else self.portal_host

    def portal_api(self, path):
        parsed = urlparse(self.portal_host)
        host = parsed.hostname or self.portal_host.replace("http://", "").replace("https://", "")
        scheme = parsed.scheme or "http"
        return f"{scheme}://{host}:801/eportal/portal/{path}"

    def portal_plain_api(self, path):
        parsed = urlparse(self.portal_host)
        host = parsed.hostname or self.portal_host.replace("http://", "").replace("https://", "")
        scheme = parsed.scheme or "http"
        return f"{scheme}://{host}/{path}"

    def is_drcom_portal(self):
        return portal_hostname(self.portal_host) == "59.67.0.245"

    def login_url(self, ip, account, password, operator_index):
        suffix = OPERATORS[operator_index][1]
        params = {
            "callback": "dr1239",
            "login_method": "1",
            "user_account": f",0,{account}{suffix}",
            "user_password": password,
            "wlan_user_ip": ip,
            "wlan_user_ipv6": get_local_ipv6(),
            "wlan_user_mac": "000000000000",
            "wlan_ac_ip": AC_IP,
            "wlan_ac_name": AC_NAME,
            "jsVersion": "4.1.3",
            "terminal_type": "1",
            "lang": "zh-cn",
            "v": "1873",
        }
        return self.portal_api("login") + "?" + urlencode(params)

    def drcom_login_url(self, account, password):
        params = [
            ("callback", random_callback("dr")),
            ("DDDDD", account),
            ("upass", password),
            ("hid1", ""),
            ("hid2", str(int(time.time() * 1000))),
            ("0MKKey", "123456"),
            ("R1", "0"),
            ("R2", ""),
            ("R3", "0"),
            ("R6", "0"),
            ("para", "00"),
            ("v6ip", ""),
            ("terminal_type", "1"),
            ("lang", "zh-cn"),
            ("jsVersion", "4.1.3"),
            ("v", str(random.randint(1000, 9999))),
            ("lang", "zh"),
        ]
        return self.portal_plain_api("drcom/login") + "?" + urlencode(params)

    def drcom_status_url(self):
        params = {
            "callback": random_callback("dr"),
            "jsVersion": "4.X",
            "v": str(random.randint(1000, 9999)),
            "lang": "zh",
        }
        return self.portal_plain_api("drcom/chkstatus") + "?" + urlencode(params)

    def drcom_captcha_url(self):
        return self.portal_api("captcha/index") + f"?v={int(time.time() * 1000)}"

    def logout_url(self, ip):
        params = {
            "callback": "dr1003",
            "login_method": "1",
            "user_account": "drcom",
            "user_password": "123",
            "ac_logout": "1",
            "register_mode": "1",
            "wlan_user_ip": ip,
            "wlan_user_ipv6": "",
            "wlan_vlan_id": "1",
            "wlan_user_mac": "000000000000",
            "wlan_ac_ip": "",
            "wlan_ac_name": "",
            "jsVersion": "4.1.3",
            "v": "9016",
            "lang": "zh",
        }
        return self.portal_api("logout") + "?" + urlencode(params)

    def drcom_logout_url(self):
        params = {
            "callback": random_callback("dr"),
            "jsVersion": "4.1.3",
            "v": str(random.randint(1000, 9999)),
            "lang": "zh",
        }
        return self.portal_plain_api("drcom/logout") + "?" + urlencode(params)

    def drcom_mac_unbind_url(self, ip, account, mac="000000000000"):
        params = {
            "callback": random_callback("dr"),
            "user_account": account or "",
            "wlan_user_mac": mac or "000000000000",
            "wlan_user_ip": str(ip_to_unsigned_int(ip)),
            "jsVersion": "4.1.3",
            "v": str(random.randint(1000, 9999)),
            "lang": "zh",
        }
        return self.portal_api("mac/unbind") + "?" + urlencode(params)

    def online_list_url(self, ip):
        ip_number = str(ip_to_unsigned_int(ip))
        params = {
            "callback": "dr1019",
            "user_account": "",
            "user_password": "123",
            "wlan_user_mac": "000000000000",
            "wlan_user_ip": ip_number,
            "curr_user_ip": ip_number,
            "jsVersion": "4.1.3",
            "v": "3344",
            "lang": "zh",
        }
        return self.portal_api("online_list") + "?" + urlencode(params)

    def load_config_url(self, ip):
        params = {
            "callback": random_callback("dr"),
            "program_index": "",
            "wlan_vlan_id": "0",
            "wlan_user_ip": base64.b64encode(ip.encode("ascii")).decode("ascii"),
            "wlan_user_ipv6": "",
            "wlan_user_ssid": "",
            "wlan_user_areaid": "",
            "wlan_ac_ip": "",
            "wlan_ap_mac": "000000000000",
            "gw_id": "000000000000",
            "jsVersion": "4.X",
            "v": str(random.randint(1000, 99999)),
            "lang": "zh",
        }
        return self.portal_api("page/loadConfig") + "?" + urlencode(params)

    def load_user_info_url(self, ip, account, program_index, page_index, mac):
        params = {
            "callback": random_callback("dr"),
            "lang": "zh",
            "program_index": program_index,
            "page_index": page_index,
            "user_account": account,
            "wlan_user_ip": str(ip_to_unsigned_int(ip)),
            "wlan_user_mac": mac or "000000000000",
            "jsVersion": "4.1.3",
            "v": str(random.randint(1000, 99999)),
        }
        return self.portal_api("page/loadUserInfo") + "?" + urlencode(params)

    def uss_online_list_url(self, host=USS_HOST):
        nonce = random.random()
        stamp = int(time.time() * 1000)
        return f"{host}/dashboard/getOnlineList?t={nonce}&order=asc&_={stamp}"

    def query_uss_flow(self, account, password):
        self.wifi.guard.begin(account)
        last_error = None
        for host in USS_HOSTS:
            try:
                return self.query_uss_flow_from_host(host, account, password)
            except UssRejected:
                raise
            except Exception as exc:
                if self.wifi.guard.submitted:
                    raise
                last_error = exc
                diag_log("USS flow host failed", host=host, error=safe_error_message(exc), raw_error=repr(exc))
        raise RuntimeError(safe_error_message(last_error) if last_error else "USS dashboard has no flow")

    def query_uss_online_state(self, account, password):
        source = self.query_uss_flow(account, password)
        ips = extract_online_ips(source)
        return source, ips

    def query_uss_flow_from_host(self, host, account, password):
        diag_log("USS flow start", host=host, account="<account>")
        login_page = self.get(f"{host}/login/?302=LI", timeout=10)
        self.wifi.guard.check(login_page, account)
        checkcode = first_regex(login_page, r'name="checkcode"\s+value="([^"]*)"')
        action = first_regex(login_page, r'<form\s+action="([^"]*login/verify[^"]*)"') or "/login/verify"
        if not checkcode:
            diag_log("USS flow missing checkcode", host=host, body=response_summary(login_page))
            raise RuntimeError("USS checkcode not found")
        self.get(f"{host}/login/randomCode?t={int(time.time() * 1000)}", timeout=10)
        self.wifi.guard.submitted = True
        dashboard = self.post_form(
            absolute_uss_url(action, host),
            {
                "foo": "",
                "bar": "",
                "checkcode": checkcode,
                "account": account,
                "password": password,
                "code": "",
            },
            timeout=12,
        )
        self.wifi.guard.check(dashboard, account)
        if not has_uss_flow_values(dashboard):
            dashboard = self.get(f"{host}/dashboard", timeout=10)
            self.wifi.guard.check(dashboard, account)
        if not has_uss_flow_values(dashboard):
            diag_log("USS flow no dashboard flow", host=host, body=response_summary(dashboard))
            raise RuntimeError("USS dashboard has no flow")
        try:
            dashboard += "\n" + self.get(self.uss_online_list_url(host), timeout=8)
        except Exception as exc:
            dashboard += f"\nUSS在线设备查询失败：{safe_error_message(exc)}"
        diag_log("USS flow done", host=host, flow=parse_flow(dashboard), current_account=is_current_account(dashboard, account), body=response_summary(dashboard))
        return dashboard

    def query_drcom_flow(self, ip, account, status_source=""):
        diag_log("DRCOM flow start", ip=ip, account="<account>", mac=extract_drcom_mac(status_source))
        config = self.get(self.load_config_url(ip), timeout=8)
        config_json = parse_jsonp_object(config)
        data = config_json.get("data") if isinstance(config_json, dict) else {}
        program_index = value_from_json(data, "program_index")
        page_index = value_from_json(data, "page_index")
        mac = extract_drcom_mac(status_source) or "000000000000"
        if not program_index or not page_index:
            diag_log("DRCOM flow missing page ids", config=response_summary(config))
            raise RuntimeError("Dr.COM loadConfig 缺少 program_index/page_index")
        user_info = self.get(self.load_user_info_url(ip, account, program_index, page_index, mac), timeout=8)
        if not has_flow_values(user_info):
            message = first_json_message(user_info) or "Dr.COM loadUserInfo 没有返回可用流量字段"
            diag_log("DRCOM flow no values", message=message, user_info=response_summary(user_info))
            raise RuntimeError(message)
        diag_log("DRCOM flow done", flow=parse_flow(user_info), current_account=is_current_account(user_info, account), body=response_summary(user_info))
        return config + "\n" + user_info

    def login(self, account, password, operator_index, mode="auto"):
        if mode != "wired":
            account = PortalSession(account, "").student
            if operator_index == 1:
                return self.wifi.login(account, password)
        status, detail, active = self._original_login(account, password, operator_index, mode)
        if mode == "wifi" and active and not status.endswith(SWITCH_TEXT) and status != UNKNOWN_SESSION:
            status = ONLINE_TEXT
        return status, detail, active

    def _original_login(self, account, password, operator_index, mode="auto"):
        diag_log("LOGIN start", mode=mode, account="<account>", operator_index=operator_index, operator=OPERATORS[operator_index][0])
        ip = self.select_campus_network(mode)
        diag_log("LOGIN selected portal", mode=mode, portal_host=self.portal_host, ip=ip, drcom=self.is_drcom_portal())
        if self.is_drcom_portal():
            return self.drcom_login(account, password, ip)
        if mode == "wifi":
            session = self.wifi.session()
            if session.uid:
                return (session.notice(account, operator_index),
                        self._selected_detail(account, password, operator_index, session.ip), True)
            ip = session.ip or ip
        source = ""
        if mode != "wifi":
            try:
                source = self.get(self.portal_url(ip), timeout=8)
            except Exception:
                pass
        if contains_any(source, "注销页", "olflow="):
            diag_log("EPORTAL already connected by portal page", ip=ip, flow=parse_flow(source), current_account=is_current_account(source, account), body=response_summary(source))
            return "\u5f53\u524d\u8bbe\u5907\u5df2\u8fde\u63a5", format_flow(parse_flow(source), source, local_ip=ip), True

        login_url = self.login_url(ip, account, password, operator_index)
        diag_log("EPORTAL login request", url=sanitize_url(login_url), ip=ip, operator_suffix=OPERATORS[operator_index][1])
        result = self.get(login_url, timeout=10)
        diag_log("EPORTAL login response", success=contains_any(result, "\u534f\u8bae\u8ba4\u8bc1\u6210\u529f", '"result":"1"', "\u8ba4\u8bc1\u6210\u529f"), already_online=is_already_online(result), error=classify_login_error(result), body=response_summary(result))
        if contains_any(result, "\u534f\u8bae\u8ba4\u8bc1\u6210\u529f", '"result":"1"', "\u8ba4\u8bc1\u6210\u529f"):
            flow_source = result + self.safe_extra_flow(ip, account, password)
            diag_log("EPORTAL success decision", ip=ip, flow=parse_flow(flow_source), current_account=is_current_account(flow_source, account))
            return f"\u767b\u5f55\u6210\u529f\uff1a\u8bbe\u5907 IP {ip}", format_flow(parse_flow(flow_source), flow_source, local_ip=ip), True
        if is_already_online(result):
            flow_source = result + self.safe_extra_flow(ip, account, password)
            diag_log("EPORTAL already-online decision", ip=ip, flow=parse_flow(flow_source), current_account=is_current_account(flow_source, account), body=response_summary(flow_source))
            return f"\u8be5\u8d26\u53f7\u5df2\u767b\u5f55\uff1a\u8bbe\u5907 IP {ip}", format_flow(parse_flow(flow_source), flow_source, local_ip=ip), True
        diag_log("EPORTAL failure decision", error=classify_login_error(result), body=response_summary(result))
        return classify_login_error(result), "\u6d41\u91cf\uff1a\u672a\u77e5", False

    def drcom_login(self, account, password, ip):
        diag_log("DRCOM login start", portal_host=self.portal_host, ip=ip, account="<account>")
        preflight = ""
        try:
            index_page = self.get(self.portal_plain_api(""), timeout=5)
            preflight += "\n" + index_page
            ip = extract_drcom_ipv4(index_page) or ip
            diag_log("DRCOM preflight root page", extracted_ip=extract_drcom_ipv4(index_page), effective_ip=ip, online=is_drcom_online(index_page, ip), body=response_summary(index_page))
        except Exception:
            pass
        try:
            preflight += "\n" + self.get(self.online_list_url(ip), timeout=5)
        except Exception as exc:
            preflight += f"\nDr.COM登录预检失败：{safe_error_message(exc)}"
        if is_captcha_required(preflight):
            diag_log("DRCOM captcha required before login", body=response_summary(preflight))
            return captcha_required_message(self.login_page_url(ip)), "\u6d41\u91cf\uff1a\u7b49\u5f85\u767b\u5f55\u7ed3\u679c", False
        drcom_url = self.drcom_login_url(account, password)
        diag_log("DRCOM login request", url=sanitize_url(drcom_url), ip=ip)
        result = self.get(drcom_url, timeout=10)
        diag_log("DRCOM login response", length=len(result), failure=is_drcom_login_failure(result), online=is_drcom_online(result, ip), body=response_summary(result))
        status = ""
        try:
            time.sleep(1)
            post_page = self.get(self.portal_plain_api(""), timeout=6)
            ip = extract_drcom_ipv4(post_page) or ip
            status += post_page
            diag_log("DRCOM post-login root page", extracted_ip=extract_drcom_ipv4(post_page), effective_ip=ip, online=is_drcom_online(post_page, ip), body=response_summary(post_page))
        except Exception as exc:
            status += f"\nDrCOM登录后页面检查失败：{safe_error_message(exc)}"
        try:
            status += "\n" + self.get(self.drcom_status_url(), timeout=6)
            ip = extract_drcom_ipv4(status) or ip
            diag_log("DRCOM chkstatus", extracted_ip=extract_drcom_ipv4(status), effective_ip=ip, online=is_drcom_online(status, ip), body=response_summary(status))
        except Exception as exc:
            status += f"\nDrCOM状态检查失败：{safe_error_message(exc)}"
        if is_captcha_required(preflight + "\n" + result + "\n" + status):
            diag_log("DRCOM captcha required after login", body=response_summary(preflight + "\n" + result + "\n" + status))
            return captcha_required_message(self.login_page_url(ip)), "\u6d41\u91cf\uff1a\u7b49\u5f85\u767b\u5f55\u7ed3\u679c", False
        if is_drcom_login_failure(preflight + "\n" + result + "\n" + status):
            diag_log("DRCOM failure decision", error=classify_login_error(preflight + "\n" + result + "\n" + status), body=response_summary(preflight + "\n" + result + "\n" + status))
            return classify_login_error(preflight + "\n" + result + "\n" + status), "\u6d41\u91cf\uff1a\u672a\u77e5", False
        flow_source = preflight + "\n" + result + "\n" + status + self.safe_extra_flow(ip, account, password)
        drcom_connected = has_drcom_success_usage_page(flow_source, ip)
        diag_log("DRCOM final decision inputs", drcom_connected=drcom_connected, uss_or_fallback_flow=has_flow_values(flow_source), flow=parse_flow(flow_source), current_account=is_current_account(flow_source, account), ip=ip)
        if drcom_connected:
            return f"\u767b\u5f55\u6210\u529f\uff1a\u8bbe\u5907 IP {ip}", format_flow(parse_flow(flow_source), flow_source, local_ip=ip), True
        diag_log("DRCOM uncertain decision", body=response_summary(flow_source))
        return "登录请求已发送，但未检测到在线状态", format_flow(parse_flow(flow_source), flow_source, local_ip=ip), False

    def refresh(self, account, password, operator_index=0, mode="auto"):
        if mode == "wired":
            return self._original_refresh(account, password)
        return self._inspect(account, password, operator_index)

    def _original_refresh(self, account, password):
        # Wired login uses the plain campus account regardless of the WiFi selector.
        return self._inspect(account, password, 0)

    def logout(self, account="", operator_index=0, mode="auto"):
        if mode == "wired":
            return self._original_logout(account)
        session = self.wifi.session(retry=True)
        if not session.uid and not session.ip and mode == "auto":
            wired = self._wired_session()
            if wired.uid and wired.operator is not None:
                return self._disconnect_drcom()
        return self.wifi.disconnect(session)

    def _original_logout(self, account=""):
        self.select_campus_network("wired")
        if self.is_drcom_portal():
            return self._disconnect_drcom()
        return self.wifi.disconnect(self.wifi.session(retry=True))

    def _disconnect_drcom(self):
        self.portal_host = PORTAL_HOSTS[1]
        try:
            status = self.get(self.drcom_status_url(), timeout=6)
        except Exception:
            return UNKNOWN_SESSION, "请重新检测后注销", True
        live = PortalSession(extract_drcom_uid(status), extract_drcom_ipv4(status))
        if live.operator is None or not live.ip:
            return UNKNOWN_SESSION, "请重新检测后注销", True
        mac = extract_drcom_mac(status) or "000000000000"
        try:
            self.get(self.drcom_mac_unbind_url(live.ip, live.uid, mac), timeout=8)
        except Exception as exc:
            diag_log("DRCOM mac unbind failed", error=safe_error_message(exc))
        try:
            reply = self.get(self.drcom_logout_url(), timeout=10)
            if is_drcom_logout_success(reply):
                return live.student + LOGOUT_DONE, "等待登录结果", False
            failure = logout_failure(reply)
        except Exception as exc:
            failure = "注销请求异常：" + type(exc).__name__
        after = self._wired_session()
        return failure, after.notice("", -1), bool(after.uid or not after.ip)

    def detect(self, account, password, operator_index=0, mode="auto"):
        if mode == "wired":
            return self._inspect(account, password, 0)
        return self._inspect(account, password, operator_index)

    def _wired_session(self):
        # Read-only fallback for the wired Dr.COM portal after restarting the app.
        original = self.portal_host
        try:
            self.portal_host = PORTAL_HOSTS[1]
            data = self.get(self.drcom_status_url(), timeout=3)
            return PortalSession(extract_drcom_uid(data).strip(), extract_drcom_ipv4(data))
        except Exception:
            return PortalSession("", "")
        finally:
            self.portal_host = original

    def _selected_detail(self, account, password, operator, ip):
        student = PortalSession(account, "").student
        if not student or not password:
            return "请填写学号和密码"
        if operator == 1:
            return self.wifi.plan_detail(student, password)
        try:
            # Never merge another user's portal traffic into the selected USS dashboard.
            source = self.query_uss_flow(student, password)
            owner = parse_plan(source).get("账号", "")
            valid = (owner in {student, student + (OPERATORS[operator][1] or "@tust")}
                     if owner else is_current_account(source, student))
            if valid:
                return format_flow(parse_flow(source), source, local_ip=ip)
            return "未取得所选账号的流量信息"
        except Exception:
            return "流量信息暂不可用"

    def _inspect(self, account, password, operator):
        session = self.wifi.session()
        wired = False
        if not session.uid and not session.ip:
            session = self._wired_session()
            wired = True
        status = session.notice(account, operator)
        online = bool(session.uid)
        if not wired and session.matches(account, 1) and operator == 1:
            online = bool(session.ip and self.wifi._internet_available(get_route_ipv4(portal_hostname(PORTAL_HOST))))
            if not online:
                status = "网关显示本机在线，外网检测未通过，可刷新或重试联网"
        detail = self._selected_detail(account, password, operator, session.ip)
        return status, detail, online

    def safe_extra_flow(self, ip, account, password):
        parts = []
        if self.is_drcom_portal():
            try:
                status = self.get(self.drcom_status_url(), timeout=6)
                ip = extract_drcom_ipv4(status) or ip
                parts.append(status)
                parts.append(self.query_drcom_flow(ip, account, status))
            except Exception as exc:
                diag_log("DRCOM extra flow skipped", error=safe_error_message(exc))
        try:
            parts.append(self.get(self.online_list_url(ip), timeout=8))
        except Exception as exc:
            parts.append(f"online_list查询失败：{safe_error_message(exc)}")
        try:
            parts.append(self.query_uss_flow(account, password))
        except Exception as exc:
            parts.append(f"USS\u67e5\u8be2\u5931\u8d25\uff1a{safe_error_message(exc)}")
        return "\n" + "\n".join(parts)

    def select_campus_network(self, mode="auto"):
        return select_campus_network(self, mode)




UI_BG = "#F2F6FA"
CARD_BG = "#FFFFFF"
TEXT = "#152C41"
MUTED = "#51667C"
BORDER = "#D9E3ED"
PRIMARY = "#007F7B"
PRIMARY_HOVER = "#006864"
SOFT = "#E1F5F1"
FIELD = "#F8FAFC"
REPOSITORY = "https://github.com/gethub-15/TUST-Campus-Network-Auto-Login----Android-and-Windows-"
FONT = "Microsoft YaHei UI"


def work_area():
    """Use the usable desktop, excluding the taskbar and docked toolbars."""
    from ctypes.wintypes import RECT

    area = RECT()
    if sys.platform == "win32" and ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(area), 0):
        return area.left, area.top, area.right - area.left, area.bottom - area.top
    root = tk._default_root
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def campus_banner(master, width, height):
    """Render the bundled JPEG at display DPI via Windows GDI+, without Pillow."""
    from contextlib import ExitStack
    from ctypes import byref, c_int, c_uint, c_void_p

    class StartupInput(ctypes.Structure):
        _fields_ = [("version", c_uint), ("callback", c_void_p), ("no_thread", c_int), ("no_codecs", c_int)]

    def check(status):
        if status:
            raise OSError(f"Banner renderer returned {status}")

    # GDI+ uses DWORD-aligned scan lines. Tk's native PPM format uses RGB.
    gdi = ctypes.WinDLL("gdiplus")
    token, photo, surface, graphics = (c_void_p() for _ in range(4))
    width = max(4, (width + 3) // 4 * 4)
    with ExitStack() as release:
        check(gdi.GdiplusStartup(byref(token), byref(StartupInput(1)), None))
        release.callback(gdi.GdiplusShutdown, token)
        check(gdi.GdipLoadImageFromFile(str(resource_path("assets/desktop/campus.jpg")), byref(photo)))
        release.callback(gdi.GdipDisposeImage, photo)
        w, h = c_uint(), c_uint()
        check(gdi.GdipGetImageWidth(photo, byref(w)))
        check(gdi.GdipGetImageHeight(photo, byref(h)))
        # Cover the header and trim the old thumbnail's rounded edges.
        scale = max(width / (w.value - 44), height / (h.value - 4))
        dw, dh = int(w.value * scale) + 1, int(h.value * scale) + 1
        buf = ctypes.create_string_buffer(width * height * 3)
        check(gdi.GdipCreateBitmapFromScan0(width, height, width * 3, 0x21808, buf, byref(surface)))
        release.callback(gdi.GdipDisposeImage, surface)
        check(gdi.GdipGetImageGraphicsContext(surface, byref(graphics)))
        try:
            check(gdi.GdipSetInterpolationMode(graphics, 7))  # HighQualityBicubic
            check(gdi.GdipSetPixelOffsetMode(graphics, 4))
            check(gdi.GdipDrawImageRectI(graphics, photo, (width - dw) // 2, round((height - dh) * .56), dw, dh))
            brush = c_void_p()
            area = (c_int * 4)(0, 0, width, height)
            check(gdi.GdipCreateLineBrushFromRectI(byref(area), 0xF306253E, 0x09032B42, 0, 0, byref(brush)))
            try:
                check(gdi.GdipFillRectangleI(graphics, brush, 0, 0, width, height))
            finally:
                gdi.GdipDeleteBrush(brush)
        finally:
            gdi.GdipDeleteGraphics(graphics)
        rgb = bytearray(buf.raw)
        rgb[0::3], rgb[2::3] = rgb[2::3], rgb[0::3]
        data = f"P6\n{width} {height}\n255\n".encode("ascii") + rgb
        return tk.PhotoImage(master=master, data=data, format="PPM")


def rounded(canvas, x, y, right, bottom, r, fill, outline="", width=1, tags=(), *, backdrop=None):
    """Nine-slice surface. Cache only the DPI-scaled corners, not whole windows."""
    x, y, right, bottom = map(round, (x, y, right, bottom))
    r = min(round(r), (right - x) // 2, (bottom - y) // 2)
    if r < 1:
        return
    edge = outline or fill
    root = canvas.winfo_toplevel()
    # For nested shapes the visible background is the enclosing surface.
    bg = backdrop or canvas["bg"]
    key = (bg, fill, edge, r, width)
    if key not in root.corner_cache:

        def rgb(hex_value):
            return tuple(bytes.fromhex(hex_value[1:]))

        def pixel(distance):
            t = max(0.0, min(1.0, distance - r + 0.5))
            u = max(0.0, min(1.0, distance - r + 0.5 + width))
            return "#%02x%02x%02x" % tuple(
                round(t * b + (1 - t) * (u * e + (1 - u) * f)) for b, e, f in palette
            )

        palette = tuple(zip(rgb(bg), rgb(edge), rgb(fill)))
        rows = [[pixel(((i + 0.5 - r) ** 2 + (j + 0.5 - r) ** 2) ** 0.5) for i in range(r)] for j in range(r)]
        corners = []
        for dy in (1, -1):
            for dx in (1, -1):
                photo = tk.PhotoImage(master=root, width=r, height=r)
                photo.put(" ".join("{" + " ".join(row[::dx]) + "}" for row in rows[::dy]))
                corners.append(photo)
        root.corner_cache[key] = corners
    canvas.create_rectangle(x, y, right, bottom, fill=edge, outline="", tags=tags)
    if edge != fill:
        canvas.create_rectangle(
            x + width, y + width, right - width, bottom - width, fill=fill, outline="", tags=tags
        )
    for (cx, cy), img in zip(
        ((x, y), (right - r, y), (x, bottom - r), (right - r, bottom - r)), root.corner_cache[key]
    ):
        canvas.create_image(cx, cy, image=img, anchor="nw", tags=tags)


class RoundedCanvas(tk.Canvas):
    def __init__(self, parent, radius=12, fill=CARD_BG, outline=BORDER, width=1, **kwargs):
        super().__init__(parent, highlightthickness=0, bd=0, bg=parent["bg"], width=1, **kwargs)
        self.radius = radius
        self.fill = fill
        self.outline = outline
        self.outline_width = width
        self.bind("<Configure>", self._redraw)

    def _redraw(self, event=None):
        self.delete("shape")
        rounded(
            self,
            1,
            1,
            self.winfo_width() - 2,
            self.winfo_height() - 2,
            self.radius,
            fill=self.fill,
            outline=self.outline,
            width=self.outline_width,
            tags="shape",
        )
        self.tag_lower("shape")


class RoundButton(tk.Canvas):
    def __init__(
        self,
        parent,
        text,
        command,
        bg,
        fg,
        hover=None,
        outline=None,
        height=42,
        font_size=14,
        icon=None,
        width=1,
        bold=True,
    ):
        self.ui = parent.winfo_toplevel()
        self.p = self.ui.px
        super().__init__(
            parent,
            height=self.p(height),
            width=self.p(width),
            bd=0,
            highlightthickness=0,
            bg=parent["bg"],
            cursor="hand2",
            takefocus=True,
        )
        self.text, self.command, self.icon = text, command, icon
        self.default_bg, self.default_fg, self.hover = bg, fg, hover or bg
        self.outline, self.enabled, self.hovered = outline, True, False
        self.font = tkfont.Font(family=FONT, size=-self.p(font_size), weight="bold" if bold else "normal")
        for key in ("<Configure>", "<FocusIn>", "<FocusOut>"):
            self.bind(key, self.draw)
        for key in ("<Button-1>", "<Return>", "<space>"):
            self.bind(key, self._click)
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))

    def _set_hover(self, hovered):
        self.hovered = hovered
        self.draw()

    def _click(self, event=None):
        if self.enabled and self.command:
            self.command()
        return "break"

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        self.configure(cursor="hand2" if enabled else "arrow")
        self.draw()

    def set_text(self, text):
        self.text = text
        self.draw()

    def draw(self, event=None):
        self.delete("all")
        p = self.p
        w, h = self.winfo_width(), self.winfo_height()
        active = self.enabled and self.hovered
        fill = (self.hover if active else self.default_bg) if self.enabled else "#EFF3F7"
        fg = self.default_fg if self.enabled else "#708196"
        edge = self.outline if self.enabled else None
        if not self.enabled and self.text == "网络已连接":
            fill, fg = SOFT, PRIMARY_HOVER
        if self.focus_get() is self:
            edge = "#1299BD"
        rounded(self, 1, 1, w - 2, h - 2, p(10), fill=fill, outline=edge or fill, width=p(1))
        mid = w / 2
        if self.icon and self.enabled:
            img = self.ui.images[self.icon]
            tw = self.font.measure(self.text)
            gap = p(7) if self.text else 0
            if tw + img.width() + gap + 6 <= w:
                self.create_image((w - tw - gap) / 2, h / 2, image=img)
                mid += (img.width() + gap) / 2
        self.create_text(mid, h / 2, text=self.text, fill=fg, font=self.font)


class DropArrowButton(RoundButton):
    def __init__(self, parent, command):
        super().__init__(parent, "", command, FIELD, TEXT, "#E5EFF4", icon="down", height=32)
        self.configure(width=max(40, self.p(32)), bg=FIELD)

    def set_expanded(self, expanded):
        self.icon = "up" if expanded else "down"
        self.draw()


class EyeButton(RoundButton):
    def __init__(self, parent, command):
        super().__init__(parent, "", command, FIELD, TEXT, "#E5EFF4", icon="hidden", height=32, width=36)
        self.configure(bg=FIELD)

    def set_visible(self, visible):
        self.icon = "eye" if visible else "hidden"
        self.draw()


class ToggleCheck(RoundButton):
    def __init__(self, parent, variable, text):
        self.variable = variable
        super().__init__(
            parent, text, self.toggle, CARD_BG, TEXT, width=192, height=29, font_size=13, bold=False
        )

    def toggle(self):
        self.variable.set(not self.variable.get())
        self.draw()

    def draw(self, event=None):
        self.delete("all")
        p = self.p
        selected = self.variable.get()
        side = p(17)
        y = self.winfo_height() / 2
        rounded(
            self,
            2,
            y - side / 2,
            2 + side,
            y + side / 2,
            p(4),
            fill=PRIMARY if selected else CARD_BG,
            outline=PRIMARY if selected else "#8DA2B6",
        )
        if selected:
            self.create_image(2 + side / 2, y, image=self.ui.images["check"])
        self.create_text(
            p(27),
            y,
            anchor="w",
            text=self.text,
            font=self.font,
            fill=PRIMARY if self.focus_get() is self or self.hovered else MUTED,
        )


class OperatorBar(tk.Canvas):
    """Four visible choices; programmatic changes do not submit another query."""

    def __init__(self, parent, variable):
        self.ui = parent.winfo_toplevel()
        self.var = variable
        self.labels = [item[0] for item in OPERATORS]
        super().__init__(
            parent,
            height=self.ui.px(40),
            width=1,
            bg=CARD_BG,
            bd=0,
            highlightthickness=0,
            takefocus=True,
            cursor="hand2",
        )
        self.var.trace_add("write", self.draw)
        self.bind("<Button-1>", self.select)
        for key in ("<Configure>", "<FocusIn>", "<FocusOut>"):
            self.bind(key, self.draw)
        for key, step in (("Left", -1), ("Right", 1), ("Up", -1), ("Down", 1)):
            self.bind("<" + key + ">", lambda e, d=step: self.choose((self.current() + d) % len(self.labels)))

    def current(self, index=None):
        if index is None:
            return self.labels.index(self.var.get()) if self.var.get() in self.labels else 0
        self.var.set(self.labels[index])

    def choose(self, index):
        if index != self.current():
            self.current(index)
            self.event_generate("<<ComboboxSelected>>")
        return "break"

    def select(self, event):
        self.focus_set()
        self.choose(max(0, min(len(self.labels) - 1, event.x * len(self.labels) // self.winfo_width())))

    def draw(self, *_):
        self.delete("all")
        p = self.ui.px
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            return
        track = "#EFF3F7"
        rounded(
            self, 1, 1, w - 2, h - 2, p(11), fill=track, outline=PRIMARY if self.focus_get() is self else ""
        )
        step = (w - 2 * p(4)) / len(self.labels)
        for i, label in enumerate(self.labels):
            x = p(4) + i * step
            active = i == self.current()
            if active:
                rounded(
                    self, x, p(4), x + step, h - p(4), p(8), fill=CARD_BG,
                    outline="#B7D5DB", width=p(1), backdrop=track, tags="selected"
                )
            self.create_text(
                x + step / 2,
                h / 2,
                text=label,
                fill=PRIMARY_HOVER if active else MUTED,
                font=(FONT, -min(p(13), max(10, int((step - 4) / 4))), "bold" if active else "normal"),
            )


class PlaceholderEntry(tk.Entry):
    def __init__(self, parent, placeholder="", show_char="", **kwargs):
        self.placeholder = placeholder
        self.placeholder_color = kwargs.pop("placeholder_color", "#94A3B8")
        self.normal_color = kwargs.get("fg", TEXT)
        self.show_char = show_char
        self.placeholder_active = False
        super().__init__(parent, **kwargs)
        self.bind("<FocusIn>", self._clear_placeholder, add=True)
        self.bind("<FocusOut>", self._maybe_placeholder, add=True)
        self.put_placeholder()

    def put_placeholder(self):
        if not self.get():
            self.placeholder_active = True
            self.configure(fg=self.placeholder_color, show="")
            self.delete(0, "end")
            self.insert(0, self.placeholder)

    def _clear_placeholder(self, event=None):
        if self.placeholder_active:
            self.placeholder_active = False
            self.configure(fg=self.normal_color, show=self.show_char)
            self.delete(0, "end")

    def _maybe_placeholder(self, event=None):
        if not self.get():
            self.put_placeholder()

    def value(self):
        return "" if self.placeholder_active else self.get()

    def set_value(self, value):
        self.placeholder_active = False
        self.configure(fg=self.normal_color, show=self.show_char)
        self.delete(0, "end")
        if value:
            self.insert(0, value)
        else:
            self.put_placeholder()

    def set_show_char(self, show_char):
        self.show_char = show_char
        if not self.placeholder_active:
            self.configure(show=show_char)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        diag_log("APP started", version="1.4", log_path=DIAG_LOG_PATH)
        self.title("天科校网 v1.4")
        self._set_initial_geometry()
        self.configure(bg=UI_BG)
        self.option_add("*Font", "{Microsoft YaHei UI} 10")
        self.client = CampusClient()
        self.password_visible = False
        self.saved_accounts = {}
        self._stored_default = ""
        self.account_order = []
        self._loading_account = False
        self._detect_timer = None
        self._pending = None
        self._revision = 0
        self._active = False
        self._password_edited = False
        self._results = SimpleQueue()
        self.account_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.last_mode = "auto"
        self.corner_cache = {}
        self._set_window_icon()
        self._build_ui()
        self._load_config()
        self.protocol("WM_DELETE_WINDOW", self.confirm_exit)
        self.account_var.trace_add("write", self._account_changed)
        self.password_var.trace_add("write", self._password_changed)
        self.password_entry.bind("<FocusOut>", self._password_complete, add=True)
        self.operator_combo.bind("<<ComboboxSelected>>", self._update_operator_labels)
        self._update_operator_labels()
        self._schedule_detection(300, startup=True)

    def px(self, value):
        return round(value * self.scale)

    def _set_initial_geometry(self):
        left, top, sw, sh = work_area()
        dpi = float(self.tk.call("tk", "scaling")) * 72 / 96
        self.scale = min(2, max(1, round(dpi * 4) / 4))
        self.scale = min(self.scale, max(1, (sw - 30) / 430), max(1, (sh - 100) / 458))
        p = self.px
        available_w = max(300, sw - p(32))
        available_h = max(260, sh - p(74))
        wide = available_w >= p(766)
        width = min(available_w, p(872 if wide else 498))
        height = min(available_h, p(478 if wide else 796))
        self.minsize(min(p(406), width), min(p(414), height))
        x = left + max(0, (sw - width) // 2)
        y = top + max(0, (sh - height - p(40)) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _set_window_icon(self):
        path = resource_path("assets/desktop")
        self.iconbitmap(default=str(path / "tust.ico"))
        dpi = min((100, 125, 150, 175, 200), key=lambda d: abs(d - self.scale * 100))
        self.images = {
            name: tk.PhotoImage(file=str(path / f"{name}{dpi}.png"))
            for name in (
                "github",
                "eye",
                "hidden",
                "up",
                "down",
                "wifi",
                "wired",
                "logout",
                "refresh",
                "check",
            )
        }

    def _build_ui(self):
        p = self.px
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "Vertical.TScrollbar",
            width=p(10),
            arrowsize=p(10),
            gripcount=0,
            troughcolor=FIELD,
            background="#C3D2DF",
            borderwidth=0,
            bordercolor=FIELD,
            lightcolor=FIELD,
            darkcolor=FIELD,
            arrowcolor=MUTED,
        )
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, bg=UI_BG, highlightthickness=0, bd=0, width=1, height=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.page_scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.page_scrollbar.set)
        self.content = tk.Frame(self.canvas, bg=UI_BG)
        self.content_window = self.canvas.create_window((0, 0), window=self.content, anchor="nw")
        self.canvas.bind("<Configure>", self._resize_content)
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)
        self._header()
        self.form_canvas, self.form_panel = self._card()
        self.form_panel.columnconfigure(1, weight=1)
        self.form_panel.rowconfigure(5, weight=1)
        self._heading(self.form_panel, "连接设置").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(p(3), p(14))
        )
        for i, name in enumerate(("学号", "密码", "联网方式"), 1):
            tk.Label(self.form_panel, text=name, bg=CARD_BG, fg=MUTED, font=(FONT, -p(14)), padx=0).grid(
                row=i, column=0, sticky="w", padx=(0, p(16)), pady=(0, p(10))
            )
        self.account_entry = self._input(1, self.account_var, "请输入学号")
        self.password_entry = self._input(2, self.password_var, "请输入密码", password=True)
        self.operator_var = tk.StringVar(value=OPERATORS[0][0])
        self.operator_combo = OperatorBar(self.form_panel, self.operator_var)
        self.operator_combo.grid(row=3, column=1, sticky="ew", pady=(0, p(10)))
        self.save_var = tk.BooleanVar(value=True)
        self.save_check = ToggleCheck(self.form_panel, self.save_var, "保存账号密码到本机")
        self.save_check.grid(row=4, column=1, sticky="w")
        self.login_buttons_frame = bar = tk.Frame(self.form_panel, bg=CARD_BG)
        bar.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(p(12), 0))
        for i, fraction in enumerate((4, 4, 3)):
            bar.columnconfigure(i, weight=fraction, uniform="actions")
        self.wired_login_button = RoundButton(
            bar, "网线联网", lambda: self.login("wired"), SOFT, "#006F70", "#C8EFE8", icon="wired"
        )
        self.wifi_login_button = RoundButton(
            bar, "WiFi联网", lambda: self.login("wifi"), PRIMARY, CARD_BG, PRIMARY_HOVER, icon="wifi"
        )
        self.logout_button = RoundButton(bar, "注销", self.logout, CARD_BG, TEXT, FIELD, BORDER, icon="logout")
        for i, button in enumerate((self.wired_login_button, self.wifi_login_button, self.logout_button)):
            button.grid(row=0, column=i, sticky="ew", padx=(p(8) if i else 0, 0))
        self._build_account_history_overlay()
        self.status_canvas, self.status_shell = self._card()
        self.status_msg_var = tk.StringVar(value="等待操作")
        self.flow_msg_var = tk.StringVar(value="等待登录结果")
        self.logged_in = False
        self.connected_status = ""
        self.connected_mode = ""
        self._build_status_panel()
        self.status_msg_var.trace_add("write", self._status_style)
        self.flow_msg_var.trace_add("write", self._render_details)
        self._render_details()
        self._wide = None
        self._layout_job = None

    def _header(self):
        p = self.px
        self.banner = b = tk.Canvas(self.content, bg="#10374B", bd=0, highlightthickness=0, takefocus=True)
        self.horizon = b.create_image(0, 0, anchor="nw")
        self.banner_size = self.banner_photo = None
        self.brand_font = tkfont.Font(family=FONT, size=-p(26), weight="bold")
        self.brand_left = 0
        b.create_text(p(25), p(35), text="天科校网", font=self.brand_font, fill="#FFFFFF",
                      anchor="w", tags="brand")
        b.create_text(p(26), p(66), text="校园网一键连接    ·    v1.4", font=(FONT, -p(13)),
                      fill="#E7F7FF", anchor="w", tags="brand")
        self.repo_x = x = p(52) + self.brand_font.measure("天科校网")
        self.repo_y = y = p(35)
        r = p(16)
        disc = b.create_oval(x-r, y-r, x+r, y+r, fill="white", outline="", width=p(2), tags=("brand", "repo"))
        b.create_image(x, y, image=self.images["github"], tags=("brand", "repo"))

        def hover(active):
            b.configure(cursor="hand2" if active else "")
            b.itemconfigure(disc, fill="#BCEBFD" if active else "white")

        b.tag_bind("repo", "<Enter>", lambda _: hover(True))
        b.tag_bind("repo", "<Leave>", lambda _: hover(False))
        b.tag_bind("repo", "<Button-1>", lambda _: self._open_repository())
        b.bind("<FocusIn>", lambda _: b.itemconfigure(disc, outline="#55DDFF"))
        b.bind("<FocusOut>", lambda _: b.itemconfigure(disc, outline=""))
        for key in ("<Return>", "<space>"):
            b.bind(key, lambda _: (self._open_repository(), "break")[1])

    def _fit_banner(self, width, height, left):
        self.banner.place(x=0, y=0, width=width, height=height)
        self.banner.move("brand", left - self.brand_left, 0)
        self.brand_left = left
        if self.banner_size == (width, height):
            return
        self.banner_size = (width, height)
        try:
            self.banner_photo = campus_banner(self, width, height)
        except (OSError, AttributeError, tk.TclError):
            self.banner_photo = None
        self.banner.itemconfigure(self.horizon, image=self.banner_photo or "")

    def _open_repository(self):
        try:
            if webbrowser.open(REPOSITORY):
                return
        except (OSError, webbrowser.Error):
            pass
        self.show_notice("无法打开默认浏览器，请手动访问\n" + REPOSITORY)

    def _card(self):
        card = RoundedCanvas(self.content, radius=self.px(18), height=1)
        frame = tk.Frame(card, bg=CARD_BG)
        pad = self.px(21)
        frame.place(x=pad, y=pad, relwidth=1, relheight=1, width=-2 * pad, height=-2 * pad)
        return card, frame

    def _heading(self, parent, text):
        return tk.Label(
            parent,
            text=text,
            font=(FONT, -self.px(17), "bold"),
            height=1,
            fg=TEXT,
            bg=CARD_BG,
            anchor="w",
            padx=0,
            pady=0,
        )

    def _input(self, row, var, hint, password=False):
        p = self.px
        frame = RoundedCanvas(self.form_panel, radius=p(9), fill=FIELD, height=p(44))
        frame.grid(row=row, column=1, sticky="ew", pady=(0, p(10)))
        edit = PlaceholderEntry(
            frame,
            textvariable=var,
            placeholder=hint,
            show_char="*" if password else "",
            bg=FIELD,
            fg=TEXT,
            relief="flat",
            bd=0,
            insertbackground=PRIMARY,
            selectbackground=PRIMARY,
            font=(FONT, -p(15)),
            width=1,
        )
        if password:
            button = self.eye_button = EyeButton(frame, self.toggle_password)
            edit.bind("<Return>", lambda event: self.focus_operator())
        else:
            self.account_entry_canvas = frame
            button = self.account_history_button = DropArrowButton(frame, self._toggle_account_history)
            edit.bind("<Return>", lambda event: self.password_entry.focus_set())
        edit.place(x=p(13), rely=0.5, anchor="w", relwidth=1, width=-p(62))
        button.place(relx=1, x=-p(5), rely=0.5, anchor="e")
        for key, active in (("<FocusIn>", True), ("<FocusOut>", False)):
            edit.bind(key, lambda event, a=active: self._focus_input(frame, a), add=True)
        frame.bind("<Button-1>", lambda e: edit.focus_set())
        return edit

    def _focus_input(self, canvas, active):
        canvas.outline = PRIMARY if active else BORDER
        canvas.outline_width = self.px(2) if active else 1
        canvas._redraw()

    def _delete_account(self, account):
        if account not in self.saved_accounts:
            return
        if not messagebox.askyesno("删除本机账号",
                f"删除本机保存的账号 {account} 和密码？\n不会注销当前网络或删除学校账号。",
                parent=self, default=messagebox.NO, icon="warning"):
            return
        accounts = {k: v for k, v in self.saved_accounts.items() if k != account}
        order = [k for k in self.account_order if k != account]
        current = self._stored_default if self._stored_default in accounts else ""
        try:
            self._write_accounts(accounts, order, current)
        except OSError:
            messagebox.showerror("删除失败", "无法更新本机账号文件，请稍后重试。", parent=self)
            return
        self.saved_accounts, self.account_order = accounts, order
        self._collapse_account_history()
        if self._account() == account:
            self._cancel_detection()
            self._password_edited = False
            self._loading_account = True
            try:
                self.account_entry.set_value("")
                self.password_entry.set_value("")
                if self.password_visible:
                    self.toggle_password()
                self.operator_combo.current(0)
                self.last_mode = "auto"
                self._update_operator_labels()
            finally:
                self._loading_account = False
            self.connected_mode = ""
            self.logged_in = False
            if not self._active:
                self._apply_connection_state(False)
            self._set_result("已删除本机保存的账号", "请选择或输入账号")
        self.account_history_button.focus_set()

    def _build_account_history_overlay(self):
        self.account_history_expanded = False
        self.account_history_panel = RoundedCanvas(
            self.content,
            radius=16,
            fill="#E7EFF4",
            outline="#9ACBC8",
            width=1,
            height=46,
        )
        inner = tk.Frame(self.account_history_panel, bg="#E7EFF4")
        win = self.account_history_panel.create_window((1, 1), window=inner, anchor="nw")
        self.account_history_panel.bind(
            "<Configure>",
            lambda e: self.account_history_panel.itemconfigure(
                win,
                width=max(2, e.width - 2),
                height=max(2, e.height - 2),
            ),
            add=True,
        )
        inner.grid_columnconfigure(0, weight=1)
        inner.grid_rowconfigure(0, weight=1)
        self.history_view = tk.Canvas(inner, bg="#E7EFF4", bd=0, highlightthickness=0, height=1, width=1)
        self.history_view.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self.history_scroll = ttk.Scrollbar(inner, orient="vertical", command=self.history_view.yview)
        self.history_view.configure(yscrollcommand=self.history_scroll.set)
        self.history_rows = tk.Frame(self.history_view, bg="#E7EFF4")
        self.history_rows.grid_columnconfigure(0, weight=1)
        rows_win = self.history_view.create_window(0, 0, window=self.history_rows, anchor="nw")
        self.history_view.bind("<Configure>", lambda e: self.history_view.itemconfigure(rows_win, width=e.width))
        self.history_rows.bind("<Configure>", lambda e: self.history_view.configure(
            scrollregion=(0, 0, e.width, e.height)))
        self.history_buttons = []
        self.account_history_panel.place_forget()
        self.bind_all("<Button-1>", self._maybe_collapse_account_history, add=True)

    def _toggle_account_history(self):
        if self.account_history_expanded:
            self._collapse_account_history()
        else:
            self._expand_account_history()

    def _expand_account_history(self):
        accounts = [account for account in self.account_order if account in self.saved_accounts]
        for child in self.history_rows.winfo_children():
            child.destroy()
        self.history_buttons.clear()
        for index, account in enumerate(accounts):
            # Each control captures the account, never a mutable row index.
            pair = []
            for col, label, action in ((0, account, self._select_saved_account), (1, "×", self._delete_account)):
                button = tk.Button(
                    self.history_rows, text=label, command=lambda key=account, fn=action: fn(key),
                    font=(FONT, -self.px(14), "bold" if col else "normal"),
                    fg="#A62032" if col else TEXT, bg="#FFFFFF", activeforeground="#94182A" if col else TEXT,
                    activebackground="#FFDDE2" if col else "#E1F5F1", anchor="center" if col else "w",
                    cursor="hand2", bd=0, relief="flat", padx=10, pady=3, takefocus=True,
                    highlightthickness=2, highlightcolor="#007F7B", highlightbackground="#E7EFF4")
                button.grid(row=index, column=col, sticky="nsew")
                button.bind("<Enter>", lambda e: e.widget.configure(bg=e.widget["activebackground"]))
                button.bind("<Leave>", lambda e: e.widget.configure(bg="#FFFFFF"))
                button.bind("<Return>", lambda e: e.widget.invoke() or "break")
                button.bind("<Escape>", self._dismiss_history)
                button.bind("<FocusIn>", self._reveal_history_button)
                for key, dy, dx in (("Up", -1, 0), ("Down", 1, 0), ("Left", 0, -1), ("Right", 0, 1)):
                    button.bind("<" + key + ">", lambda e, i=index+dy, c=col+dx: self._focus_history(i, c))
                pair.append(button)
            self.history_buttons.append(pair)
        if not accounts:
            tk.Label(self.history_rows, text="暂无保存账号", bg="#E7EFF4", fg=TEXT,
                     font=("Microsoft YaHei UI", 12), pady=5).grid(sticky="ew")
        if len(accounts) > 4:
            self.history_scroll.grid(row=0, column=1, sticky="ns", pady=6)
        else:
            self.history_scroll.grid_remove()
        self.update_idletasks()
        row_height = self.history_rows.winfo_reqheight() // max(1, len(accounts))
        height = 14 + row_height * max(1, min(4, len(accounts)))
        self.history_view.configure(yscrollincrement=row_height)
        self.history_view.yview_moveto(0)
        self.account_history_panel.configure(height=height)
        self._place_account_history_overlay(height)
        self.account_history_button.set_expanded(True)
        self.account_history_expanded = True
        self._focus_history(accounts.index(self._account()) if self._account() in accounts else 0, 0)

    def _place_account_history_overlay(self, height=None):
        if not self.account_history_expanded and height is None:
            return
        self.update_idletasks()
        height = height or self.account_history_panel.winfo_height()
        x = self.account_entry_canvas.winfo_rootx() - self.content.winfo_rootx()
        y = self.account_entry_canvas.winfo_rooty() - self.content.winfo_rooty() + self.account_entry_canvas.winfo_height()
        width = self.account_entry_canvas.winfo_width()
        self.account_history_panel.place(x=x, y=y, width=width, height=height)
        self.account_history_panel.tk.call("raise", self.account_history_panel._w)

    def _collapse_account_history(self):
        self.account_history_panel.place_forget()
        self.account_history_button.set_expanded(False)
        self.account_history_expanded = False

    def _dismiss_history(self, event=None):
        self._collapse_account_history()
        self.account_history_button.focus_set()
        return "break"

    def _focus_history(self, row, column):
        if 0 <= row < len(self.history_buttons) and column in (0, 1):
            self.history_buttons[row][column].focus_set()
        return "break"

    def _reveal_history_button(self, event):
        view = self.history_view
        top = event.widget.winfo_y()
        bottom = top + event.widget.winfo_height()
        height = view.winfo_height()
        if top < view.canvasy(0) or bottom > view.canvasy(height):
            offset = top if top < view.canvasy(0) else bottom - height
            view.yview_moveto(offset / max(1, self.history_rows.winfo_height()))

    def _maybe_collapse_account_history(self, event):
        if not getattr(self, "account_history_expanded", False):
            return
        widget = event.widget
        allowed = {
            self.account_history_panel,
            self.account_history_button,
            self.account_entry,
        }
        current = widget
        while current is not None:
            if current in allowed:
                return
            current = getattr(current, "master", None)
        self._collapse_account_history()

    def _select_saved_account(self, account):
        self._loading_account = True
        try:
            self.account_entry.set_value(account)
            self._fill_saved_account(account)
            self._collapse_account_history()
            self.password_entry.focus_set()
        finally:
            self._loading_account = False
        self.last_mode = "auto"
        self._update_operator_labels()
        self._schedule_detection(100)

    def _fill_saved_account(self, account):
        account = (account or "").strip()
        data = self.saved_accounts.get(account)
        if not data:
            return
        self.password_entry.set_value(data.get("password", ""))
        operator = data.get("operator", OPERATORS[0][0])
        if operator in [item[0] for item in OPERATORS]:
            self.operator_var.set(operator)

    def _remember_current_account(self):
        account = self._account()
        if not account:
            return
        self.saved_accounts[account] = {
            "password": self._password(),
            "operator": self.operator_var.get(),
        }
        self.account_order = [item for item in self.account_order if item != account]
        self.account_order.insert(0, account)

    def _build_status_panel(self):
        p = self.px
        shell = self.status_shell
        shell.columnconfigure(0, weight=1)
        shell.rowconfigure(1, weight=1)
        top = tk.Frame(shell, bg=CARD_BG)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, p(9)))
        top.columnconfigure(0, weight=1)
        self.detail_title = tk.StringVar(value="流量信息：")
        heading = self._heading(top, "流量信息")
        heading.grid(row=0, column=0, sticky="w")
        self.detail_title.trace_add(
            "write", lambda *_: heading.configure(text=self.detail_title.get().rstrip("："))
        )
        self.refresh_button = RoundButton(
            top,
            "刷新流量",
            self.refresh,
            CARD_BG,
            PRIMARY_HOVER,
            SOFT,
            width=97,
            height=30,
            font_size=13,
            icon="refresh",
            bold=False,
        )
        self.refresh_button.grid(row=0, column=1, sticky="e")
        view = self.info_view = tk.Canvas(
            shell, bg=CARD_BG, width=1, height=1, highlightthickness=0, bd=0, takefocus=1
        )
        view.grid(row=1, column=0, sticky="nsew")
        self.info_scroll = ttk.Scrollbar(shell, orient="vertical", command=view.yview)
        view.configure(yscrollcommand=self.info_scroll.set)
        for key, amount in (("Prior", -1), ("Next", 1)):
            view.bind("<" + key + ">", lambda e, n=amount: view.yview_scroll(n, "pages"))
        view.bind("<Home>", lambda e: view.yview_moveto(0))
        view.bind("<End>", lambda e: view.yview_moveto(1))
        self.status_panel = tk.Frame(view, bg=CARD_BG)
        window = view.create_window(0, 0, window=self.status_panel, anchor="nw")

        def fit(event):
            view.itemconfigure(window, width=event.width)
            self._update_scroll_region()

        view.bind("<Configure>", fit)
        self.status_panel.bind("<Configure>", self._update_scroll_region)
        self.status_panel.columnconfigure(0, weight=1)
        self.status_strip = tk.Frame(self.status_panel)
        self.status_strip.grid(row=0, column=0, sticky="ew", pady=(0, p(10)))
        self.status_strip.columnconfigure(1, weight=1)
        self.dot = tk.Canvas(self.status_strip, width=p(14), height=p(14), bd=0, highlightthickness=0)
        self.dot.grid(row=0, column=0, sticky="nw", padx=(p(10), p(7)), pady=(p(12), 0))
        self.status_label = tk.Label(
            self.status_strip,
            textvariable=self.status_msg_var,
            justify="left",
            font=(FONT, -p(13)),
            anchor="w",
            padx=0,
            pady=0,
            wraplength=p(302),
        )
        self.status_label.grid(row=0, column=1, sticky="ew", padx=(0, p(9)), pady=p(9))
        self.status_label.bind("<Configure>", self._wrap_to_width)
        self.detail_grid = tk.Frame(self.status_panel, bg=CARD_BG)
        self.detail_grid.grid(row=1, column=0, sticky="ew", padx=p(3))
        self.detail_grid.columnconfigure(2, weight=1)
        self.meter = tk.Canvas(self.status_panel, bg=CARD_BG, width=1, height=p(37), bd=0, highlightthickness=0)
        self.meter.bind("<Configure>", self._paint_meter)

    def _status_style(self, *_):
        msg = self.status_msg_var.get()
        if any(word in msg for word in ("失败", "锁定", "超时", "切换账号", "未成功", "错误")):
            bg, ink, dot = "#FFF6E8", "#915213", "#DB8B23"
        elif self._active:
            bg, ink, dot = "#ECF4FF", "#25568C", "#3577BE"
        elif self.logged_in:
            bg, ink, dot = "#E6F7F2", "#06665D", "#099C7F"
        else:
            bg, ink, dot = "#F0F4F8", "#415770", "#788CA3"
        self.status_strip.configure(bg=bg)
        self.status_label.configure(bg=bg, fg=ink)
        self.dot.configure(bg=bg)
        self.dot.delete("all")
        self.dot.create_oval(self.px(3), self.px(3), self.px(11), self.px(11), fill=dot, outline="")
        self.info_view.yview_moveto(0)

    @staticmethod
    def _wrap_to_width(event):
        label = event.widget
        wrap = max(30, event.width - 5)
        if int(label.cget("wraplength")) != wrap:
            label.configure(wraplength=wrap)

    def _render_details(self, *_):
        p = self.px
        for child in self.detail_grid.winfo_children():
            child.destroy()
        lines = self.flow_msg_var.get().splitlines()
        self._usage_bar(lines)
        opts = dict(bg=CARD_BG, font=(FONT, -p(13)), anchor="nw", justify="left", padx=0, pady=0)
        pad = p(4 if len(lines) <= 5 else 1)
        for row, line in enumerate(lines):
            name, colon, value = line.partition("：")
            field = bool(colon and 1 <= len(name) <= 6)
            if field:
                if len(name) == 2:
                    name = "　　".join(name)
                tk.Label(self.detail_grid, text=name, fg=MUTED, **opts).grid(
                    row=row, column=0, sticky="nw", pady=pad
                )
                tk.Label(self.detail_grid, text="：", fg=MUTED, **opts).grid(
                    row=row, column=1, sticky="nw", pady=pad, padx=(0, p(9))
                )
            label = tk.Label(
                self.detail_grid, text=value if field else line, fg=TEXT, wraplength=p(242), **opts
            )
            label.grid(row=row, column=2 if field else 0, columnspan=1 if field else 3, sticky="ew", pady=pad)
            label.bind("<Configure>", self._wrap_to_width)
        self.info_view.yview_moveto(0)

    def _usage_bar(self, lines):
        # Reflect the two displayed numbers only. Never infer quota from the plan.
        p = self.px
        amounts = {}
        for line in lines:
            match = re.fullmatch(r"(已用流量|剩余流量)：(\d{1,15}) MB", line)
            if match:
                amounts[match[1]] = int(match[2])
        if len(amounts) != 2 or not sum(amounts.values()):
            self.meter.grid_remove()
            return
        self.used_share = amounts["已用流量"] / sum(amounts.values())
        self.meter.grid(row=2, column=0, sticky="ew", pady=(p(8), 0))
        self._paint_meter()

    def _paint_meter(self, event=None):
        p = self.px
        c = self.meter
        c.delete("all")
        w = c.winfo_width()
        if w < 10:
            return
        c.create_text(p(3), p(12), anchor="w", font=(FONT, -p(12)), fill=MUTED, text="已用占比")
        c.create_text(
            w - p(3),
            p(12),
            anchor="e",
            font=(FONT, -p(13), "bold"),
            fill=PRIMARY_HOVER,
            text=f"{self.used_share:.1%}",
        )
        rounded(c, p(3), p(28), w - p(3), p(35), p(4), fill="#E6EDF3")
        length = (w - 2 * p(3)) * self.used_share
        if length >= 2:
            rounded(c, p(3), p(28), p(3) + length, p(35), p(4), fill=PRIMARY)

    def _update_scroll_region(self, event=None):
        view = self.info_view
        h = self.status_panel.winfo_reqheight()
        view.configure(scrollregion=(0, 0, view.winfo_width(), h))
        if h > view.winfo_height():
            self.info_scroll.grid(row=1, column=1, sticky="ns", padx=(self.px(6), 0))
        else:
            self.info_scroll.grid_remove()
            view.yview_moveto(0)

    def _resize_content(self, event=None):
        if self._layout_job is None:
            self._layout_job = self.after_idle(self._layout_cards)

    def _layout_cards(self):
        self._layout_job = None
        p = self.px
        # Use the root width for the breakpoint; a scrollbar cannot flip it back.
        wide = self.winfo_width() >= p(766)
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if w < 20 or h < 20:
            return
        margin, gap, top = p(14 if w < p(818) else 20), p(14), p(104)
        total = min(w, p(1100 if wide else 590))
        left = (w - total) // 2
        inner = total - 2 * margin
        form_h = max(p(326), self.form_panel.winfo_reqheight() + p(43))
        min_h = top + form_h + margin + (0 if wide else gap + p(186))
        if h < min_h:
            self.page_scrollbar.grid(row=0, column=1, sticky="ns")
        else:
            self.page_scrollbar.grid_remove()
            self.canvas.yview_moveto(0)
        page_h = max(min_h, h)
        self.canvas.itemconfigure(self.content_window, width=w, height=page_h)
        self.canvas.configure(scrollregion=(0, 0, w, page_h))
        # Keep the two panels together when the window is maximized.
        inset = max(0, (page_h - p(574 if wide else 916)) // 2)
        self._fit_banner(w, top - p(12), left)
        body_h = page_h - top - margin - 2 * inset
        top += inset
        if wide:
            col = (inner - gap) // 2
            self.form_canvas.place(x=left + margin, y=top, width=col, height=min(body_h, p(390)))
            self.status_canvas.place(x=left + margin + col + gap, y=top, width=inner - col - gap, height=body_h)
        else:
            self.form_canvas.place(x=left + margin, y=top, width=inner, height=form_h)
            self.status_canvas.place(
                x=left + margin, y=top + form_h + gap, width=inner, height=body_h - form_h - gap
            )
        self._wide = wide
        if self.account_history_expanded:
            self.after_idle(self._place_account_history_overlay)

    def _on_mousewheel(self, event):
        if self.grab_current():
            return
        move = -1 if event.delta > 0 else 1
        if self.account_history_expanded and str(event.widget).startswith(str(self.account_history_panel)):
            self.history_view.yview_scroll(move, "units")
            return "break"
        if str(event.widget).startswith(str(self.status_canvas)) and (
            not self.page_scrollbar.winfo_ismapped() or self.canvas.yview()[1] >= 1
        ):
            start, end = self.info_view.yview()
            if (move < 0 and start > 0) or (move > 0 and end < 1):
                self.info_view.yview_scroll(move, "units")
                return "break"
        if self.page_scrollbar.winfo_ismapped():
            self.canvas.yview_scroll(move, "units")
            return "break"

    def focus_operator(self):
        self.operator_combo.focus_set()
        return "break"

    def toggle_password(self):
        self.password_visible = not self.password_visible
        self.password_entry.set_show_char("" if self.password_visible else "*")
        if hasattr(self.eye_button, "set_visible"):
            self.eye_button.set_visible(self.password_visible)

    def _account(self):
        return self.account_entry.value().strip()

    def _password(self):
        return self.password_entry.value()

    def login(self, mode):
        account, password = self._account(), self._password()
        if not account or not password:
            self._set_result("请先填写学号和密码", "未知")
            self.show_notice("请先填写学号和密码")
            return
        self._save_if_complete()
        operator = self.operator_index()
        self.last_mode = mode
        self._update_operator_labels()
        label = "网线联网中，请稍候..." if mode == "wired" else "WiFi联网中，请稍候..."
        self._run(label, lambda: self.client.login(account, password, operator, mode), connected_mode=mode)

    def logout(self):
        mode = self.last_mode
        self._run("注销中，请稍候...", lambda: self.client.logout(mode=mode))

    def refresh(self):
        self._save_if_complete()
        account, password, operator = self._account(), self._password(), self.operator_index()
        mode = self.last_mode
        self._run("刷新套餐中，请稍候..." if mode != "wired" and operator == 1 else "刷新流量中，请稍候...",
                  lambda: self.client.refresh(account, password, operator, mode))

    def detect(self):
        account, password, operator = self._account(), self._password(), self.operator_index()
        self._detect_timer = None
        if self.save_var.get() and account and password:
            self._save_if_complete()
        self._run("正在检测登录状态...", lambda: self.client.detect(account, password, operator), quiet=True)

    def _update_operator_labels(self, event=None):
        if event is not None:
            self.last_mode = "auto"
        unicom = self.operator_index() == 1 and self.last_mode != "wired"
        self.detail_title.set("套餐信息：" if unicom else "流量信息：")
        self.refresh_button.text = "刷新套餐" if unicom else "刷新流量"
        self.refresh_button.draw()
        if event is not None:
            self._schedule_detection(100)

    def operator_index(self):
        label = self.operator_var.get()
        for index, item in enumerate(OPERATORS):
            if item[0] == label:
                return index
        return 0

    def _account_changed(self, *_):
        if self._loading_account or self.account_entry.placeholder_active:
            return
        self._loading_account = True
        try:
            if self._account() in self.saved_accounts:
                self._fill_saved_account(self._account())
            elif self._password():
                self.password_entry.set_value("")
        finally:
            self._loading_account = False
        self.last_mode = "auto"
        self._update_operator_labels()
        self._schedule_detection(500)

    def _password_changed(self, *_):
        if not self._loading_account and not self.password_entry.placeholder_active:
            # A pause while typing is not permission to send a partial password.
            self._cancel_detection()
            self._password_edited = True
            self.logged_in = False
            if not self._active:
                self._apply_connection_state(False)
            self._set_result("输入完成后按回车或点击刷新", "等待查询")

    def _password_complete(self, event=None):
        if self._password_edited and self._password():
            self._schedule_detection(350)

    def _cancel_detection(self):
        if self._detect_timer is not None:
            self.after_cancel(self._detect_timer)
            self._detect_timer = None
        self._revision += 1
        self._pending = None

    def _schedule_detection(self, delay, startup=False):
        self._password_edited = False
        self._cancel_detection()
        self.logged_in = False
        self.connected_mode = ""
        if not self._active:
            self._apply_connection_state(False)
        self._set_result("正在检测登录状态…" if self._account() else "请填写学号和密码", "等待查询")
        if self._account() or startup:
            self._detect_timer = self.after(delay, self.detect)

    def _run(self, busy_text, func, quiet=False, connected_mode=None):
        if not quiet:
            self._password_edited = False
            self._cancel_detection()
        if self._active:
            if quiet:
                self._pending = self.detect
            return
        self._active = True
        revision = self._revision
        self.client.wifi.guard.last_warning = ""
        self._set_busy(True, busy_text)
        previous = self.flow_msg_var.get()

        def worker():
            try:
                result = func()
            except Exception as exc:
                result = ("检测失败：" if quiet else "操作失败：") + safe_error_message(exc), previous, False
            self._results.put(result)

        def poll():
            if self._results.empty():
                self.after(35, poll)
                return
            result = self._results.get()
            self._active = False
            if revision == self._revision:
                self._finish(*result, quiet, connected_mode)
            else:
                self._set_busy(False, self.status_msg_var.get())
            if self._pending:
                pending, self._pending = self._pending, None
                pending()

        threading.Thread(target=worker, daemon=True).start()
        self.after(35, poll)

    def _set_busy(self, busy, text):
        if busy:
            for button in (self.wired_login_button, self.wifi_login_button, self.logout_button, self.refresh_button):
                button.set_enabled(False)
        else:
            self._apply_connection_state(self.logged_in)
        self.status_msg_var.set(text)
        self._settle_layout()

    def _finish(self, status, flow, logged_in, quiet, connected_mode=None):
        self.logged_in = bool(logged_in)
        if logged_in:
            self.connected_mode = connected_mode or self.connected_mode or (
                "wired" if self.last_mode == "wired" else "wifi")
        else:
            self.connected_mode = ""
        warning = self.client.wifi.guard.last_warning
        if warning:
            flow = warning
            if "半小时" in warning:
                status += "\n自助服务账号已锁定"
        self._set_busy(False, status)
        self.flow_msg_var.set(self._clean_flow(flow))
        self._settle_layout()
        if is_captcha_status(status):
            self.show_captcha_notice(extract_login_url_from_message(status))
        elif not quiet and not warning and not (connected_mode and logged_in) and not (
                status in (ONLINE_TEXT, OFFLINE_TEXT) or status.endswith(SWITCH_TEXT)):
            # Logout can fail while the device is still online. Only explicit successes expire.
            success = status.endswith(LOGOUT_DONE) or (logged_in and (
                status == "流量已刷新" or status.startswith("套餐已刷新：")))
            self.show_notice(status, success=success)

    def _apply_connection_state(self, logged_in):
        if logged_in:
            self.wired_login_button.set_text("网络已连接" if self.connected_mode == "wired" else "网线联网")
            self.wifi_login_button.set_text("网络已连接" if self.connected_mode == "wifi" else "WiFi联网")
            self.wired_login_button.set_enabled(False)
            self.wifi_login_button.set_enabled(False)
            self.logout_button.set_enabled(True)
            self.refresh_button.set_enabled(True)
        else:
            self.wired_login_button.set_text("网线联网")
            self.wifi_login_button.set_text("WiFi联网")
            self.wired_login_button.set_enabled(True)
            self.wifi_login_button.set_enabled(True)
            self.logout_button.set_enabled(True)
            self.refresh_button.set_enabled(True)

    def _set_result(self, status, flow):
        self.status_msg_var.set(status)
        self.flow_msg_var.set(self._clean_flow(flow))
        self._settle_layout()

    def _clean_flow(self, flow):
        flow = str(flow or "等待登录结果").strip()
        for prefix in ("流量：", "流量:"):
            if flow.startswith(prefix):
                flow = flow[len(prefix):].strip()
        return flow or "等待登录结果"

    def _settle_layout(self):
        self.after_idle(self._update_scroll_region)

    def _load_config(self):
        self._vault_unreadable = False
        self._storage_warned = False
        try:
            data, legacy = read_accounts(CONFIG_PATH)
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError):
            self._vault_unreadable = True
            self._storage_warning("无法解密或读取已有账号，已保留原文件。请用原 Windows 用户打开。此次可手动联网，但不会覆盖原记录。")
            return
        if legacy:
            try:
                save_accounts(CONFIG_PATH, data)
            except OSError:
                self._storage_warning("旧账号加密迁移失败，原文件可能仍含明文。请检查当前 Windows 用户和文件权限后重试。")
        raw_accounts = data.get("accounts", {})
        if isinstance(raw_accounts, list):
            raw_accounts = {item["account"]: item for item in raw_accounts
                            if isinstance(item, dict) and item.get("account")}
            data["current_account"] = data.get("current", "")
        if isinstance(raw_accounts, dict):
            self.saved_accounts = {
                str(account): {
                    "password": str(info.get("password", "")) if isinstance(info, dict) else "",
                    "operator": str(info.get("operator", OPERATORS[0][0])) if isinstance(info, dict) else OPERATORS[0][0],
                }
                for account, info in raw_accounts.items()
                if str(account).strip()
            }
        self.account_order = [str(item) for item in data.get("account_order", []) if str(item) in self.saved_accounts]
        for account in self.saved_accounts:
            if account not in self.account_order:
                self.account_order.append(account)

        legacy_account = str(data.get("account", "")).strip()
        if legacy_account and legacy_account not in self.saved_accounts:
            self.saved_accounts[legacy_account] = {
                "password": str(data.get("password", "")),
                "operator": str(data.get("operator", OPERATORS[0][0])),
            }
            self.account_order.insert(0, legacy_account)

        current_account = str(data.get("current_account", data.get("account") or (self.account_order[0] if self.account_order else "")))
        self._stored_default = current_account
        self.account_entry.set_value(current_account)
        if current_account in self.saved_accounts:
            self.password_entry.set_value(self.saved_accounts[current_account].get("password", ""))
        else:
            self.password_entry.set_value(data.get("password", ""))
        operator = data.get("operator", OPERATORS[0][0]) if current_account else OPERATORS[0][0]
        if current_account in self.saved_accounts:
            operator = self.saved_accounts[current_account].get("operator", operator)
        if operator in [item[0] for item in OPERATORS]:
            self.operator_var.set(operator)
        self.save_var.set(bool(data.get("save", True)))
        self.save_check.draw()

    def _storage_warning(self, message):
        if not self._storage_warned:
            self._storage_warned = True
            self.after_idle(lambda: messagebox.showwarning("本机账号存储", message, parent=self))

    def _save_if_complete(self):
        if self._account() and self._password() and not self._vault_unreadable:
            try:
                self._save_config()
            except OSError:
                self._storage_warning("未能加密保存账号，原配置保持不变。请检查当前用户和文件权限。")

    def _save_config(self):
        if self.save_var.get():
            self._remember_current_account()
        else:
            self.saved_accounts.pop(self._account(), None)
            self.account_order = [key for key in self.account_order if key in self.saved_accounts]
        current = self._account() if self.save_var.get() else ""
        self._write_accounts(self.saved_accounts, self.account_order, current)

    def _write_accounts(self, accounts, order, current):
        if self._vault_unreadable:
            raise OSError("账号文件不可用")
        if not accounts:
            CONFIG_PATH.unlink(missing_ok=True)
            self._stored_default = ""
            return
        APP_DIR.mkdir(parents=True, exist_ok=True)
        record = accounts.get(current, {})
        save_accounts(CONFIG_PATH, {
            "current_account": current,
            "account": current,
            "password": record.get("password", ""),
            "operator": record.get("operator", OPERATORS[0][0]),
            "accounts": accounts,
            "account_order": order,
            "save": self.save_var.get(),
        })
        self._stored_default = current

    def show_notice(self, message, *, success=False):
        self._modal(
            "提示",
            str(message),
            confirm_text="确定" if success else "关闭",
            cancel_text=None,
            kind="notice",
            auto_close_ms=1000 if success else None,
        )

    def show_captcha_notice(self, login_url):
        login_url = login_url or self.client.login_page_url()

        def copy_url():
            self.clipboard_clear()
            self.clipboard_append(login_url)
            self.update()

        self._modal(
            "需要网页端验证",
            "已触发随机验证码，请前往网页端验证登录。\n\n" + login_url,
            "前往网页端",
            "复制登录页链接",
            lambda: webbrowser.open(login_url),
            kind="captcha",
            alternative=copy_url,
        )

    def _close_and_save(self):
        self._save_if_complete()
        self.destroy()

    def confirm_exit(self):
        self._modal(
            "退出应用？",
            "确定要退出天科校网吗？",
            confirm_text="退出",
            cancel_text="取消",
            on_confirm=self._close_and_save,
            kind="exit",
        )

    def _modal(
        self,
        title,
        message,
        confirm_text="确定",
        cancel_text="取消",
        on_confirm=None,
        kind="notice",
        auto_close_ms=None,
        alternative=None,
    ):
        # Draw the dialog locally. Never capture the desktop or credentials.
        p = self.px
        overlay = tk.Frame(self, bg="#DDE7EF")
        overlay.place(relwidth=1, relheight=1)
        overlay.lift()
        box = RoundedCanvas(overlay, radius=p(16))
        body = tk.Frame(box, bg=CARD_BG)
        body.place(x=p(22), y=p(20), relwidth=1, relheight=1, width=-p(44), height=-p(40))
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        self._heading(body, title).grid(row=0, column=0, sticky="w")
        text_frame = tk.Frame(body, bg=CARD_BG)
        text_frame.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=p(14))
        detail = tk.Text(
            text_frame,
            bg=CARD_BG,
            fg=MUTED,
            wrap="char",
            height=1,
            width=1,
            bd=0,
            highlightthickness=0,
            font=(FONT, -p(14)),
            takefocus=False,
        )
        detail.insert("1.0", str(message))
        detail.configure(state="disabled")
        scroll = ttk.Scrollbar(text_frame, orient="vertical", command=detail.yview)

        def sync(lo, hi):
            if float(lo) > 0 or float(hi) < 1:
                scroll.pack(side="right", fill="y", before=detail)
            else:
                scroll.pack_forget()
            scroll.set(lo, hi)

        detail.pack(side="left", expand=True, fill="both")
        detail.configure(yscrollcommand=sync)
        actions = tk.Frame(body, bg=CARD_BG)
        actions.grid(row=2, column=0, columnspan=2, sticky="ew")

        def close(callback=None):
            if overlay.winfo_exists():
                overlay.grab_release()
                overlay.destroy()
                if callback:
                    callback()

        if cancel_text:
            actions.columnconfigure(0, weight=1, uniform="buttons")
            RoundButton(
                actions, cancel_text, lambda: close(alternative), FIELD, TEXT, SOFT, BORDER, height=38
            ).grid(row=0, column=0, sticky="ew", padx=(0, p(8)))
            overlay.bind("<Escape>", lambda e: close())
        if alternative:
            RoundButton(body, "×", close, CARD_BG, MUTED, FIELD, width=30, height=30, font_size=19).grid(
                row=0, column=1, sticky="e"
            )
        actions.columnconfigure(1, weight=1, uniform="buttons")
        ok = RoundButton(
            actions, confirm_text, lambda: close(on_confirm), PRIMARY, CARD_BG, PRIMARY_HOVER, height=38
        )
        ok.grid(row=0, column=1, sticky="ew")
        if auto_close_ms:
            overlay.after(auto_close_ms, close)
            overlay.bind("<Escape>", lambda e: close())

        def fit(e):
            width = min(p(448), e.width - p(32))
            font = tkfont.Font(font=detail.cget("font"))
            lines = sum(1 + font.measure(line) // max(1, width - p(64)) for line in str(message).splitlines())
            height = min(e.height - p(32), p(400), p(156) + max(2, lines) * font.metrics("linespace"))
            box.place(relx=0.5, rely=0.5, anchor="center", width=width, height=height)

        overlay.bind("<Configure>", fit)
        if cancel_text:
            for button in actions.winfo_children():
                button.bind("<Escape>", lambda e: close())
        overlay.grab_set()
        ok.focus_set()


def get_local_ipv4(target_host=None):
    if target_host:
        return get_route_ipv4(target_host)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((portal_hostname(PORTAL_HOSTS[0]), 80))
        return sock.getsockname()[0]
    finally:
        sock.close()


def get_local_ipv6():
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6)
        for info in infos:
            ip = info[4][0]
            if ip and not ip.startswith("fe80") and ip != "::1":
                return ip.split("%", 1)[0]
    except Exception:
        pass
    return ""


def get_route_ipv4(host):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((host, 80))
        ip = sock.getsockname()[0]
        if is_bad_local_ip(ip):
            raise RuntimeError(f"获取到无效本机 IP：{ip}")
        return ip
    finally:
        sock.close()


def portal_hostname(portal_host):
    parsed = urlparse(portal_host)
    return parsed.hostname or portal_host.replace("http://", "").replace("https://", "").split("/", 1)[0]


def is_bad_local_ip(ip):
    return (
        not ip
        or ip.startswith("127.")
        or ip.startswith("169.254.")
        or ip == "0.0.0.0"
    )


def portal_candidates_for_mode(mode):
    if mode == "wifi":
        return (PORTAL_HOSTS[0],)
    if mode == "wired":
        return PORTAL_HOSTS
    return PORTAL_HOSTS


def select_campus_network(client=None, mode="auto"):
    diag_log("SELECT portal start", mode=mode, candidates=portal_candidates_for_mode(mode))
    errors = []
    for portal_host in portal_candidates_for_mode(mode):
        host = portal_hostname(portal_host)
        try:
            ip = get_route_ipv4(host)
            diag_log("SELECT candidate route", mode=mode, portal_host=portal_host, host=host, route_ip=ip)
            socket.create_connection((host, 80), timeout=2).close()
            if portal_hostname(portal_host) != "59.67.0.245":
                socket.create_connection((host, 801), timeout=2).close()
            if client is not None:
                client.portal_host = portal_host
                if mode == "wired" and portal_host == PORTAL_HOSTS[0]:
                    resolved_host, resolved_ip = resolve_wired_portal(client, ip)
                    client.portal_host = resolved_host
                    diag_log("SELECT wired resolved", initial_host=portal_host, resolved_host=resolved_host, initial_ip=ip, resolved_ip=resolved_ip)
                    return resolved_ip
            diag_log("SELECT portal success", mode=mode, portal_host=portal_host, ip=ip)
            return ip
        except Exception as exc:
            diag_log("SELECT candidate failed", mode=mode, portal_host=portal_host, error=safe_error_message(exc), raw_error=repr(exc))
            errors.append(f"{portal_host}：{safe_error_message(exc)}")
    detail = "；".join(errors) if errors else "未找到可用校园网登录页"
    raise TimeoutError(f"校园网登录页连接失败，请确认已连接校园网。详情：{detail}")


def resolve_wired_portal(client, ip):
    original_host = client.portal_host
    diag_log("RESOLVE wired start", original_host=original_host, ip=ip)
    probes = [
        client.portal_url(ip),
        original_host + "/",
        original_host + "/a79.htm",
    ]
    for url in probes:
        try:
            text, final_url = client.get_with_final_url(url, timeout=6)
        except Exception:
            diag_log("RESOLVE wired probe error", url=sanitize_url(url))
            continue
        diag_log("RESOLVE wired probe", url=sanitize_url(url), final_url=sanitize_url(final_url), teaching=is_teaching_drcom_entry(text, final_url), extracted_ip=extract_drcom_ipv4(text), body=response_summary(text))
        if is_teaching_drcom_entry(text, final_url):
            client.portal_host = PORTAL_HOSTS[1]
            resolved_ip = extract_drcom_ipv4(text) or get_route_ipv4(portal_hostname(PORTAL_HOSTS[1]))
            diag_log("RESOLVE wired teaching detected", resolved_host=PORTAL_HOSTS[1], resolved_ip=resolved_ip)
            return PORTAL_HOSTS[1], resolved_ip
    diag_log("RESOLVE wired dormitory assumed", resolved_host=original_host, resolved_ip=ip)
    return original_host, ip


def is_teaching_drcom_entry(source, final_url=""):
    host = portal_hostname(final_url) if final_url else ""
    text = source or ""
    return (
        host == "59.67.0.245"
        or "59.67.0.245" in final_url
        or "Dr.COMWebLoginID" in text
        or "v4serip='59.67.0.245" in text
        or 'v4serip="59.67.0.245' in text
        or "/drcom/login" in text
    )


def ip_to_unsigned_int(ip):
    parts = [int(part) for part in ip.split(".")]
    return ((parts[0] << 24) + (parts[1] << 16) + (parts[2] << 8) + parts[3]) & 0xFFFFFFFF


def absolute_uss_url(action, host=USS_HOST):
    if action.startswith(("http://", "https://")):
        return action
    if not action.startswith("/"):
        action = "/" + action
    return host + action


def first_regex(source, pattern):
    match = re.search(pattern, source or "", re.IGNORECASE)
    return match.group(1) if match else ""


def parse_jsonp_object(source):
    text = (source or "").strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        return {}
    try:
        return json.loads(text[start:end + 1])
    except Exception:
        return {}


def value_from_json(data, key):
    if isinstance(data, dict):
        value = data.get(key)
        return str(value) if value is not None else ""
    return ""


def first_json_message(source):
    obj = parse_jsonp_object(source)
    if isinstance(obj, dict):
        msg = obj.get("msg") or obj.get("message")
        if msg:
            return str(msg)
    return ""


def parse_flow(source):
    remaining = first_positive(extract_labeled_html_mb(source, "可用流量"), extract_kb_as_mb(source, "olflow"), extract_kb_as_mb(source, "remainflow"), extract_kb_as_mb(source, "leftflow"), extract_json_mb(source, "leftFlow"), extract_json_mb(source, "left_flow"), extract_json_mb(source, "available_flow"))
    used = first_positive(extract_labeled_html_mb(source, "已用流量"), extract_kb_as_mb(source, "flow"), extract_kb_as_mb(source, "usedflow"), extract_kb_as_mb(source, "useflow"), extract_json_mb(source, "useFlow"), extract_json_mb(source, "internetDownFlow"), extract_json_mb(source, "use_flow"), extract_json_mb(source, "use_flow_only"))
    base = first_positive(extract_labeled_html_mb(source, "基础赠送流量"), extract_nested_json_mb(source, "userGroup", "flowStart"), extract_json_mb(source, "flowStart"))
    total = first_positive(extract_kb_as_mb(source, "allflow"), extract_kb_as_mb(source, "totalflow"), extract_kb_as_mb(source, "sumflow"), extract_kb_as_mb(source, "monthflow"), extract_json_mb(source, "totalFlow"), extract_json_mb(source, "total_flow"))
    if total < 0 and remaining >= 0 and used >= 0:
        total = remaining + used
    if used < 0 and total > 0 and remaining >= 0:
        used = max(0, total - remaining)
    online = count_online_ips(source)
    return total, remaining, used, online


def format_flow(flow, source=None, local_ip=None):
    total, remaining, used, online = flow
    base = first_positive(extract_labeled_html_mb(source, "基础赠送流量"), extract_nested_json_mb(source, "userGroup", "flowStart")) if source else -1
    online_ips = dedupe_preserve_order(extract_online_ips(source)) if source else []
    other_ips = [ip for ip in online_ips if ip != local_ip]
    online_text = f"\u5f53\u524d\u5728\u7ebf\uff1a{online} \u53f0" if online >= 0 else "\u5f53\u524d\u5728\u7ebf\uff1a\u672a\u77e5"
    if other_ips:
        online_text += "\uff08\u5176\u4ed6\u8bbe\u5907 IP\uff1a" + "\u3001".join(other_ips) + "\uff09"
    lines = [
        f"\u5269\u4f59\u6d41\u91cf\uff1a{remaining} MB" if remaining >= 0 else "\u5269\u4f59\u6d41\u91cf\uff1a\u672a\u77e5",
        f"\u5df2\u7528\u6d41\u91cf\uff1a{used} MB" if used >= 0 else "\u5df2\u7528\u6d41\u91cf\uff1a\u672a\u77e5",
        f"基础赠送流量：{base} MB" if base >= 0 else "",
        online_text,
    ]
    lines = [line for line in lines if line]
    diagnostics = flow_diagnostics(source)
    if diagnostics:
        lines.append(diagnostics)
    return "\n".join(lines)


def flow_diagnostics(source):
    if not source:
        return ""
    messages = []
    for line in str(source).splitlines():
        line = line.strip()
        if "Dr.COM流量查询失败" in line or "loadUserInfo" in line:
            continue
        if line and (
            "查询失败" in line
            or "连接失败" in line
            or "操作失败" in line
            or "没有返回可用流量字段" in line
        ):
            messages.append(line)
    return "\n".join(messages[:3])


def extract_kb_as_mb(source, key):
    match = re.search(rf"{re.escape(key)}\s*=\s*['\"]?\s*(\d+)", source or "", re.IGNORECASE)
    return int(int(match.group(1)) / 1024) if match else -1


def extract_labeled_html_mb(source, label):
    text = source or ""
    for match in re.finditer(r"<dt[^>]*>(?P<dt>.*?)</dt>\s*<dd[^>]*>(?P<label>.*?)</dd>", text, re.IGNORECASE | re.DOTALL):
        block_label = re.sub(r"<[^>]+>", "", match.group("label")).strip()
        if block_label == label:
            block_value = re.sub(r"<[^>]+>", " ", match.group("dt"))
            number = re.search(r"([0-9]+(?:\.[0-9]+)?)", block_value)
            if number:
                return int(float(number.group(1)))
    label_pos = text.find(label)
    if label_pos >= 0:
        before = text[max(0, label_pos - 300):label_pos]
        numbers = re.findall(r"([0-9]+(?:\.[0-9]+)?)", before)
        if numbers:
            return int(float(numbers[-1]))
    return -1


def extract_json_mb(source, key):
    match = re.search(rf'"{re.escape(key)}"\s*:\s*"?(?P<value>[0-9]+(?:\.[0-9]+)?)(?P<unit>\s*(?:KB|MB|GB|TB|K|M|G|T)?)"?', source or "", re.IGNORECASE)
    if not match:
        return -1
    value = float(match.group("value"))
    unit = match.group("unit").strip().upper()
    if unit in ("KB", "K"):
        value /= 1024
    elif unit in ("GB", "G"):
        value *= 1024
    elif unit in ("TB", "T"):
        value *= 1024 * 1024
    return int(value)


def extract_nested_json_mb(source, parent_key, key):
    match = re.search(rf'"{re.escape(parent_key)}"\s*:\s*\{{.*?"{re.escape(key)}"\s*:\s*"?(?P<value>[0-9]+(?:\.[0-9]+)?)"?', source or "", re.IGNORECASE | re.DOTALL)
    return int(float(match.group("value"))) if match else -1


def first_positive(*values):
    for value in values:
        if value >= 0:
            return value
    return -1


def random_callback(prefix="dr"):
    return f"{prefix}{random.randint(1000, 9999)}"


def count_online_items(source):
    count = len(re.findall(r'"loginTime"', source or ""))
    return count if count > 0 else -1


def count_online_ips(source):
    ips = extract_online_ips(source)
    if ips:
        return len(dedupe_preserve_order(ips))
    text = source or ""
    if contains_any(text, "getOnlineList", "online_list", '"onlineList":[]', '"online_list":[]') or ("\u5728\u7ebf" in text and "\u6570\u636e\u4e3a\u7a7a" in text):
        return 0
    return -1


def count_online_list_json(source):
    text = source or ""
    best = -1
    for match in re.finditer(r'\[\s*\{', text):
        start = match.start()
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    chunk = text[start:index + 1]
                    if '"ip"' in chunk and '"loginTime"' in chunk:
                        try:
                            items = json.loads(chunk)
                            if isinstance(items, list):
                                best = max(best, len(items))
                        except Exception:
                            pass
                    break
    return best


def extract_online_ips(source):
    text = source or ""
    ips = []
    for array in iter_json_arrays(text):
        if isinstance(array, list):
            for item in array:
                if isinstance(item, dict):
                    for key in ("ip", "loginIp", "login_ip", "sourceIp", "source_ip", "userIp", "user_ip"):
                        value = str(item.get(key, "")).strip()
                        if is_valid_online_ip(value):
                            ips.append(value)
    return dedupe_preserve_order(ips)


def is_valid_online_ip(ip):
    if not is_plain_ipv4(ip):
        return False
    return ip not in ("0.0.0.0", "255.255.255.255")


def iter_json_arrays(text):
    text = text or ""
    for match in re.finditer(r'\[\s*\{', text):
        start = match.start()
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    try:
                        yield json.loads(text[start:index + 1])
                    except Exception:
                        pass
                    break


def dedupe_preserve_order(values):
    result = []
    seen = set()
    for value in values or []:
        if value not in seen:
            result.append(value)
            seen.add(value)
    return result


def source_has_online_device(source, ip=None):
    text = source or ""
    for match in re.finditer(r'\[\s*\{', text):
        start = match.start()
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    chunk = text[start:index + 1]
                    if '"ip"' in chunk and '"loginTime"' in chunk:
                        try:
                            items = json.loads(chunk)
                        except Exception:
                            items = []
                        if isinstance(items, list) and items:
                            if not ip:
                                return True
                            return any(isinstance(item, dict) and item.get("ip") == ip for item in items)
                    break
    return False


def extract_drcom_ipv4(source):
    text = source or ""
    for key in ("v46ip", "ss5"):
        match = re.search(rf'"{key}"\s*:\s*"([^"]+)"', text)
        if match and is_plain_ipv4(match.group(1)):
            return match.group(1)
    return ""


def extract_drcom_mac(source):
    text = source or ""
    for key in ("ss4", "wlan_user_mac", "mac_address"):
        match = re.search(rf'"{key}"\s*:\s*"([0-9A-Fa-f]{{12}})"', text)
        if match:
            return match.group(1).upper()
    match = re.search(r"ss4\s*=\s*['\"]([0-9A-Fa-f]{12})['\"]", text)
    return match.group(1).upper() if match else ""


def extract_drcom_uid(source):
    text = source or ""
    match = re.search(r'"uid"\s*:\s*"([^"]+)"', text)
    if match:
        return match.group(1)
    match = re.search(r"\buid\s*=\s*['\"]([^'\"]+)['\"]", text)
    return match.group(1) if match else ""


def has_flow_values(source):
    total, remaining, used, _online = parse_flow(source)
    return any(value >= 0 for value in (total, remaining, used))


def has_uss_flow_values(source):
    return (
        extract_labeled_html_mb(source, "已用流量") >= 0
        or extract_json_mb(source, "useFlow") >= 0
        or extract_json_mb(source, "leftFlow") >= 0
    )


def is_plain_ipv4(ip):
    parts = str(ip or "").split(".")
    if len(parts) != 4:
        return False
    try:
        return all(0 <= int(part) <= 255 and str(int(part)) == part for part in parts)
    except Exception:
        return False


def contains_any(source, *needles):
    return any(needle in (source or "") for needle in needles)


def is_already_online(source):
    return contains_any(source, "\u5df2\u7ecf\u5728\u7ebf", "\u5df2\u5728\u7ebf", "already online", '"ret_code":2', '"ret_code":"2"')


def is_drcom_login_failure(source):
    lowered = (source or "").lower()
    return contains_any(
        lowered,
        "ldap auth error",
        "password is error",
        "userid error",
        "auth error",
        "login failed",
        '"hidn":-2',
        '"msg":"password',
        '"msg":"userid',
        '"msg":"auth',
        '"msg":"fail',
        '"msg":0',
        "\u5bc6\u7801\u9519\u8bef",
        "\u8d26\u53f7\u4e0d\u5b58\u5728",
        "\u8ba4\u8bc1\u5931\u8d25",
    )


CAPTCHA_STATUS_PREFIX = "登录失败：已触发随机验证码"


def captcha_required_message(login_url):
    return CAPTCHA_STATUS_PREFIX + f"，请前往网页端验证登录。登录页：{login_url}"


def is_captcha_status(message):
    return str(message or "").startswith(CAPTCHA_STATUS_PREFIX)


def extract_login_url_from_message(message):
    match = re.search(r"登录页：(\S+)", str(message or ""))
    return match.group(1) if match else ""


def is_captcha_required(source):
    text = source or ""
    lowered = text.lower()
    return bool(
        "/captcha/index" in lowered
        or "portal/captcha" in lowered
        or re.search(r'["\']?\bhidn\b["\']?\s*[=:]\s*["\']?3\b', text)
        or contains_any(text, "\u968f\u673a\u9a8c\u8bc1\u7801", "\u9a8c\u8bc1\u7801\u6b63\u4e0b\u53d1")
    )


def is_drcom_online(source, ip=None):
    return has_drcom_success_usage_page(source, ip)


def is_drcom_logout_success(source):
    obj = parse_jsonp_object(source)
    if isinstance(obj, dict):
        result = str(obj.get("result", ""))
        msg = str(obj.get("msg", ""))
        return result == "1" and msg in ("14", "logout", "\u6ce8\u9500\u6210\u529f", "")
    text = source or ""
    return contains_any(text, '"result":1', '"result":"1"') and contains_any(text, '"msg":14', '"msg":"14"', "\u6ce8\u9500\u6210\u529f")


def has_drcom_success_usage_page(source, ip=None):
    text = source or ""
    if is_drcom_login_failure(text):
        return False
    page_ip = drcom_page_ip(text)
    used_time = extract_drcom_number(text, "time")
    used_flow = first_positive(extract_drcom_number(text, "flow"), extract_drcom_number(text, "olflow"))
    has_logout = contains_any(text, "\u6ce8\u9500", "logout", "authlogout", "Logout")
    has_success_prompt = contains_any(text, "\u60a8\u5df2\u6210\u529f\u767b\u5f55")
    has_persistent_usage = used_time > 0 and used_flow >= 0 and has_logout
    if has_success_prompt and not has_persistent_usage:
        return False
    if has_persistent_usage:
        return bool(not ip or not page_ip or page_ip == ip)
    return False


def extract_drcom_number(source, key):
    match = re.search(rf"\b{re.escape(key)}\s*=\s*['\"]?\s*([0-9]+(?:\.[0-9]+)?)", source or "", re.IGNORECASE)
    return float(match.group(1)) if match else -1


def drcom_page_ip(source):
    text = source or ""
    for key in ("lip", "v4ip", "v46ip"):
        match = re.search(rf"\b{key}\s*=\s*['\"]([^'\"]+)['\"]", text)
        if match and is_plain_ipv4(match.group(1)):
            return match.group(1)
    return ""


def is_current_account(source, account):
    if not source or not account:
        return False
    account = account.strip()
    return contains_any(source, f'"userName":"{account}"', f'"userIdNumber":"{account}"', f'"user_account":"{account}"', f'"userAccount":"{account}"', f'"user_name":"{account}"', f'"account":"{account}"', f"uid='{account}'", f'uid="{account}"', f"{account}@tust")


def classify_login_error(source):
    lowered = (source or "").lower()
    if contains_any(lowered, "ldap auth error", '"hidn":-2'):
        return "\u767b\u5f55\u5931\u8d25\uff1a\u8d26\u53f7\u6216\u5bc6\u7801\u9519\u8bef"
    if contains_any(source, "\u7edf\u4e00\u8eab\u4efd\u8ba4\u8bc1\u5bc6\u7801\u9519\u8bef", "\u5bc6\u7801\u9519\u8bef"):
        return "\u767b\u5f55\u5931\u8d25\uff1a\u5bc6\u7801\u9519\u8bef"
    if contains_any(source, "domain error", "@unicom", "@cmcc", "@telecom"):
        return "\u767b\u5f55\u5931\u8d25\uff1a\u4e0a\u7f51\u65b9\u5f0f\u9009\u62e9\u9519\u8bef"
    return "\u767b\u5f55\u5931\u8d25\uff1a" + trim_for_display(source)


def safe_error_message(exc):
    message = str(exc)
    lowered = message.lower()
    if isinstance(exc, TimeoutError) or "timed out" in lowered or "timeout" in lowered:
        return "\u6821\u56ed\u7f51\u7f51\u5173\u8fde\u63a5\u8d85\u65f6\uff0c\u8bf7\u786e\u8ba4\u5df2\u8fde\u63a5\u6821\u56ed\u7f51\u6216\u7a0d\u540e\u91cd\u8bd5"
    if "urlopen error" in lowered:
        return "\u7f51\u7edc\u8bf7\u6c42\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u662f\u5426\u5df2\u8fde\u63a5\u5230\u6821\u56ed\u7f51"
    if not message:
        return "\u65e0\u8be6\u7ec6\u4fe1\u606f"
    return trim_for_display(message)


def trim_for_display(value):
    if not value:
        return "\u6821\u56ed\u7f51\u5173\u6ca1\u6709\u8fd4\u56de\u660e\u786e\u7ed3\u679c"
    compact = re.sub(r"\s+", " ", str(value)).strip()
    return compact[:120] + "..." if len(compact) > 120 else compact


if __name__ == "__main__":
    enable_dpi_awareness()
    App().mainloop()
