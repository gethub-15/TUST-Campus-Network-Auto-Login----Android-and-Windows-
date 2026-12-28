"""Windows Tk regression checks with synthetic settings and no network access."""
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Windows-tust-net"))
import tust_campus_login_windows as app


def spin(ms):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        window.update()
        time.sleep(0.005)


def wait_for_result():
    end = time.monotonic() + 4
    while window._active or window._detect_timer is not None:
        assert time.monotonic() < end, "Detection queue stalled"
        spin(20)
    spin(50)


plan = ("账号：20000002\n状态：正常\n套餐：研究生联通30元储值卡组\n流量：不限量\n"
        "计费方式：按使用流量计费\n计费周期：2026-12-01 至 2027-01-01\n"
        "到期日期：2027-06-30\n当前在线：2 台，其他 IP：192.0.2.10、192.0.2.11")
usage = app.format_flow((34567, 23456, 11111, 2), '{"userGroup":{"flowStart":34567}}')
calls = []


def fake_detect(account, password, operator):
    calls.append((account, password, operator))
    if operator == 2:
        time.sleep(0.35)
    return f"账号 {account} / 方式 {operator}", plan if operator == 1 else usage, True


def operator(index):
    window.operator_combo.current(index)
    window.operator_combo.event_generate("<<ComboboxSelected>>")


def check_rows(count):
    panel = window.status_panel
    assert panel.winfo_height() >= panel.winfo_reqheight()
    assert window.info_view.winfo_height() >= panel.winfo_height() or window.info_scroll.winfo_ismapped()
    if window._wide:
        assert window.form_canvas.winfo_rootx() + window.form_canvas.winfo_width() <= window.status_canvas.winfo_rootx()
    else:
        assert window.form_canvas.winfo_rooty() + window.form_canvas.winfo_height() <= window.status_canvas.winfo_rooty()
    rows = window.detail_grid.winfo_children()
    assert len(rows) == count * 3
    assert len({label.winfo_rootx() for label in rows[1::3]}) == 1
    assert len({label.winfo_rootx() for label in rows[2::3]}) == 1
    for label in rows:
        assert label.winfo_height() >= label.winfo_reqheight()
        assert label.winfo_rooty() + label.winfo_height() <= panel.winfo_rooty() + panel.winfo_height()
        assert label.winfo_rootx() + label.winfo_width() <= panel.winfo_rootx() + panel.winfo_width()
    return panel.winfo_height()


app.enable_dpi_awareness()
with tempfile.TemporaryDirectory() as directory, patch.object(app.CampusClient, "detect", staticmethod(fake_detect)):
    app.APP_DIR = Path(directory)
    app.CONFIG_PATH = app.APP_DIR / "config.json"
    app.CONFIG_PATH.write_text(json.dumps({"account": "10000001", "password": "first",
                                            "operator": "校园网", "save": True}), encoding="utf8")
    class ScaledWindow(app.App):
        def _set_initial_geometry(self):
            self.tk.call("tk", "scaling", float(sys.argv[1]))
            super()._set_initial_geometry()

    window = ScaledWindow() if len(sys.argv) > 1 else app.App()
    window.attributes("-alpha", 0)
    try:
        wait_for_result()
        assert calls == [("10000001", "first", 0)]
        combo = window.account_entry
        assert window.winfo_width() <= app.work_area()[2] and window.winfo_height() < app.work_area()[3]
        assert window.form_panel.winfo_reqheight() <= window.form_panel.winfo_height()
        assert window.banner_photo is not None
        bar = window.operator_combo
        for index in range(len(app.OPERATORS)):
            bar.current(index)
            corners = [item for item in bar.find_withtag("selected") if bar.type(item) == "image"]
            assert len(corners) == 4
            for i, item in enumerate(corners):
                img = bar.itemcget(item, "image")
                end = int(bar.tk.call("image", "width", img)) - 1
                x, y = (end if i % 2 else 0), (end if i >= 2 else 0)
                assert tuple(bar.tk.call(img, "get", x, y)) == (239, 243, 247)
                assert tuple(bar.tk.call(img, "get", end - x, end - y)) == (255, 255, 255)
        bar.current(0)
        print("PASS rounded selection corners for all four operators")
        assert b"10000001" not in app.CONFIG_PATH.read_bytes()
        assert b"first" not in app.CONFIG_PATH.read_bytes()
        with patch.object(app.webbrowser,"open",return_value=True) as browser:
            for event in ("<Motion>", "<Button-1>", "<ButtonRelease-1>"):
                window.banner.event_generate(event, x=window.brand_left + window.repo_x, y=window.repo_y)
            browser.assert_called_once_with("https://github.com/gethub-15/TUST-Campus-Network-Auto-Login----Android-and-Windows-")
            assert calls == [("10000001", "first", 0)]
        assert window.eye_button.winfo_ismapped()
        for shown in (True,False):
            window.eye_button._click()
            assert window.password_visible == shown and window._password() == "first"
        print("PASS repository target and password visibility")
        assert isinstance(window.account_history_button, app.DropArrowButton)
        assert window.account_history_button.winfo_width() >= 40
        assert window.wired_login_button.winfo_ismapped() and window.wifi_login_button.winfo_ismapped()
        assert window.wired_login_button.winfo_x() < window.wifi_login_button.winfo_x()
        combo.set_value("20000002")
        assert not window._password()
        wait_for_result()
        assert calls[-1] == ("20000002", "", 0)
        window.password_entry.set_value("sec")
        spin(1150)
        assert calls[-1] == ("20000002", "", 0)
        window.password_entry.set_value("second")
        window._password_complete()
        wait_for_result()
        assert calls[-1] == ("20000002", "second", 0)
        bar = window.operator_combo
        bar.event_generate("<Button-1>",x=bar.winfo_width()*3//8,y=8)
        wait_for_result()
        assert calls[-1] == ("20000002", "second", 1)
        saved, legacy = app.read_accounts(app.CONFIG_PATH)
        assert not legacy
        assert saved["current_account"] == "20000002" and saved["accounts"]["20000002"]["password"] == "second"
        assert tuple(window.account_order) == ("20000002", "10000001")
        def select(index):
            window.account_history_button._click()
            spin(30)
            assert window.account_history_expanded
            window.history_buttons[index][0].invoke()
            assert not window.account_history_expanded
        select(1)
        wait_for_result()
        assert calls[-1] == ("10000001", "first", 0)
        assert window.flow_msg_var.get() == usage
        operator(2)
        spin(160)
        assert window._active
        select(window.account_order.index("20000002"))
        wait_for_result()
        assert calls[-1] == ("20000002", "second", 1)
        assert window.flow_msg_var.get() == plan and window.detail_title.get() == "套餐信息："
        with patch.object(window.client, "refresh", return_value=("ok", plan, True)), patch.object(window, "show_notice"):
            window.refresh()
            wait_for_result()
        assert not window.wifi_login_button.enabled
        saved, legacy = app.read_accounts(app.CONFIG_PATH)
        assert not legacy
        assert saved["current_account"] == "20000002" and saved["accounts"]["20000002"]["operator"] == "中国联通"
        print("PASS dropdown, migration, typed ID, credential save without login, operator change and stale results")
        scaling = window.tk.call("tk", "scaling")
        heights = []
        for width in (window.px(476), window.px(738), window.px(920), window.px(476)):
            window.geometry(f"{width}x800")
            window._set_result("当前账号已连接：设备 IP 192.0.2.1", usage)
            spin(90)
            assert window._wide == (width >= window.px(766))
            bounds = window.banner.bbox(window.horizon)
            assert bounds and bounds[:2] == (0, 0)
            assert window.banner.winfo_width() <= bounds[2] < window.banner.winfo_width() + 4
            assert window.banner.winfo_width() == window.canvas.winfo_width()
            assert 0 <= bounds[1] < bounds[3] <= window.banner.winfo_height()
            small = check_rows(4)
            window._set_result("当前账号已连接：设备 IP 192.0.2.1", plan)
            spin(90)
            large = check_rows(8)
            assert large > small
            assert window.detail_grid.winfo_children()[0].cget("text") == "账　　号"
            heights.append(large)
        assert heights[0] == heights[-1] and heights[0] >= heights[2]
        print("PASS card height, wrap, alignment", scaling, heights)
        for width in (406, 762, 766, 872):
            window.geometry(f"{window.px(width)}x{window.px(430)}")
            spin(70)
            size = window.winfo_geometry()
            window._set_result("检测失败，" * 45, plan + ("\n超长信息："+"测试"*30)*40)
            spin(130)
            assert window.winfo_geometry() == size
            assert window.info_scroll.winfo_ismapped()
            assert window.status_panel.winfo_height() > window.info_view.winfo_height()
            assert window.form_panel.winfo_reqheight() <= window.form_panel.winfo_height()
            window.info_view.yview_moveto(1)
            spin(50)
            assert window.info_view.yview()[1] >= .999
            window._set_result(app.ONLINE_TEXT,plan)
            spin(80)
            assert window.info_view.yview()[0] == 0
            assert window.winfo_geometry() == size
        print("PASS compact and split layouts, bounded messages and scrolling to the last row")
        with patch.object(window.client, "login", return_value=("已联网", plan, True)) as connect:
            for button, mode in [(window.wired_login_button, "wired"), (window.wifi_login_button, "wifi")]:
                window._apply_connection_state(False)
                button._click()
                wait_for_result()
                connect.assert_called_with("20000002", "second", 1, mode)
                assert window.connected_mode == mode
        print("PASS both v1.1 buttons dispatch independently")
        window._close_and_save()
        window = app.App()
        window.attributes("-alpha", 0)
        wait_for_result()
        assert window._account() == "20000002" and window._password() == "second"
        assert window.operator_index() == 1 and window.account_order == ["20000002", "10000001"]
        print("PASS close, reopen and auto-detect with new default, previous ID retained")
        def descendants(parent):
            for child in parent.winfo_children():
                yield child
                yield from descendants(child)

        with patch.object(window, "_open_repository") as open_repository:
            window.geometry("620x700")
            spin(50)
            for msg, online in [("登录失败：AC认证失败", False), ("注销未成功，复查仍在线" + "。详细信息" * 55, True)]:
                window._finish(msg, plan, online, False)
                spin(1450)
                modal = window.grab_current()
                assert modal is not None and modal.winfo_ismapped()
                close, = [c for c in descendants(modal) if isinstance(c, app.RoundButton) and c.text == "关闭"]
                assert close.winfo_ismapped()
                assert close.winfo_rooty() + close.winfo_height() <= modal.winfo_rooty() + modal.winfo_height()
                modal.event_generate("<Button-1>", x=2, y=2)
                spin(30)
                assert modal.winfo_exists()
                close.event_generate("<Button-1>", x=10, y=10)
                spin(60)
                assert not modal.winfo_exists() and window.grab_current() is None
                assert window.logged_in == online
            window._finish("套餐已刷新：设备 IP 192.0.2.1", plan, True, False)
            spin(1250)
            assert window.grab_current() is None
            window._finish("未检测到本机登录", plan, False, True)
            assert window.grab_current() is None
            open_repository.assert_not_called()
        print("PASS failed login/logout remain until close, long notice, timed success and quiet detection")
        different = "当前10000001（校园网）已在线，切换账号请先点击注销按钮！"
        window._finish(different, plan, True, True)
        spin(120)
        assert window.status_msg_var.get() == different
        assert window.status_label.winfo_height() >= window.status_label.winfo_reqheight()
        assert window.logout_button.enabled and not window.wifi_login_button.enabled
        with patch.object(window.client, "refresh", return_value=(different, plan, True)) as refresh, \
                patch.object(window.client, "logout", return_value=("10000001已注销，请登录新账号！", "", False)) as logout, \
                patch.object(window.client, "login", return_value=(app.ONLINE_TEXT, plan, True)) as login, \
                patch.object(window, "show_notice") as popup:
            window.refresh_button._click()
            wait_for_result()
            refresh.assert_called_once_with("20000002", "second", 1, "auto")
            assert window.status_msg_var.get() == different and window.flow_msg_var.get() == plan
            popup.assert_not_called()
            window.logout_button._click()
            wait_for_result()
            logout.assert_called_once_with(mode="auto")
            assert window.status_msg_var.get() == "10000001已注销，请登录新账号！"
            assert window._account() == "20000002" and window._password() == "second"
            assert window.operator_index() == 1 and window.wifi_login_button.enabled
            window.wifi_login_button._click()
            wait_for_result()
            login.assert_called_once_with("20000002", "second", 1, "wifi")
            assert window.status_msg_var.get() == app.ONLINE_TEXT
        print("PASS v1.3 UI refresh, logout and relogin without replacing selected account")
        window.client.wifi.guard.last_warning = app.USS_LOCK_NOTICE
        window._finish("当前账号已连接", plan, True, True)
        spin(90)
        assert "自助服务账号已锁定" in window.status_msg_var.get()
        assert app.USS_LOCK_NOTICE in window.flow_msg_var.get()
        assert window.logout_button.enabled and window.logged_in
        assert window.status_panel.winfo_height() >= window.status_panel.winfo_reqheight()
        with patch.object(app.messagebox, "showwarning") as alert, patch.object(window, "show_notice") as popup:
            window._finish("已刷新", "", True, False)
            alert.assert_not_called()
            popup.assert_not_called()
        assert window.flow_msg_var.get() == app.USS_LOCK_NOTICE
        print("PASS lock notice only in status panel and portal logout")

        def delete_record(index, expected, confirm):
            if not window.account_history_expanded:
                window.account_history_button._click()
            spin(40)
            choose, delete = window.history_buttons[index]
            assert choose["text"] == expected and delete["text"] == "×"
            assert delete.winfo_ismapped() and delete.winfo_width() > 20
            assert choose.winfo_rootx() + choose.winfo_width() <= delete.winfo_rootx()
            assert delete.winfo_rootx() + delete.winfo_width() <= window.account_history_panel.winfo_rootx() + window.account_history_panel.winfo_width()
            with patch.object(app.messagebox, "askyesno", return_value=confirm) as ask:
                delete.event_generate("<Enter>")
                delete.event_generate("<ButtonPress-1>", x=7, y=7)
                delete.event_generate("<ButtonRelease-1>", x=7, y=7)
                ask.assert_called_once()
                assert expected in ask.call_args.args[1] and ask.call_args.kwargs["default"] == "no"
            assert window.account_history_expanded != confirm
            wait_for_result()

        before = app.CONFIG_PATH.read_bytes()
        n = len(calls)
        delete_record(1, "10000001", False)
        assert app.CONFIG_PATH.read_bytes() == before
        delete_record(1, "10000001", True)
        assert window.logged_in and window.logout_button.enabled
        assert window._account() == "20000002" and window._password() == "second"
        assert not any(s in app.CONFIG_PATH.read_text("utf8") for s in ("10000001", "first"))
        assert len(calls) == n
        window._close_and_save()
        window = app.App()
        window.attributes("-alpha", 0)
        wait_for_result()
        assert window.account_order == ["20000002"] and window._password() == "second"
        n = len(calls)
        delete_record(0, "20000002", True)
        assert not window._account() and not window._password() and not window.saved_accounts
        assert not app.CONFIG_PATH.exists() and len(calls) == n
        window.account_history_button._click()
        spin(30)
        assert not window.history_buttons and not hasattr(window, "delete_account_button")
        window._collapse_account_history()
        window._close_and_save()
        assert not app.CONFIG_PATH.exists()
        window = app.App()
        window.attributes("-alpha", 0)
        wait_for_result()
        assert not window.saved_accounts and not window._account() and calls[n:] == [("", "", 0)]
        print("PASS cancel, delete without switching, restart, delete final account, no re-login")
        window.account_entry.set_value("30000003")
        window.password_entry.set_value("third")
        window._save_config()
        window.save_var.set(False)
        window._save_config()
        assert not window.account_order and not app.CONFIG_PATH.exists()
        window.account_order = [str(40000000+i) for i in range(8)]
        window.saved_accounts = {key: {} for key in window.account_order}
        window.account_history_button._click()
        spin(60)
        assert window.history_scroll.winfo_ismapped()
        last = window.history_buttons[-1][1]
        last.event_generate("<FocusIn>")
        spin(40)
        assert window.history_view.yview()[1] >= 0.99
        assert last.winfo_rooty() + last.winfo_height() <= window.account_history_panel.winfo_rooty() + window.account_history_panel.winfo_height()
        print("PASS inline right-hand delete control, long list and scroll")
    finally:
        window.destroy()


class TestClient(app.CampusClient):
    def query_uss_flow(self, user, password):
        return '{"userName":"10000001","useFlow":10,"leftFlow":25}'


with patch.object(app, "get_route_ipv4", return_value="192.0.2.1"):
    client = TestClient()
    client.wifi.query_uss_flow = client.query_uss_flow
    client.wifi._internet_available = lambda ip: True
    client.wifi._portal_session = lambda fallback: ("10000001@unicom", "192.0.2.1")
    assert client.detect("10000001", "test", 0)[0] == "当前10000001（中国联通）已在线，切换账号请先点击注销按钮！"
    assert client.detect("10000001", "test", 1)[2]
    client.wifi._portal_session = lambda fallback: ("", "192.0.2.1")
    _, detail, connected = client.detect("10000001", "test", 0)
    assert "已用流量：10 MB" in detail and not connected
    client.wifi._portal_session = lambda ip: ("10000001@tust", ip)
    assert client.detect("10000001", "test", 0)[2]
    assert client.detect("10000001", "test", 1)[0] == "当前10000001（校园网）已在线，切换账号请先点击注销按钮！"
    print("PASS operator-specific detection, offline account details")
