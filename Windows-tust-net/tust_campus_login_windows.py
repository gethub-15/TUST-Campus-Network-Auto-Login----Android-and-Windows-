import json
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

try:
    from PIL import Image, ImageGrab, ImageTk
except Exception:
    Image = ImageGrab = ImageTk = None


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
            if uid and uid.lower() != expected:
                return False, "网关显示其他账号或线路在线，请核对账号"
            if ip and ip != target:
                return False, "网关地址已变化，请重新点击联网"
            if not uid or not ip:
                status = "网关尚未确认本机在线，请稍后重试联网"
                continue
            if self._internet_available(local_ip):
                return True, ""
            status = "网关显示本机在线，外网检测未通过，可刷新或重试联网"
        return False, status

    def unicom(self, action, account, password=""):
        account = unicom_student(account)
        if not account:
            return "请填写学号", "等待查询", False
        local_ip = get_route_ipv4(portal_hostname(PORTAL_HOST))
        uid, ip = self._portal_session("")
        if action in ("login", "logout") and not ip:
            time.sleep(0.6)
            uid, ip = self._portal_session("")
        expected = (account + "@unicom").lower()
        current = uid.lower() == expected
        if action in ("login", "logout"):
            if uid and not current:
                return "本机在线账号或线路与所选不符，请核对后操作", "请核对学号及联网方式", False
            if not ip:
                return "未取得校园网侧 IP，请稍后重试", "请检查路由器或 WiFi 连接", False
        if action == "logout":
            if current:
                try:
                    self.get(self.unbind_url(ip, account), timeout=4)
                except Exception:
                    pass  # The Radius logout is independent of MAC binding.
            try:
                reply = self.get(self.logout_url(ip, 1))
                if portal_success(reply, "注销成功"):
                    return "已注销", "等待登录结果", False
                failure = logout_failure(reply)
            except Exception as exc:
                failure = "注销请求异常：" + type(exc).__name__
            after_uid, after_ip = self._portal_session("")
            active = (after_uid.lower() == expected and after_ip == ip
                      and self._internet_available(local_ip))
            state = "复查仍在线" if active else "未确认本机联网，可直接重试联网"
            return f"{failure}，{state}", f"本次注销 IP：{ip}", active

        active = bool(current and ip and self._internet_available(local_ip))
        problem_status = ""
        if current and not active:
            problem_status = ("网关显示本机在线，外网检测未通过，可刷新或重试联网"
                              if ip else "未取得校园网侧 IP，请刷新")
        submitted = action == "login" and not active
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
        if uid and not current:
            return "本机在线账号或线路与所选不符，请核对学号和联网方式", detail, False
        if active:
            title = "登录成功" if submitted else "当前账号已连接"
            if action == "refresh":
                title = "套餐已刷新" if dashboard and not problem else "本机已连接，套餐查询未完成"
            return f"{title}：设备 IP {ip}", detail, True
        return problem_status or "未检测到本机登录", detail, False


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
        if mode == "wifi" and operator_index == 1:
            return self.wifi.unicom("login", account, password)
        return self._original_login(account, password, operator_index, mode)

    def _original_login(self, account, password, operator_index, mode="auto"):
        diag_log("LOGIN start", mode=mode, account="<account>", operator_index=operator_index, operator=OPERATORS[operator_index][0])
        ip = self.select_campus_network(mode)
        diag_log("LOGIN selected portal", mode=mode, portal_host=self.portal_host, ip=ip, drcom=self.is_drcom_portal())
        if self.is_drcom_portal():
            return self.drcom_login(account, password, ip)
        source = ""
        try:
            source = self.get(self.portal_url(ip), timeout=8)
        except Exception:
            pass
        if contains_any(source, "\u6ce8\u9500\u9875", "olflow="):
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
        if mode != "wired" and operator_index == 1:
            return self.wifi.unicom("refresh", account, password)
        return self._original_refresh(account, password)

    def _original_refresh(self, account, password):
        ip = self.select_campus_network("auto")
        flow_source = ""
        if self.is_drcom_portal():
            try:
                status = self.get(self.drcom_status_url(), timeout=6)
                flow_source += status
                ip = extract_drcom_ipv4(status) or ip
            except Exception:
                pass
        try:
            flow_source += self.get(self.portal_url(ip), timeout=8)
        except Exception:
            pass
        flow_source += self.safe_extra_flow(ip, account, password)
        if account and is_current_account(flow_source, account):
            return "\u6d41\u91cf\u5df2\u5237\u65b0", format_flow(parse_flow(flow_source), flow_source, local_ip=ip), True
        return "\u5df2\u8fde\u63a5\u6821\u56ed\u7f51\uff0c\u4f46\u4e0d\u662f\u5f53\u524d\u5b66\u53f7", format_flow(parse_flow(flow_source), flow_source, local_ip=ip), False

    def logout(self, account="", operator_index=0, mode="auto"):
        if mode != "wired" and operator_index == 1:
            return self.wifi.unicom("logout", account)
        return self._original_logout(account)

    def _original_logout(self, account=""):
        ip = self.select_campus_network("auto")
        if self.is_drcom_portal():
            status = ""
            mac = "000000000000"
            try:
                status = self.get(self.drcom_status_url(), timeout=6)
                ip = extract_drcom_ipv4(status) or ip
                mac = extract_drcom_mac(status) or mac
            except Exception as exc:
                diag_log("DRCOM logout precheck failed", error=safe_error_message(exc))
            try:
                self.get(self.drcom_mac_unbind_url(ip, account or extract_drcom_uid(status), mac), timeout=8)
            except Exception as exc:
                diag_log("DRCOM mac unbind failed", error=safe_error_message(exc))
            result = self.get(self.drcom_logout_url(), timeout=10)
            if is_drcom_logout_success(result):
                return "\u5df2\u6ce8\u9500", "\u6d41\u91cf\uff1a\u7b49\u5f85\u767b\u5f55\u7ed3\u679c", False
            return "\u6ce8\u9500\u8bf7\u6c42\u5df2\u53d1\u9001\uff1a" + trim_for_display(result), "\u6d41\u91cf\uff1a\u7b49\u5f85\u767b\u5f55\u7ed3\u679c", False
        result = self.get(self.logout_url(ip), timeout=10)
        if contains_any(result, "\u6ce8\u9500\u6210\u529f", "logout", '"result":"1"', "\u4e0a\u7f51\u767b\u5f55\u9875"):
            return "\u5df2\u6ce8\u9500", "\u6d41\u91cf\uff1a\u7b49\u5f85\u767b\u5f55\u7ed3\u679c", False
        return "\u6ce8\u9500\u8bf7\u6c42\u5df2\u53d1\u9001\uff1a" + trim_for_display(result), "\u6d41\u91cf\uff1a\u7b49\u5f85\u767b\u5f55\u7ed3\u679c", False

    def detect(self, account, password, operator_index=0, mode="auto"):
        if mode != "wired" and operator_index == 1:
            return self.wifi.unicom("detect", account, password)
        if not password:
            return "请填写密码后查询", "等待查询", False
        if mode == "wired":
            return self._original_detect(account, password)
        ip = get_local_ipv4()
        uid, ip = self.wifi._portal_session(ip)
        suffix = OPERATORS[operator_index][1]
        student = account.removesuffix(suffix or "@tust")
        expected = {student + suffix} if suffix else {student, student + "@tust"}
        if not uid:
            return self._original_detect(student, password)
        try:
            source = self.query_uss_flow(student, password)
            owner = parse_plan(source).get("账号", "")
            valid = owner in expected if owner else is_current_account(source, student)
            detail = format_flow(parse_flow(source), source, local_ip=ip) if valid else "未取得所选账号的流量信息"
        except Exception:
            detail = "流量信息暂不可用"
        if uid.lower() not in {item.lower() for item in expected}:
            return "本机已有其他账号或线路在线，请先注销", detail, False
        return f"当前账号已连接：设备 IP {ip}", detail, True

    def _original_detect(self, account, password):
        try:
            ip = get_route_ipv4(portal_hostname(USS_HOSTS[0]))
        except Exception:
            ip = get_local_ipv4()
        try:
            flow_source, online_ips = self.query_uss_online_state(account, password)
        except Exception as exc:
            diag_log("USS detect failed", error=safe_error_message(exc), raw_error=repr(exc))
            return f"\u672a\u767b\u5f55\uff1a\u8bbe\u5907 IP {ip}", "\u6d41\u91cf\uff1a\u7b49\u5f85\u767b\u5f55\u7ed3\u679c", False
        online_ips = dedupe_preserve_order(online_ips)
        other_ips = [item for item in online_ips if item != ip]
        flow = format_flow(parse_flow(flow_source), flow_source, local_ip=ip)
        if ip in online_ips:
            return f"\u5f53\u524d\u8d26\u53f7\u5df2\u8fde\u63a5\uff1a\u8bbe\u5907 IP {ip}", flow, True
        if other_ips:
            return f"\u672a\u767b\u5f55\uff1a\u672c\u673a IP {ip}\uff0c\u8be5\u8d26\u53f7\u6709\u5176\u4ed6\u8bbe\u5907\u5728\u7ebf", flow, False
        return f"\u672a\u767b\u5f55\uff1a\u8bbe\u5907 IP {ip}", flow, False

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




UI_BG = "#F5FAFD"
CARD_BG = "#FFFFFF"
TEXT = "#0F172A"
MUTED = "#64748B"
BORDER = "#D7E2EA"
PRIMARY = "#008C95"
PRIMARY_HOVER = "#007B86"
BLUE = "#2563EB"
BLUE_HOVER = "#1D4ED8"
SOFT_BLUE = "#EFF6FF"
SOFT_CYAN = "#E0F7FA"
WARNING = "#F59E0B"


def _widget_bg(widget, fallback=UI_BG):
    try:
        return widget.cget("bg")
    except Exception:
        return fallback


class RoundedCanvas(tk.Canvas):
    def __init__(self, parent, radius=16, fill=CARD_BG, outline=BORDER, width=1, **kwargs):
        super().__init__(parent, highlightthickness=0, bd=0, bg=_widget_bg(parent), **kwargs)
        self.radius = radius
        self.fill = fill
        self.outline = outline
        self.outline_width = width
        self.bind("<Configure>", self._redraw)

    def _redraw(self, event=None):
        self.delete("shape")
        w = max(2, self.winfo_width())
        h = max(2, self.winfo_height())
        self.round_rect(1, 1, w - 2, h - 2, self.radius,
                        fill=self.fill, outline=self.outline,
                        width=self.outline_width, tags="shape")
        self.tag_lower("shape")

    def round_rect(self, x1, y1, x2, y2, r, **kwargs):
        points = [
            x1+r, y1, x2-r, y1, x2, y1, x2, y1+r,
            x2, y2-r, x2, y2, x2-r, y2, x1+r, y2,
            x1, y2, x1, y2-r, x1, y1+r, x1, y1,
        ]
        return self.create_polygon(points, smooth=True, **kwargs)


class RoundButton(tk.Canvas):
    def __init__(self, parent, text, command, bg, fg, hover=None,
                 outline=None, radius=12, height=48, font_size=14, icon=None):
        super().__init__(parent, height=height, highlightthickness=0, bd=0,
                         bg=_widget_bg(parent), cursor="hand2")
        self.text = text
        self.command = command
        self.default_bg = bg
        self.default_fg = fg
        self.hover = hover or bg
        self.outline = outline or bg
        self.radius = radius
        self.height = height
        self.font_size = font_size
        self.icon = icon
        self.enabled = True
        self.hovered = False
        self.bind("<Configure>", lambda event: self.draw())
        self.bind("<Button-1>", self._click)
        self.bind("<Return>", self._click)
        self.bind("<space>", self._click)
        self.bind("<Enter>", lambda event: self._set_hover(True))
        self.bind("<Leave>", lambda event: self._set_hover(False))
        self.configure(takefocus=1)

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

    def draw(self):
        self.delete("all")
        w = max(2, self.winfo_width())
        h = max(2, self.winfo_height())
        fill = "#CBD5E1" if not self.enabled else (self.hover if self.hovered else self.default_bg)
        outline = "#CBD5E1" if not self.enabled else self.outline
        fg = "#64748B" if not self.enabled else self.default_fg
        self.round_rect(1, 1, w - 1, h - 1, self.radius, fill=fill, outline=outline, width=1.4)
        font = ("Microsoft YaHei UI", self.font_size, "bold")
        text_x = w / 2
        if self.icon:
            text_w = tkfont.Font(font=font).measure(self.text)
            icon_w = 34 if self.icon == "wifi" else 30
            gap = 12
            group_w = icon_w + gap + text_w
            icon_x = w / 2 - group_w / 2 + icon_w / 2
            text_x = w / 2 - group_w / 2 + icon_w + gap + text_w / 2
            self._draw_icon(icon_x, h / 2, fg)
        self.create_text(text_x, h/2, text=self.text, fill=fg,
                         font=font)

    def _draw_icon(self, x, y, color):
        if self.icon == "wifi":
            self.create_arc(x - 20, y - 18, x + 20, y + 20, start=35, extent=110,
                            style="arc", outline=color, width=3)
            self.create_arc(x - 13, y - 9, x + 13, y + 16, start=35, extent=110,
                            style="arc", outline=color, width=3)
            self.create_arc(x - 6, y, x + 6, y + 12, start=35, extent=110,
                            style="arc", outline=color, width=3)
            self.create_oval(x - 2.5, y + 12, x + 2.5, y + 17, fill=color, outline=color)
        elif self.icon == "user":
            self.create_oval(x - 5, y - 12, x + 5, y - 2, fill=color, outline=color)
            self.create_polygon(x - 11, y + 12, x + 11, y + 12, x + 8, y, x - 8, y,
                                fill=color, outline=color)
        elif self.icon == "refresh":
            self.create_arc(x - 11, y - 11, x + 11, y + 11, start=35, extent=280,
                            style="arc", outline=color, width=3)
            self.create_line(x + 10, y - 10, x + 16, y - 10, x + 14, y - 4,
                             fill=color, width=3, capstyle="round", joinstyle="round")

    def round_rect(self, x1, y1, x2, y2, r, **kwargs):
        points = [
            x1+r, y1, x2-r, y1, x2, y1, x2, y1+r,
            x2, y2-r, x2, y2, x2-r, y2, x1+r, y2,
            x1, y2, x1, y2-r, x1, y1+r, x1, y1,
        ]
        return self.create_polygon(points, smooth=True, **kwargs)


class VectorIcon(tk.Canvas):
    def __init__(self, parent, kind, size=24, color=PRIMARY, bg=None):
        super().__init__(parent, width=size, height=size, bg=bg or _widget_bg(parent),
                         highlightthickness=0, bd=0)
        self.kind = kind
        self.size = size
        self.color = color
        self.bind("<Configure>", lambda event: self.draw())
        self.draw()

    def draw(self):
        self.delete("all")
        s = min(self.winfo_width() or self.size, self.winfo_height() or self.size)
        c = self.color
        if self.kind == "user":
            self.create_oval(.34*s, .10*s, .66*s, .42*s, fill=c, outline=c)
            self.create_polygon(.16*s, .88*s, .84*s, .88*s, .74*s, .50*s, .26*s, .50*s,
                                fill=c, outline=c)
        elif self.kind == "lock":
            self.create_arc(.26*s, .12*s, .74*s, .62*s, start=0, extent=180,
                            style="arc", outline=c, width=max(2, int(.09*s)))
            self.create_rectangle(.18*s, .45*s, .82*s, .88*s, fill=c, outline=c)
            self.create_oval(.46*s, .62*s, .54*s, .70*s, fill="#FFFFFF", outline="#FFFFFF")
            self.create_rectangle(.485*s, .68*s, .515*s, .78*s, fill="#FFFFFF", outline="#FFFFFF")
        elif self.kind == "globe":
            w = max(2, int(.08*s))
            self.create_oval(.14*s, .14*s, .86*s, .86*s, outline=c, width=w)
            self.create_line(.14*s, .50*s, .86*s, .50*s, fill=c, width=w)
            self.create_arc(.30*s, .14*s, .70*s, .86*s, start=90, extent=180,
                            style="arc", outline=c, width=w)
            self.create_arc(.30*s, .14*s, .70*s, .86*s, start=-90, extent=180,
                            style="arc", outline=c, width=w)
        elif self.kind == "warning":
            self.create_oval(1, 1, s-1, s-1, fill=WARNING, outline=WARNING)
            self.create_rectangle(.46*s, .22*s, .54*s, .62*s, fill="#FFFFFF", outline="#FFFFFF")
            self.create_oval(.45*s, .72*s, .55*s, .82*s, fill="#FFFFFF", outline="#FFFFFF")
        elif self.kind == "flow":
            self.create_oval(1, 1, s-1, s-1, fill=BLUE, outline=BLUE)
            self.create_polygon(.50*s, .16*s, .72*s, .52*s, .61*s, .78*s,
                                .39*s, .78*s, .28*s, .52*s, fill="#FFFFFF", outline="#FFFFFF")
        elif self.kind == "notice":
            self.create_oval(2, 2, s-2, s-2, fill="#FFF2D8", outline="#FFF2D8")
            self.create_rectangle(.46*s, .22*s, .54*s, .62*s, fill=WARNING, outline=WARNING)
            self.create_oval(.44*s, .72*s, .56*s, .84*s, fill=WARNING, outline=WARNING)
        elif self.kind == "exit":
            self.create_oval(2, 2, s-2, s-2, fill="#E1F7FA", outline="#E1F7FA")
            self.create_rectangle(.22*s, .24*s, .48*s, .78*s, fill=PRIMARY, outline=PRIMARY)
            self.create_oval(.38*s, .50*s, .43*s, .55*s, fill="#FFFFFF", outline="#FFFFFF")
            self.create_line(.52*s, .50*s, .78*s, .50*s, fill=PRIMARY, width=max(3, int(.07*s)))
            self.create_polygon(.78*s, .50*s, .64*s, .38*s, .64*s, .62*s,
                                fill=PRIMARY, outline=PRIMARY)


class EyeButton(tk.Canvas):
    def __init__(self, parent, command, open_image=None, closed_image=None):
        super().__init__(parent, width=50, height=46, bg="#FBFDFF", highlightthickness=0,
                         bd=0, cursor="hand2")
        self.command = command
        self.visible = False
        self.open_image = open_image
        self.closed_image = closed_image
        self.bind("<Button-1>", self._click)
        self.bind("<Return>", self._click)
        self.bind("<space>", self._click)
        self.configure(takefocus=1)
        self.draw()

    def _click(self, event=None):
        if self.command:
            self.command()
        return "break"

    def set_visible(self, visible):
        self.visible = bool(visible)
        self.draw()

    def draw(self):
        self.delete("all")
        image = self.open_image if self.visible else self.closed_image
        if image:
            self.create_image(25, 23, image=image, anchor="center")
            return
        c = "#001B3A"
        self.create_oval(10, 13, 40, 33, outline=c, width=2)
        self.create_oval(19, 15, 31, 31, outline=c, width=2)
        self.create_oval(23, 19, 27, 23, fill=c, outline=c)
        if not self.visible:
            self.create_line(13, 34, 39, 12, fill=c, width=2, capstyle="round")


class DropArrowButton(tk.Canvas):
    def __init__(self, parent, command):
        super().__init__(parent, width=40, height=44, bg="#FBFDFF", highlightthickness=0,
                         bd=0, cursor="hand2")
        self.command = command
        self.expanded = False
        self.bind("<Button-1>", self._click)
        self.bind("<Return>", self._click)
        self.bind("<space>", self._click)
        self.configure(takefocus=1)
        self.draw()

    def _click(self, event=None):
        if self.command:
            self.command()
        return "break"

    def set_expanded(self, expanded):
        self.expanded = bool(expanded)
        self.draw()

    def draw(self):
        self.delete("all")
        c = PRIMARY
        if self.expanded:
            points = (20, 15, 10, 29, 30, 29)
        else:
            points = (10, 16, 30, 16, 20, 30)
        self.create_polygon(points, fill=c, outline=c)


class ToggleCheck(tk.Canvas):
    def __init__(self, parent, variable, text):
        super().__init__(parent, height=38, highlightthickness=0, bd=0,
                         bg=_widget_bg(parent), cursor="hand2")
        self.variable = variable
        self.text = text
        self.configure(takefocus=1)
        self.bind("<Configure>", lambda event: self.draw())
        self.bind("<Button-1>", self.toggle)
        self.bind("<space>", self.toggle)
        self.bind("<Return>", self.toggle)

    def toggle(self, event=None):
        self.variable.set(not self.variable.get())
        self.draw()
        return "break"

    def draw(self):
        self.delete("all")
        checked = self.variable.get()
        box = 24
        x, y = 1, 7
        fill = PRIMARY if checked else CARD_BG
        outline = PRIMARY if checked else BORDER
        self.round_rect(x, y, x + box, y + box, 6, fill=fill, outline=outline, width=2)
        if checked:
            self.create_line(x+6, y+13, x+11, y+18, x+19, y+7,
                             fill="#FFFFFF", width=3, capstyle="round", joinstyle="round")
        self.create_text(36, 19, text=self.text, fill="#334155", anchor="w",
                         font=("Microsoft YaHei UI", 11))

    def round_rect(self, x1, y1, x2, y2, r, **kwargs):
        points = [
            x1+r, y1, x2-r, y1, x2, y1, x2, y1+r,
            x2, y2-r, x2, y2, x2-r, y2, x1+r, y2,
            x1, y2, x1, y2-r, x1, y1+r, x1, y1,
        ]
        return self.create_polygon(points, smooth=True, **kwargs)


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
        diag_log("APP started", version="diagnostic", log_path=DIAG_LOG_PATH)
        self.title("天科校园网")
        self._set_initial_geometry()
        self.minsize(620, 700)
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
        self._allow_window_growth = True
        self.icon_image = None
        self.eye_open_image = None
        self.eye_closed_image = None
        self.ui_images = {}
        self._set_window_icon()
        self._load_ui_images()
        self._build_ui()
        self._load_config()
        self.protocol("WM_DELETE_WINDOW", self.confirm_exit)
        self.after(120, self._fit_initial_window)
        self.account_var.trace_add("write", self._account_changed)
        self.password_var.trace_add("write", self._password_changed)
        self.password_entry.bind("<FocusOut>", self._password_complete, add=True)
        self.operator_combo.bind("<<ComboboxSelected>>", self._update_operator_labels)
        self._update_operator_labels()
        self._schedule_detection(300)

    def _set_initial_geometry(self):
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width = min(720, max(680, screen_w - 220))
        height = min(940, max(820, screen_h - 140))
        x = max(20, (screen_w - width) // 2)
        y = max(20, (screen_h - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _fit_initial_window(self):
        self.update_idletasks()
        self.update_idletasks()
        req_h = self.content.winfo_reqheight() + 52
        max_h = self.winfo_screenheight() - 80
        target_h = min(max_h, max(760, req_h + 28))
        target_w = max(self.winfo_width(), 680)
        x = max(20, (self.winfo_screenwidth() - target_w) // 2)
        y = max(20, (self.winfo_screenheight() - target_h) // 2)
        self.geometry(f"{target_w}x{target_h}+{x}+{y}")
        self.after_idle(self._update_scroll_region)

    def _set_window_icon(self):
        ico = resource_path("assets/app_icon.ico")
        try:
            if ico.exists():
                self.iconbitmap(str(ico))
        except Exception:
            pass

        # Windows title-bar/taskbar icons look sharper when Tk receives multiple
        # explicit bitmap sizes instead of one large PNG being downscaled.
        self.icon_images = []
        for name in (
            "app_icon_16.png",
            "app_icon_24.png",
            "app_icon_32.png",
            "app_icon_48.png",
            "app_icon_64.png",
            "app_icon_128.png",
            "app_icon_256.png",
            "app_icon.png",
        ):
            path = resource_path(f"assets/{name}")
            try:
                if path.exists():
                    self.icon_images.append(tk.PhotoImage(file=str(path)))
            except Exception:
                pass
        if self.icon_images:
            try:
                self.iconphoto(True, *self.icon_images)
                self.icon_image = self.icon_images[-1]
            except Exception:
                pass

    def _load_ui_images(self):
        try:
            self.eye_open_image = tk.PhotoImage(file=str(resource_path("assets/eye_open.png")))
            self.eye_closed_image = tk.PhotoImage(file=str(resource_path("assets/eye_closed.png")))
        except Exception:
            self.eye_open_image = None
            self.eye_closed_image = None
        for name in (
            "ui_user", "ui_lock", "ui_globe", "ui_wifi", "ui_logout",
            "ui_refresh", "ui_warning", "ui_flow", "ui_notice", "ui_exit",
        ):
            try:
                path = resource_path(f"assets/{name}.png")
                if path.exists():
                    self.ui_images[name] = tk.PhotoImage(file=str(path))
            except Exception:
                pass

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=0)
        self.grid_rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, bg=UI_BG, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.page_scrollbar = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview, width=14)
        self.page_scrollbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=self.page_scrollbar.set)
        self.content = tk.Frame(self.canvas, bg=UI_BG)
        self.content_window = self.canvas.create_window((0, 0), window=self.content, anchor="nw")
        self.content.bind("<Configure>", self._update_scroll_region)
        self.canvas.bind("<Configure>", self._resize_content)
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)
        self.content.grid_columnconfigure(0, weight=1)

        self._header(self.content, 0)
        self.form_canvas, self.form_panel = self._card(self.content, row=1, pady=(6, 18), auto_height=True)
        self.form_panel.grid_columnconfigure(0, weight=1)

        self.account_entry = self._entry_row(self.form_panel, "学号", "请输入学号", 0, "user")
        self.password_entry = self._password_row(self.form_panel, 2)
        self.operator_var = tk.StringVar(value=OPERATORS[0][0])
        self.operator_combo = self._operator_row(self.form_panel, 4)

        self.save_var = tk.BooleanVar(value=True)
        self.save_check = ToggleCheck(self.form_panel, self.save_var, "保存账号密码到本机")
        self.save_check.grid(row=6, column=0, sticky="w", padx=30, pady=(2, 12))

        self.login_buttons_frame = tk.Frame(self.form_panel, bg=CARD_BG)
        self.login_buttons_frame.grid(row=7, column=0, sticky="ew", padx=30, pady=(6, 6))
        self.login_buttons_frame.grid_columnconfigure(0, weight=1)
        self.login_buttons_frame.grid_columnconfigure(1, weight=1)
        self.wired_login_button = RoundButton(
            self.login_buttons_frame, text="网线联网", command=lambda: self.login("wired"),
            bg=PRIMARY, fg="#FFFFFF", hover=PRIMARY_HOVER, height=50, radius=12, font_size=15,
        )
        self.wired_login_button.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.wifi_login_button = RoundButton(
            self.login_buttons_frame, text="WiFi联网", command=lambda: self.login("wifi"),
            bg="#0EA5E9", fg="#FFFFFF", hover="#0284C7", height=50, radius=12, font_size=15,
        )
        self.wifi_login_button.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        self.logout_button = self._button(self.form_panel, "注销", "#F8FBFF", BLUE, self.logout, 8,
                                         hover=SOFT_BLUE, outline="#7AA7FF", font_size=15)
        self.refresh_button = self._button(self.form_panel, "刷新流量", "#F0FAFF", "#0369A1", self.refresh, 9,
                                           hover="#E0F2FE", outline="#8BD5EA", font_size=15)
        self._build_account_history_overlay()

        self.status_canvas, self.status_panel = self._card(self.content, row=2, pady=(0, 24), auto_height=True)
        self.status_panel.grid_columnconfigure(2, weight=1)
        self.status_msg_var = tk.StringVar(value="等待操作")
        self.flow_msg_var = tk.StringVar(value="等待登录结果")
        self.logged_in = False
        self.connected_status = ""
        self.connected_mode = ""
        self._build_status_panel()
        self.flow_msg_var.trace_add("write", self._render_details)
        self._render_details()

    def _header(self, parent, row):
        header = tk.Frame(parent, bg=UI_BG)
        header.grid(row=row, column=0, sticky="ew", padx=42, pady=(30, 18))
        header.grid_columnconfigure(0, weight=1)
        tk.Label(header, text="天科校园网", bg=UI_BG, fg=TEXT,
                 font=("Microsoft YaHei UI", 36, "bold")).grid(row=0, column=0, sticky="ew")
        sub = tk.Frame(header, bg=UI_BG)
        sub.grid(row=1, column=0, pady=(8, 0))
        tk.Frame(sub, bg="#BFE6EB", width=84, height=1).grid(row=0, column=0, padx=(0, 10), pady=10)
        tk.Label(sub, text="校园网一键连接", bg=UI_BG, fg=MUTED,
                 font=("Microsoft YaHei UI", 14)).grid(row=0, column=1)
        tk.Frame(sub, bg="#BFE6EB", width=84, height=1).grid(row=0, column=2, padx=(10, 0), pady=10)

    def _card(self, parent, row, pady, auto_height=False):
        outer = RoundedCanvas(parent, radius=18, fill=CARD_BG, outline=BORDER, width=1, height=100)
        outer.grid(row=row, column=0, sticky="ew", padx=48, pady=pady)
        frame = tk.Frame(outer, bg=CARD_BG)
        window = outer.create_window((0, 0), window=frame, anchor="nw")
        def place_inner(event=None):
            # The embedded frame must keep its natural height when labels wrap.
            outer.coords(window, 1, 1)
            outer.itemconfigure(window, width=max(2, outer.winfo_width() - 2))
        outer.bind("<Configure>", place_inner, add=True)
        if auto_height:
            def fit_height(event=None):
                outer.configure(height=max(80, frame.winfo_reqheight() + 2))
                self.after_idle(self._update_scroll_region)
            frame.bind("<Configure>", fit_height)
        return outer, frame

    def _section_label(self, parent, text, row, icon):
        holder = tk.Frame(parent, bg=CARD_BG)
        holder.grid(row=row, column=0, sticky="ew", padx=30,
                    pady=(26 if row == 0 else 18, 8))
        VectorIcon(holder, icon, size=24, color=PRIMARY, bg=CARD_BG).grid(row=0, column=0, sticky="w", padx=(0, 10), pady=1)
        tk.Label(holder, text=text, bg=CARD_BG, fg="#12233D", anchor="w",
                 font=("Microsoft YaHei UI", 12, "bold")).grid(row=0, column=1, sticky="w", pady=1)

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

    def _draw_section_icon(self, parent, icon):
        c = tk.Canvas(parent, width=24, height=24, bg=CARD_BG, highlightthickness=0)
        if icon == "user":
            c.create_oval(8, 3, 16, 11, fill=PRIMARY, outline=PRIMARY)
            c.create_polygon(4, 22, 20, 22, 18, 14, 6, 14, fill=PRIMARY, outline=PRIMARY)
        elif icon == "lock":
            c.create_arc(7, 3, 17, 15, start=0, extent=180, style="arc", outline=PRIMARY, width=2)
            c.create_rectangle(5, 11, 19, 22, fill=PRIMARY, outline=PRIMARY)
            c.create_oval(11, 15, 13, 17, fill="#FFFFFF", outline="#FFFFFF")
        else:
            c.create_oval(3, 3, 21, 21, outline=PRIMARY, width=2)
            c.create_line(12, 3, 12, 21, fill=PRIMARY, width=2)
            c.create_arc(6, 3, 18, 21, start=90, extent=180, outline=PRIMARY, width=2)
            c.create_arc(6, 3, 18, 21, start=-90, extent=180, outline=PRIMARY, width=2)
            c.create_line(4, 12, 20, 12, fill=PRIMARY, width=2)
        return c

    def _entry_row(self, parent, label, placeholder, row, icon):
        self._section_label(parent, label, row, icon)
        frame = RoundedCanvas(parent, radius=10, fill="#FBFDFF", outline="#B8C7D8", width=1, height=54)
        frame.grid(row=row + 1, column=0, sticky="ew", padx=30, pady=(0, 6))
        if label == "学号":
            self.account_entry_canvas = frame
        entry = PlaceholderEntry(frame, textvariable=self.account_var, placeholder=placeholder, relief="flat", bd=0, bg="#FBFDFF",
                                 fg=TEXT, insertbackground=TEXT, font=("Microsoft YaHei UI", 13))
        win = frame.create_window((16, 27), window=entry, anchor="w")
        history_win = None
        if label == "学号":
            self.account_history_button = DropArrowButton(frame, self._toggle_account_history)
            history_win = frame.create_window((1, 1), window=self.account_history_button, anchor="nw")
        def resize(event=None):
            right_pad = 82 if history_win else 32
            frame.itemconfigure(win, width=max(50, frame.winfo_width() - right_pad))
            if history_win:
                frame.coords(history_win, max(2, frame.winfo_width() - 56), 5)
        frame.bind("<Configure>", resize, add=True)
        entry.bind("<FocusIn>", lambda event: self._focus_input(frame, entry, True), add=True)
        entry.bind("<FocusOut>", lambda event: self._account_focus_out(frame, entry) if label == "学号" else self._focus_input(frame, entry, False), add=True)
        entry.bind("<Return>", lambda event: self.password_entry.focus_set())
        return entry

    def _build_account_history_overlay(self):
        self.account_history_expanded = False
        self.account_history_panel = RoundedCanvas(
            self.content,
            radius=16,
            fill="#D2EBEF",
            outline="#69AEB9",
            width=1,
            height=46,
        )
        inner = tk.Frame(self.account_history_panel, bg="#D2EBEF")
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
        self.history_view = tk.Canvas(inner, bg="#D2EBEF", bd=0, highlightthickness=0, height=1, width=1)
        self.history_view.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self.history_scroll = ttk.Scrollbar(inner, orient="vertical", command=self.history_view.yview)
        self.history_view.configure(yscrollcommand=self.history_scroll.set)
        self.history_rows = tk.Frame(self.history_view, bg="#D2EBEF")
        self.history_rows.grid_columnconfigure(0, weight=1)
        rows_win = self.history_view.create_window(0, 0, window=self.history_rows, anchor="nw")
        self.history_view.bind("<Configure>", lambda e: self.history_view.itemconfigure(rows_win, width=e.width))
        self.history_rows.bind("<Configure>", lambda e: self.history_view.configure(
            scrollregion=(0, 0, e.width, e.height)))
        self.history_buttons = []
        self.account_history_panel.place_forget()
        self.bind_all("<Button-1>", self._maybe_collapse_account_history, add=True)

    def _password_row(self, parent, row):
        self._section_label(parent, "密码", row, "lock")
        frame = RoundedCanvas(parent, radius=10, fill="#FBFDFF", outline="#B8C7D8", width=1, height=54)
        frame.grid(row=row + 1, column=0, sticky="ew", padx=30, pady=(0, 6))
        entry = PlaceholderEntry(frame, textvariable=self.password_var, placeholder="请输入密码", show_char="*", relief="flat", bd=0,
                                 bg="#FBFDFF", fg=TEXT, insertbackground=TEXT,
                                 font=("Microsoft YaHei UI", 13))
        win = frame.create_window((16, 27), window=entry, anchor="w")
        self.eye_button = EyeButton(frame, self.toggle_password, self.eye_open_image, self.eye_closed_image)
        eye_win = frame.create_window((1, 1), window=self.eye_button, anchor="nw")
        def resize(event=None):
            width = max(50, frame.winfo_width() - 82)
            frame.itemconfigure(win, width=width)
            frame.coords(eye_win, max(2, frame.winfo_width() - 60), 4)
            frame.delete("eye-separator")
            frame.create_line(frame.winfo_width() - 64, 7, frame.winfo_width() - 64,
                              frame.winfo_height() - 6, fill="#D7E2EA", width=1,
                              tags="eye-separator")
            frame.tag_raise("eye-separator")
        frame.bind("<Configure>", resize, add=True)
        entry.bind("<Return>", lambda event: self.focus_operator())
        entry.bind("<FocusIn>", lambda event: self._focus_input(frame, entry, True), add=True)
        entry.bind("<FocusOut>", lambda event: self._focus_input(frame, entry, False), add=True)
        return entry

    def _operator_row(self, parent, row):
        self._section_label(parent, "联网方式", row, "globe")
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Campus.TCombobox", fieldbackground="#FBFDFF", background="#FBFDFF",
                        foreground=TEXT, bordercolor="#B8C7D8", lightcolor="#B8C7D8",
                        darkcolor="#B8C7D8", arrowcolor=PRIMARY, padding=9)
        combo = ttk.Combobox(parent, textvariable=self.operator_var,
                             values=[item[0] for item in OPERATORS], state="readonly",
                             style="Campus.TCombobox", font=("Microsoft YaHei UI", 12))
        combo.grid(row=row + 1, column=0, sticky="ew", padx=30, pady=(0, 8), ipady=9)
        return combo

    def _button(self, parent, text, bg, fg, command, row, hover=None, outline=None, font_size=12, icon=None):
        btn = RoundButton(parent, text=text, command=command, bg=bg, fg=fg, hover=hover,
                          outline=outline, height=50, radius=12, font_size=font_size,
                          icon=icon)
        btn.grid(row=row, column=0, sticky="ew", padx=30, pady=(6, 6))
        return btn

    def _focus_input(self, canvas, entry, active):
        canvas.fill = "#F4FBFF" if active else "#FBFDFF"
        canvas.outline = PRIMARY if active else "#B8C7D8"
        canvas.outline_width = 2 if active else 1
        canvas._redraw()
        entry.configure(bg=canvas.fill)

    def _account_focus_out(self, canvas, entry):
        self._focus_input(canvas, entry, False)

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
                    font=("Microsoft YaHei UI", 12, "bold" if col else "normal"),
                    fg="#A62032" if col else TEXT, bg="#F3FAFC", activeforeground="#94182A" if col else TEXT,
                    activebackground="#FFDDE2" if col else "#BFE9EF", anchor="center" if col else "w",
                    cursor="hand2", bd=0, relief="flat", padx=10, pady=3, takefocus=True,
                    highlightthickness=2, highlightcolor="#1D4ED8", highlightbackground="#D2EBEF")
                button.grid(row=index, column=col, sticky="nsew")
                button.bind("<Enter>", lambda e: e.widget.configure(bg=e.widget["activebackground"]))
                button.bind("<Leave>", lambda e: e.widget.configure(bg="#F3FAFC"))
                button.bind("<Return>", lambda e: e.widget.invoke() or "break")
                button.bind("<Escape>", self._dismiss_history)
                button.bind("<FocusIn>", self._reveal_history_button)
                for key, dy, dx in (("Up", -1, 0), ("Down", 1, 0), ("Left", 0, -1), ("Right", 0, 1)):
                    button.bind("<" + key + ">", lambda e, i=index+dy, c=col+dx: self._focus_history(i, c))
                pair.append(button)
            self.history_buttons.append(pair)
        if not accounts:
            tk.Label(self.history_rows, text="暂无保存账号", bg="#D2EBEF", fg=TEXT,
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
        x = self.form_canvas.winfo_x() + 30
        y = self.form_canvas.winfo_y() + self.account_entry_canvas.winfo_y() + self.account_entry_canvas.winfo_height() - 1
        width = max(220, self.account_entry_canvas.winfo_width())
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
        accent = tk.Frame(self.status_panel, bg=PRIMARY, width=6)
        accent.grid(row=0, column=0, rowspan=3, sticky="nsw")
        self.status_icon = self._mini_icon(self.status_panel, "!", WARNING, row=0)
        status_text = tk.Frame(self.status_panel, bg=CARD_BG)
        status_text.grid(row=0, column=2, sticky="ew", padx=(10, 28), pady=(20, 12))
        status_text.grid_columnconfigure(1, weight=1, minsize=120)
        tk.Label(status_text, text="操作状态：", bg=CARD_BG, fg=TEXT,
                 font=("Microsoft YaHei UI", 10, "bold")).grid(row=0, column=0, sticky="nw")
        self.status_label = tk.Label(status_text, textvariable=self.status_msg_var, bg=CARD_BG,
                                     fg=TEXT, font=("Microsoft YaHei UI", 10),
                                     justify="left", wraplength=520)
        self.status_label.grid(row=0, column=1, sticky="ew")
        self.status_label.configure(anchor="w")
        self.status_label.bind("<Configure>", self._wrap_to_width)

        sep = tk.Frame(self.status_panel, bg="#E5EDF4", height=1)
        sep.grid(row=1, column=1, columnspan=2, sticky="ew", padx=36, pady=(0, 0))

        self.flow_icon = self._mini_icon(self.status_panel, "◆", BLUE, row=2)
        flow_text = tk.Frame(self.status_panel, bg=CARD_BG)
        flow_text.grid(row=2, column=2, sticky="ew", padx=(10, 28), pady=(14, 20))
        flow_text.grid_columnconfigure(1, weight=1, minsize=120)
        self.detail_title = tk.StringVar(value="流量：")
        tk.Label(flow_text, textvariable=self.detail_title, bg=CARD_BG, fg=TEXT,
                 font=("Microsoft YaHei UI", 10, "bold")).grid(row=0, column=0, sticky="nw")
        self.detail_grid = tk.Frame(flow_text, bg=CARD_BG)
        self.detail_grid.grid(row=0, column=1, sticky="ew")
        self.detail_grid.grid_columnconfigure(2, weight=1)
        self.detail_grid.grid_columnconfigure(0, minsize=tkfont.Font(
            font=("Microsoft YaHei UI", 10)).measure("计费方式"))

    @staticmethod
    def _wrap_to_width(event):
        label = event.widget
        wrap = max(30, event.width - 6)
        if int(label.cget("wraplength")) != wrap:
            label.configure(wraplength=wrap)

    def _render_details(self, *_):
        for child in self.detail_grid.winfo_children():
            child.destroy()
        opts = dict(bg=CARD_BG, fg="#334155", font=("Microsoft YaHei UI", 10),
                    anchor="nw", justify="left", padx=0, pady=1)
        for row, line in enumerate(self.flow_msg_var.get().splitlines()):
            name, colon, value = line.partition("：")
            field = bool(colon and 1 <= len(name) <= 6)
            if field:
                if len(name) == 2:
                    name = "　　".join(name)
                tk.Label(self.detail_grid, text=name, **opts).grid(row=row, column=0, sticky="nw")
                tk.Label(self.detail_grid, text="：", **opts).grid(row=row, column=1, sticky="nw")
            label = tk.Label(self.detail_grid, text=value if field else line, wraplength=320, **opts)
            label.grid(row=row, column=2 if field else 0, columnspan=1 if field else 3, sticky="ew")
            label.bind("<Configure>", self._wrap_to_width)

    def _mini_icon(self, parent, symbol, color, row):
        kind = "warning" if symbol == "!" else "flow"
        icon = VectorIcon(parent, kind, size=32, color=color, bg=CARD_BG)
        icon.grid(row=row, column=1, sticky="nw", padx=(24, 0), pady=(20 if row == 0 else 14, 0))
        return icon

    def _update_scroll_region(self, event=None):
        bbox = self.canvas.bbox("all")
        if bbox:
            x1, y1, x2, y2 = bbox
            bbox = (x1, y1, x2, y2 + 34)
        self.canvas.configure(scrollregion=bbox)
        if self.content.winfo_reqheight() <= self.canvas.winfo_height():
            self.canvas.yview_moveto(0)

    def _resize_content(self, event):
        width = max(1, event.width)
        self.canvas.itemconfigure(self.content_window, width=width)
        if getattr(self, "account_history_expanded", False):
            self.after_idle(self._place_account_history_overlay)

    def _on_mousewheel(self, event):
        try:
            if self.account_history_expanded and str(event.widget).startswith(str(self.account_history_panel)):
                self.history_view.yview_scroll(-int(event.delta / 120), "units")
                return "break"
            if self.canvas.winfo_height() < self.content.winfo_reqheight():
                self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                if getattr(self, "account_history_expanded", False):
                    self.after_idle(self._place_account_history_overlay)
        except Exception:
            pass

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
        account, operator = self._account(), self.operator_index()
        mode = self.last_mode
        self._run("注销中，请稍候...", lambda: self.client.logout(account, operator, mode))

    def refresh(self):
        self._save_if_complete()
        account, password, operator = self._account(), self._password(), self.operator_index()
        mode = self.last_mode
        self._run("刷新套餐中，请稍候..." if mode != "wired" and operator == 1 else "刷新流量中，请稍候...",
                  lambda: self.client.refresh(account, password, operator, mode))

    def detect(self):
        account, password, operator = self._account(), self._password(), self.operator_index()
        self._detect_timer = None
        if not account:
            self._set_result("请填写学号和密码", "等待查询")
            return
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

    def _schedule_detection(self, delay):
        self._password_edited = False
        self._cancel_detection()
        self.logged_in = False
        self.connected_mode = ""
        if not self._active:
            self._apply_connection_state(False)
        self._set_result("正在检测登录状态…" if self._account() else "请填写学号和密码", "等待查询")
        if self._account():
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
                status = ("本机已联网" if logged_in else status) + "，自助服务账号已锁定"
        self._set_busy(False, status)
        self.flow_msg_var.set(self._clean_flow(flow))
        self._settle_layout()
        if is_captcha_status(status):
            self.show_captcha_notice(extract_login_url_from_message(status))
        elif not quiet and not warning and not (connected_mode and logged_in):
            # Logout can fail while the device is still online. Only explicit successes expire.
            success = status == "已注销" or (logged_in and (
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
        self.after_idle(self._grow_to_content)
        self.after_idle(self._update_scroll_region)

    def _grow_to_content(self):
        self.update_idletasks()
        req_h = self.content.winfo_reqheight() + 32
        max_h = self.winfo_screenheight() - 80
        cur_w, cur_h = self.winfo_width(), self.winfo_height()
        new_h = max(cur_h, min(max_h, req_h))
        if new_h > cur_h and self.state() == "normal":
            x, y = self.winfo_x(), self.winfo_y()
            if 0 <= y < self.winfo_screenheight() and x >= 0:
                y = max(0, min(y, max_h - new_h + 10))
                self.geometry(f"{cur_w}x{new_h}+{x}+{y}")
            else:
                self.geometry(f"{cur_w}x{new_h}")
        self._update_scroll_region()

    def _load_config(self):
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return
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

    def _save_if_complete(self):
        if self._account() and self._password():
            self._save_config()

    def _save_config(self):
        if self.save_var.get():
            self._remember_current_account()
        else:
            self.saved_accounts.pop(self._account(), None)
            self.account_order = [key for key in self.account_order if key in self.saved_accounts]
        current = self._account() if self.save_var.get() else ""
        self._write_accounts(self.saved_accounts, self.account_order, current)

    def _write_accounts(self, accounts, order, current):
        if not accounts:
            CONFIG_PATH.unlink(missing_ok=True)
            self._stored_default = ""
            return
        APP_DIR.mkdir(parents=True, exist_ok=True)
        record = accounts.get(current, {})
        payload = json.dumps({
            "current_account": current,
            "account": current,
            "password": record.get("password", ""),
            "operator": record.get("operator", OPERATORS[0][0]),
            "accounts": accounts,
            "account_order": order,
            "save": self.save_var.get(),
        }, ensure_ascii=False, indent=2)
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=APP_DIR, delete=False) as f:
            temp_path = Path(f.name)
            f.write(payload)
        try:
            os.replace(temp_path, CONFIG_PATH)
            self._stored_default = current
        finally:
            temp_path.unlink(missing_ok=True)

    def show_notice(self, message, *, success=False):
        self._modal("提示", str(message), confirm_text="确定" if success else "关闭",
                    cancel_text=None, kind="notice", auto_close_ms=1000 if success else None)

    def _create_modal_overlay(self):
        self.update_idletasks()
        overlay = tk.Canvas(self, bg=self.cget("bg"), highlightthickness=0, bd=0)
        overlay.place(x=0, y=0, relwidth=1, relheight=1)
        overlay.tk.call("raise", overlay._w)
        shade = None
        photo = self._modal_background_photo()
        if photo:
            overlay._mask_photo = photo
            overlay.create_image(0, 0, image=photo, anchor="nw")
        else:
            shade = overlay.create_rectangle(0, 0, 1, 1, fill="#9CA3AF", outline="")
        return overlay, shade

    def _modal_background_photo(self):
        if Image is None or ImageGrab is None or ImageTk is None:
            return None
        try:
            x = self.winfo_rootx()
            y = self.winfo_rooty()
            w = max(1, self.winfo_width())
            h = max(1, self.winfo_height())
            shot = ImageGrab.grab(bbox=(x, y, x + w, y + h)).convert("RGB")
            smoke = Image.new("RGB", shot.size, "#9CA3AF")
            dimmed = Image.blend(shot, smoke, 0.50)
            dimmed = Image.blend(dimmed, Image.new("RGB", shot.size, "#111827"), 0.20)
            return ImageTk.PhotoImage(dimmed)
        except Exception as exc:
            diag_log("Modal background capture failed", error=safe_error_message(exc), raw_error=repr(exc))
            return None

    def show_captcha_notice(self, login_url):
        login_url = login_url or self.client.login_page_url()
        title = "需要网页端验证"
        message = "已触发随机验证码，请前往网页端验证登录。"

        overlay, shade = self._create_modal_overlay()
        w = min(560, max(460, self.winfo_width() - 140))
        box = RoundedCanvas(overlay, radius=24, fill=CARD_BG, outline="#DDE7EF", width=1, height=300)
        box_window = overlay.create_window(self.winfo_width() / 2, self.winfo_height() / 2,
                                           window=box, width=w, height=300)
        inner = tk.Frame(box, bg=CARD_BG)
        win = box.create_window((1, 1), window=inner, anchor="nw")
        box.bind("<Configure>", lambda e: box.itemconfigure(win, width=max(2, e.width - 2), height=max(2, e.height - 2)), add=True)
        inner.grid_columnconfigure(0, weight=1)

        closed = {"value": False}

        def close():
            if closed["value"]:
                return
            closed["value"] = True
            try:
                overlay.grab_release()
            except Exception:
                pass
            overlay.destroy()

        close_btn = tk.Button(inner, text="×", command=close, bg=CARD_BG, fg=MUTED, bd=0,
                              activebackground=CARD_BG, activeforeground=TEXT,
                              font=("Microsoft YaHei UI", 18, "bold"), cursor="hand2")
        close_btn.grid(row=0, column=0, sticky="ne", padx=20, pady=(14, 0))

        VectorIcon(inner, "notice", size=66, color="#F59E0B", bg=CARD_BG).grid(row=1, column=0, pady=(0, 8))
        tk.Label(inner, text=title, bg=CARD_BG, fg=TEXT,
                 font=("Microsoft YaHei UI", 18, "bold")).grid(row=2, column=0, sticky="ew", padx=42, pady=(0, 10))
        tk.Label(inner, text=message, bg=CARD_BG, fg="#1E293B",
                 font=("Microsoft YaHei UI", 12), justify="center",
                 wraplength=max(300, w - 90)).grid(row=3, column=0, sticky="ew", padx=42, pady=(0, 8))
        tk.Label(inner, text=login_url, bg=CARD_BG, fg=MUTED,
                 font=("Microsoft YaHei UI", 9), justify="center",
                 wraplength=max(300, w - 90)).grid(row=4, column=0, sticky="ew", padx=42, pady=(0, 20))

        btn_row = tk.Frame(inner, bg=CARD_BG)
        btn_row.grid(row=5, column=0, sticky="ew", padx=38, pady=(0, 30))
        btn_row.grid_columnconfigure(0, weight=1)
        btn_row.grid_columnconfigure(1, weight=1)

        def open_page():
            try:
                webbrowser.open(login_url)
            finally:
                close()

        def copy_url():
            try:
                self.clipboard_clear()
                self.clipboard_append(login_url)
                self.update()
            finally:
                close()

        RoundButton(btn_row, "前往网页端", open_page, PRIMARY, "#FFFFFF",
                    hover=PRIMARY_HOVER, outline=PRIMARY, height=46, radius=10,
                    font_size=12).grid(row=0, column=0, sticky="ew", padx=(0, 10))
        RoundButton(btn_row, "复制登录页链接", copy_url, "#F8FBFF", BLUE,
                    hover=SOFT_BLUE, outline="#8BB7FF", height=46, radius=10,
                    font_size=12).grid(row=0, column=1, sticky="ew", padx=(10, 0))

        def layout(event=None):
            if shade:
                overlay.coords(shade, 0, 0, overlay.winfo_width(), overlay.winfo_height())
            final_h = min(max(300, inner.winfo_reqheight() + 2), max(300, overlay.winfo_height() - 90))
            overlay.itemconfigure(box_window, width=w, height=final_h)
            overlay.coords(box_window, overlay.winfo_width() / 2, overlay.winfo_height() / 2)

        overlay.bind("<Configure>", layout, add=True)
        overlay.bind("<Escape>", lambda event: close())
        self.update_idletasks()
        layout()
        overlay.focus_set()
        overlay.grab_set()

    def _close_and_save(self):
        self._save_if_complete()
        self.destroy()

    def confirm_exit(self):
        self._modal("退出应用？", "确定要退出天科校园网吗", confirm_text="退出",
                    cancel_text="取消", on_confirm=self._close_and_save, kind="exit")

    def _modal(self, title, message, confirm_text="\u786e\u5b9a", cancel_text="\u53d6\u6d88", on_confirm=None,
               kind="notice", auto_close_ms=None):
        message = str(message or "")

        overlay, shade = self._create_modal_overlay()
        w = min(520, max(430, self.winfo_width() - 160))
        box = RoundedCanvas(overlay, radius=22, fill=CARD_BG, outline="#DDE7EF", width=1, height=320)
        box_window = overlay.create_window(self.winfo_width() / 2, self.winfo_height() / 2,
                                           window=box, width=w, height=320)

        inner = tk.Frame(box, bg=CARD_BG)
        win = box.create_window((1, 1), window=inner, anchor="nw")
        box.bind(
            "<Configure>",
            lambda e: box.itemconfigure(win, width=max(2, e.width - 2), height=max(2, e.height - 2)),
            add=True,
        )
        inner.grid_columnconfigure(0, weight=1)

        VectorIcon(inner, "exit" if kind == "exit" else "notice",
                   size=72, color=PRIMARY, bg=CARD_BG).grid(row=0, column=0, pady=(28, 10))
        tk.Label(
            inner,
            text=title,
            bg=CARD_BG,
            fg=TEXT,
            font=("Microsoft YaHei UI", 18, "bold"),
        ).grid(row=1, column=0, sticky="ew", padx=38, pady=(0, 12))

        msg_label = tk.Label(
            inner,
            text=message,
            bg=CARD_BG,
            fg="#1E293B",
            font=("Microsoft YaHei UI", 12),
            justify="center",
            wraplength=max(280, w - 90),
        )
        # Constrain long gateway messages so the close button always stays visible.
        if kind == "notice" and msg_label.winfo_reqheight() > self.minsize()[1] - 420:
            msg_label.destroy()
            body = tk.Frame(inner, bg=CARD_BG)
            body.grid(row=2, column=0, sticky="ew", padx=36, pady=(0, 26))
            font = tkfont.Font(family="Microsoft YaHei UI", size=12)
            detail = tk.Text(body, wrap="char", bg=CARD_BG, fg=TEXT, bd=0, highlightthickness=0,
                             width=1, height=max(2, 240 // font.metrics("linespace")),
                             font=font, takefocus=False)
            detail._message_font = font
            scroll = ttk.Scrollbar(body, orient="vertical", command=detail.yview)
            detail.insert("1.0", message)
            detail.configure(state="disabled", yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            detail.pack(side="left", fill="both", expand=True)
        else:
            msg_label.grid(row=2, column=0, sticky="ew", padx=42, pady=(0, 26))

        btn_row = tk.Frame(inner, bg=CARD_BG)
        btn_row.grid(row=3, column=0, sticky="ew", padx=38, pady=(0, 30))
        if cancel_text:
            btn_row.grid_columnconfigure(0, weight=1)
            btn_row.grid_columnconfigure(1, weight=1)
        else:
            btn_row.grid_columnconfigure(0, weight=1)

        closed = {"value": False}

        def close(confirm=False):
            if closed["value"]:
                return
            closed["value"] = True
            try:
                overlay.grab_release()
            except Exception:
                pass
            overlay.destroy()
            if confirm and on_confirm:
                on_confirm()

        if cancel_text:
            cancel = RoundButton(
                btn_row,
                cancel_text,
                lambda: close(False),
                "#F8FBFF",
                BLUE,
                hover=SOFT_BLUE,
                outline="#8BB7FF",
                height=46,
                radius=10,
                font_size=12,
            )
            cancel.grid(row=0, column=0, sticky="ew", padx=(0, 10))
            ok_col = 1
        else:
            ok_col = 0

        ok = RoundButton(
            btn_row,
            confirm_text,
            lambda: close(True),
            PRIMARY,
            "#FFFFFF",
            hover=PRIMARY_HOVER,
            outline=PRIMARY,
            height=46,
            radius=10,
            font_size=12,
        )
        ok.grid(row=0, column=ok_col, sticky="ew", padx=(10 if cancel_text else 0, 0))

        def layout(event=None):
            if shade:
                overlay.coords(shade, 0, 0, overlay.winfo_width(), overlay.winfo_height())
            final_h = min(max(270, inner.winfo_reqheight() + 2), max(270, overlay.winfo_height() - 90))
            overlay.itemconfigure(box_window, width=w, height=final_h)
            overlay.coords(box_window, overlay.winfo_width() / 2, overlay.winfo_height() / 2)

        overlay.bind("<Configure>", layout, add=True)
        if cancel_text or auto_close_ms:
            overlay.bind("<Escape>", lambda event: close(False))
        overlay.bind("<Return>", lambda event: close(True))
        self.update_idletasks()
        layout()
        overlay.focus_set()
        overlay.grab_set()
        ok.focus_set()
        if auto_close_ms and not cancel_text and kind != "exit":
            overlay.after(auto_close_ms, lambda: close(False))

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
