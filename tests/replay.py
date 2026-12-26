"""Offline replay. Run with Python 3.9+ and JDK 17+ on PATH: python tests/replay.py <HAR directory>."""
import base64
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "Windows-tust-net"))
import tust_campus_login_windows as app

samples = Path(sys.argv[1])
account = "12345678"
ip = "192.0.2.1"
password = "a+b&%="


def capture(name, path, status=200):
    data = json.loads((samples / (name + ".har")).read_text("utf-8-sig"))
    return next(e for e in data["log"]["entries"]
                if urlsplit(e["request"]["url"]).path == path and e["response"]["status"] == status)


def body(entry):
    return entry["response"]["content"]["text"]


def parse(url):
    u = urlsplit(url)
    return u.netloc, u.path, parse_qsl(u.query, keep_blank_values=True)


login = capture("登录", "/eportal/portal/login")
unbind = capture("注销", "/eportal/portal/mac/unbind")
logout = capture("注销", "/eportal/portal/logout")
plan = body(capture("研究生联通30元储值卡组", "/dashboard"))
original = app.parse_plan(plan)["账号"]
# Pass only the relevant HTML rows and UID assignment into the JVM.
rows = re.findall(r"<label\b[^>]*>[^<>]*</label>\s*(?:</div>\s*)?<div\b[^>]*>.*?</div>", plan, re.S)
dashboard = "\n".join(rows).replace(original, account)
portal = re.search(r"\buid='[^']+'", body(capture("登录", "/")))[0].replace(original, account)
assert portal == "uid='" + account + "@unicom'"
page = body(capture("登录", "/"))
actual_ip = dict(parse(logout["request"]["url"])[2])["wlan_user_ip"]
assert app.portal_ipv4(page, "") == actual_ip
portal += ";" + re.search(r"\bv4ip='[0-9.]+'", page)[0].replace(actual_ip, ip)
assert app.portal_ipv4(portal, "192.0.2.44") == ip
assert app.portal_success(body(login), "认证成功")
assert not app.portal_success(body(unbind), "注销成功")
assert app.portal_success(body(logout), "注销成功")
assert not app.portal_success('dr1003({"result":0,"msg":"logout failed"})', "注销成功")
assert app.portal_success('{"result":"1"}', "注销成功")


def compare(url, entry):
    host, endpoint, params = parse(entry["request"]["url"])
    expected = []
    for k, v in params:
        if k == "user_account":
            v = v.replace(original, account)
        if k == "user_password" and entry is login:
            v = password
        if k == "wlan_user_ip":
            v = str(app.ip_to_unsigned_int(ip)) if v.isdigit() else ip
        expected.append((k, v))
    assert parse(url) == (host, endpoint, expected), endpoint


lock_page = body(capture("账户被锁定", "/login/"))
assert app.USS_LOCK_NOTICE in lock_page
# Pass only the public warning to the JVM, never the form, session or account.
lock_tip = app.USS_LOCK_NOTICE
with tempfile.TemporaryDirectory() as temp:
    android = root / "android-public-source"
    if not android.exists():
        android = root / "Android-tust-net"
    java = next((android / "app/src/main/java").rglob("Unicom.java"))
    subprocess.run(["javac", "-encoding", "UTF-8", "-d", temp, java, root / "tests/UnicomReplay.java"], check=True)
    data = b"".join(base64.b64encode(value.encode()) + b"\n" for value in (dashboard, portal, lock_tip))
    result = subprocess.run(["java", "-ea", "-Dfile.encoding=UTF-8", "-cp", temp, "com.codex.campuslogin.UnicomReplay"],
                            check=True, input=data, stdout=subprocess.PIPE)
    lines = result.stdout.decode().splitlines()
    for url, record in zip(lines[:3], (login, unbind, logout)):
        compare(url, record)
    text = app.format_unicom(dashboard, account)
    assert lines[3:] == text.splitlines()
    assert all(s in text for s in ("状态：正常", "套餐：研究生联通30元储值卡组", "流量：不限量",
                                   "计费方式：按使用流量计费", "计费周期：2026-12-01 至 2027-01-01", "到期日期：2027-06-30"))
    assert "剩余" not in text
print("PASS Android / Windows plan fields and Android requests")


class Offline(app.UnicomWifi):
    page = "uid='';v4ip='192.0.2.1';"
    reject = False
    fail_unbind = False
    fail_uss = False
    access = True
    logins = 0
    lag = 0
    pending = False
    def _internet_available(self, local_ip):
        assert local_ip in (ip, "192.0.2.44")
        return self.access

    def get(self, url, timeout=10):
        path = urlsplit(url).path
        if path == "/":
            if self.pending:
                if self.lag > 0:
                    self.lag -= 1
                else:
                    self.page = portal
                    self.pending = False
            return self.page
        if path.endswith("/mac/unbind"):
            compare(url, unbind)
            if self.fail_unbind:
                raise TimeoutError()
            return body(unbind)
        if path.endswith("/logout"):
            compare(url, logout)
            return '{"result":0,"msg":"logout failed"}' if self.reject else body(logout)
        if path.endswith("/portal/login"):
            compare(url, login)
            self.logins += 1
            self.pending = not self.reject
            return 'dr1009({"result":0,"msg":"AC认证失败","ret_code":1});' if self.reject else body(login)
        raise AssertionError(path)

    def query_uss_flow(self, student, secret):
        if self.fail_uss:
            raise TimeoutError()
        return dashboard if student == account and secret == password else ""

    def post_form(self, *args, **kwargs):
        raise AssertionError("Unexpected POST")


client = app.CampusClient()
client.wifi = fake = Offline()
with patch.object(app, "get_route_ipv4", return_value=ip) as route, patch.object(app.time, "sleep"):
    offline = fake.page
    assert client.detect(account, password, 1)[1:] == (text, False)
    fake.lag = 10
    status, info, active = client.login(account, password, 1, "wifi")
    assert not active and "未确认" in status and info == text and fake.logins == 1
    fake.reject = True
    assert not client.logout(account, 1)[2]
    fake.reject = False
    fake.lag = 2
    fake.pending = False
    assert client.login(account + "@unicom", password, 1, "wifi")[1:] == (text, True)
    assert fake.logins == 2
    assert client.detect(account, password, 1)[2]
    fake.access = False
    status, _, active = client.login(account, password, 1, "wifi")
    assert not active and "外网检测未通过" in status and fake.logins == 3
    assert not client.detect(account, password, 1)[2]
    fake.access = True
    fake.page = offline
    fake.reject = True
    error, _, ok = client.login(account, password, 1, "wifi")
    assert not ok and "AC认证失败" in error and "（1）" in error and ip in error and password not in error
    fake.reject = False
    fake.fail_uss = True
    status, info, active = client.login(account, password, 1, "wifi")
    assert active and "状态：未知" in info
    fake.fail_uss = False
    fake.page = portal
    route.return_value = "192.0.2.44"
    assert client.refresh(account, password, 1)[1:] == (text, True)
    assert client.logout(account, 1)[0] == account + "已注销，请登录新账号！"
    # Reconnect from the same NAT with no portal uid and a different LAN address.
    fake.page = "uid='';v4ip='192.0.2.1';"
    assert client.login(account, password, 1, "wifi")[0] == "当前账号已在线！"
    fake.page = "ss3='c0000201';"
    assert client.login(account, password, 1, "wifi")[0] == "当前账号已在线！"
    fake.page = portal
    fake.fail_unbind = True
    assert client.logout(account, 1)[0] == account + "已注销，请登录新账号！"
    fake.reject = True
    failure, _, active = client.logout(account, 1)
    assert "未成功" in failure and active
    fake.access = False
    # A failed Internet probe does not invalidate the gateway session.
    assert client.logout(account, 1)[2]
    fake.access = True
    fake.page = ""
    count = fake.logins
    assert "校园网侧 IP" in client.login(account, password, 1, "wifi")[0]
    assert fake.logins == count
    fake.page = portal
    with patch.object(client, "_original_login", return_value=("wired", "", True)) as wired:
        assert client.login(account, password, 1, "wired")[0] == "wired"
        wired.assert_called_once_with(account, password, 1, "wired")
    with patch.object(client, "_original_logout", return_value=("wired", "", False)) as wired:
        assert client.logout(account, 1, "wired")[0] == "wired"
        wired.assert_called_once_with(account)
    with patch.object(client, "_original_refresh", return_value=("wired", "", True)) as wired:
        assert client.refresh(account, password, 1, "wired")[0] == "wired"
        wired.assert_called_once_with(account, password)
    for index, suffix in [(0, ""), (2, "@cmcc"), (3, "@telecom")]:
        with patch.object(app, "get_local_ipv6", return_value=""):
            params = dict(parse(client.login_url(ip, account, password, index))[2])
            assert params["user_account"] == ",0," + account + suffix
assert "状态：欠费" in app.format_unicom(dashboard.replace("正常", "冻结"), account)
assert "状态：未知" in app.format_unicom(dashboard.replace("正常", ""), account)
assert "储值卡" not in app.format_unicom(dashboard, "87654321")
print("PASS Windows requests, status, missing USS, device detection, logout and other operators")

# A different selection must never be used for gateway logout or mixed into traffic.
selected = "87654321"
fake = client.wifi = Offline()
fake.page = portal
traffic = '{"userName":"87654321","useFlow":10,"leftFlow":25}'
expected_status = "当前12345678（中国联通）已在线，切换账号请先点击注销按钮！"
with patch.object(client, "query_uss_flow", return_value=traffic) as uss, \
     patch.object(fake, "get", wraps=fake.get) as requests, \
     patch.object(app, "get_route_ipv4", return_value="192.0.2.44"), \
     patch.object(app.time, "sleep"):
    for operation in (client.detect, client.refresh):
        status, detail, occupied = operation(selected, "selected-secret", 0)
        assert occupied and status == expected_status and "已用流量：10 MB" in detail
        uss.assert_called_with(selected, "selected-secret")
    assert client.detect("", "", 0)[0] == expected_status
    assert client.detect(account, password, 0)[0] == expected_status
    assert client.detect(account, password, 1)[0] == "当前账号已在线！"
    assert client.logout(selected, 0)[0] == "12345678已注销，请登录新账号！"
    # The mock gateway checks the full captured Unicom unbind + Radius URLs.
    assert [urlsplit(c.args[0]).path for c in requests.call_args_list[-3:]] == [
        "/", "/eportal/portal/mac/unbind", "/eportal/portal/logout"]
    fake.page = offline
    assert client.detect(selected, "selected-secret", 0)[0] == "当前未登录，请点击联网按钮！"
    with patch.object(client, "select_campus_network", return_value="192.0.2.44"), \
         patch.object(client, "get", return_value='{"result":"1"}') as gateway, \
         patch.object(client, "safe_extra_flow", return_value=traffic), \
         patch.object(app, "get_local_ipv6", return_value=""):
        assert client.login(selected, "selected-secret", 0, "wifi")[2]
        submitted = dict(parse(gateway.call_args.args[0])[2])
        assert submitted["user_account"] == ",0," + selected
        assert submitted["user_password"] == "selected-secret" and submitted["wlan_user_ip"] == ip
    fake.page = portal
    assert client.detect(selected, "selected-secret", 0)[0] == expected_status
    fake.page = "uid='87654321@tust';v4ip='192.0.2.1';"
    # Portal changed between displaying the status and pressing logout.
    status, detail, occupied = client.refresh(account, password, 1)
    assert status == "当前87654321（校园网）已在线，切换账号请先点击注销按钮！"
    assert "不限量" in detail and occupied
    with patch.object(fake, "get", side_effect=[fake.page, '{"result":1}']) as calls:
        assert client.logout(account, 1)[0] == "87654321已注销，请登录新账号！"
        assert calls.call_count == 2 and "v=9016" in calls.call_args.args[0]
    for page in ("uid='12345678@other';v4ip='192.0.2.1';", "uid='12345678@unicom';"):
        with patch.object(fake, "get", return_value=page) as calls:
            assert client.logout(selected, 0, "wifi")[0] == app.UNKNOWN_SESSION
            assert all(c.args[0].endswith("/") for c in calls.call_args_list)
    for suffix, operator in [("@cmcc", 2), ("@telecom", 3), ("", 0), ("@tust", 0)]:
        session = app.PortalSession(account + suffix, ip)
        assert session.matches(account, operator)
        assert app.OPERATORS[operator][0] in session.notice(selected, 1)
print("PASS v1.3 selected account traffic, live logout, next login, reversed lines and changed gateway")

# A redirect, a captive portal HTML page and a timeout cannot verify Internet access.
with patch.object(app.http.client, "HTTPConnection") as connection:
    response = connection.return_value.getresponse.return_value
    for code, data, expected in [(200, b"Microsoft Connect Test", True), (302, b"Microsoft Connect Test", False),
                                 (200, b"<html>login</html>", False), (204, b"", False)]:
        response.status = code
        response.read.return_value = data
        assert app.UnicomWifi._internet_available(ip) == expected
        assert connection.call_args.kwargs["source_address"] == (ip, 0)
    connection.return_value.getresponse.side_effect = TimeoutError()
    assert not app.UnicomWifi._internet_available(ip)
print("PASS delayed/absent session, blocked Internet, retry without restart and failed logout")

# Exercise both USS hosts, keeping requests entirely offline.
class PlanReplay(app.UnicomWifi):
    def get(self, url, timeout=10):
        path = urlsplit(url)
        if path.hostname == "uss.tust.edu.cn":
            raise TimeoutError()
        assert path.hostname == "59.67.5.95"
        if path.path == "/login/":
            return '<form action="/login/verify"><input name="checkcode" value="sample"></form>'
        if path.path == "/login/randomCode":
            return ""
        raise AssertionError(path.path)

    def post_form(self, url, data, timeout=12):
        assert url == "http://59.67.5.95/login/verify"
        assert data["account"] == account and data["password"] == password
        return dashboard


assert app.format_unicom(PlanReplay().query_uss_flow(account, password), account) == text
assert app.portal_ipv4("// v4ip='192.0.2.88'", ip) == ip
assert app.portal_ipv4("v4ip='300.0.2.88'", ip) == ip
assert app.portal_ipv4("v4ip='192.0.2.88';ss5='192.0.2.1';", "192.0.2.44") == ip
assert app.portal_ipv4(portal, "192.0.2.44", "wlanuserip=192.0.2.9") == "192.0.2.9"
print("PASS WiFi USS fallback, wired dispatch, gateway IP precedence, NAT reconnect and AC error")


# Run the real urllib cookie and redirect handlers against an in-memory HTTP fixture.
# No sockets or real user credentials are used.
from urllib.request import BaseHandler, build_opener, HTTPCookieProcessor, ProxyHandler
from urllib.response import addinfourl
from email.message import Message
from io import BytesIO


class UssHTTP(BaseHandler):
    handler_order = 100

    def __init__(self):
        self.requests = []

    def http_open(self, request):
        url = urlsplit(request.full_url)
        assert url.hostname == "uss.tust.edu.cn"
        headers = {k.lower(): v for k, v in request.header_items()}
        self.requests.append((request.get_method(), url.path))
        assert headers.get("user-agent") == app.HTTP_UA
        assert headers.get("accept-language", "").startswith("zh-CN")
        result = Message()
        result['Content-Type'] = 'text/html; charset=UTF-8'
        code = 200
        if url.path == "/login/":
            result['Set-Cookie'] = 'sid=sample; Path=/; HttpOnly'
            content = '<form action="/login/verify"><input name="checkcode" value="test"></form>'
        else:
            assert headers.get("cookie") == "sid=sample"
            if url.path == "/login/randomCode":
                content = ""
            elif url.path == "/login/verify":
                assert request.get_method() == 'POST'
                assert headers["origin"] == "http://uss.tust.edu.cn"
                assert headers["referer"] == "http://uss.tust.edu.cn/login/"
                assert dict(parse_qsl(request.data.decode(), keep_blank_values=True)) == dict(
                    foo="", bar="", account=account, password=password, code="", checkcode="test")
                code = 302
                result["Location"] = "/dashboard"
                content = ""
            elif url.path == "/dashboard":
                content = dashboard
            else:
                raise AssertionError(url.path)
        response = addinfourl(BytesIO(content.encode()), result, request.full_url, code)
        response.msg = "Found" if code == 302 else "OK"
        return response


fixture = UssHTTP()
wifi = app.UnicomWifi()
wifi.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(wifi.cookies), fixture)
assert app.format_unicom(wifi.query_uss_flow(account, password), account) == text
assert fixture.requests == [("GET", "/login/"), ("GET", "/login/randomCode"),
                            ("POST", "/login/verify"), ("GET", "/dashboard")]
print("PASS USS form, cookie, request headers, HTTP 302 and plan parsing")


class LockedService(app.UnicomWifi):
    posts = 0
    requests = 0

    def get(self, url, timeout=10):
        self.requests += 1
        if "/login/randomCode" in url:
            return ""
        assert "/login/" in url
        return '<form action="/login/verify"><input name="checkcode" value="sample"></form>'

    def post_form(self, url, data, timeout=12):
        self.posts += 1
        return lock_page


with tempfile.TemporaryDirectory() as folder, patch.object(app, "APP_DIR", Path(folder)), patch.object(app.time, "time", return_value=100000) as clock:
    service = LockedService()
    def rejected(client):
        try:
            client.query_uss_flow(account, password)
        except app.UssRejected as err:
            assert app.USS_LOCK_NOTICE in str(err)
        else:
            raise AssertionError("lock not propagated")
    rejected(service)
    assert service.posts == 1 and service.requests == 2
    clock.return_value += 900
    rejected(service)
    assert service.posts == 1 and service.requests == 2
    restarted = LockedService()
    rejected(restarted)
    assert not restarted.posts and not restarted.requests
    assert not restarted.guard.notice("87654321")
    assert restarted.guard.notice(account + "@unicom") == app.USS_LOCK_NOTICE
    client = app.CampusClient()
    with patch.object(client, "get", side_effect=AssertionError("unexpected network")):
        rejected(client)
    clock.return_value += 901
    assert not restarted.guard.notice(account)
    assert not list(Path(folder).iterdir())
    print("PASS actual lock HAR, one POST, no fallback, scoped restart cooldown, expiry")
