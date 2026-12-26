package com.codex.campuslogin;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.util.Base64;

/** Receives the sanitized sample via stdin. Never needs a live gateway. */
public class UnicomReplay {
    private static String read(BufferedReader in) throws Exception {
        return new String(Base64.getDecoder().decode(in.readLine()), "UTF-8");
    }

    public static void main(String[] args) throws Exception {
        System.setOut(new java.io.PrintStream(System.out, true, "UTF-8"));
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, "UTF-8"));
        String dashboard = read(in);
        String portal = read(in);
        assert Unicom.locked(read(in));
        assert !Unicom.locked(dashboard);
        assert !Unicom.locked("登录失败");
        String account = "12345678";
        String ip = Unicom.portalIpv4(portal, "192.0.2.44");
        assert ip.equals("192.0.2.1");
        assert Unicom.portalIpv4("v4ip='999.2.1.1'", "local").equals("local");
        assert Unicom.portalIpv4("// v4ip='192.0.2.3'", "local").equals("local");
        assert Unicom.portalIpv4("v4ip='192.0.2.3';ss5='192.0.2.4';", "local").equals("192.0.2.4");
        assert Unicom.onlineAccount(portal).equals(account + "@unicom");
        String offline = "uid='';v4ip='192.0.2.1';";
        assert Unicom.onlineAccount(offline).isEmpty();
        assert Unicom.clientIpv4("wlanuserip=192.0.2.9", offline, "192.0.2.44").equals("192.0.2.9");
        assert Unicom.clientIpv4(null, "ss3='c0000201'", "192.0.2.44").equals(ip);
        assert Unicom.clientIpv4(null, "", "192.0.2.44").equals("192.0.2.44");
        ip = Unicom.clientIpv4(null, offline, "192.0.2.44");
        assert ip.equals("192.0.2.1");
        assert Unicom.student(",0," + account + "@unicom").equals(account);
        assert !Unicom.parse(dashboard).matches("87654321");
        assert !Unicom.parse(dashboard).display("87654321").contains("储值卡");
        assert Unicom.parse(dashboard.replace("正常", "冻结")).display(account).contains("状态：欠费");
        assert Unicom.parse(dashboard.replace("正常", "")).display(account).contains("状态：未知");
        assert Unicom.parse("").display(account).contains("状态：未知");
        class Check implements Unicom.Checks {
            int reads, probes, delays;
            String uid = account + "@unicom", address = "192.0.2.1";
            boolean accessible;
            int lag;
            public void waitForSession(int millis) { delays++; }
            public Unicom.Session readSession() {
                return new Unicom.Session(++reads <= lag ? "" : uid, address);
            }
            public boolean internetAvailable() { probes++; return accessible; }
        }
        Check missing = new Check();
        missing.lag = 3;
        assert Unicom.confirmSession(missing, account, ip).contains("未确认");
        assert missing.probes == 0 && missing.reads == 3;
        Check blocked = new Check();
        assert Unicom.confirmSession(blocked, account, ip).contains("外网检测未通过");
        assert blocked.probes == 3;
        Check delayed = new Check();
        delayed.lag = 2;
        delayed.accessible = true;
        assert Unicom.confirmSession(delayed, account, ip).isEmpty();
        assert delayed.probes == 1 && delayed.delays == 3;
        Check changed = new Check();
        changed.address = "192.0.2.2";
        assert Unicom.confirmSession(changed, account, ip).contains("地址已变化");
        assert changed.probes == 0;
        Check other = new Check();
        other.uid = account + "@tust";
        assert Unicom.confirmSession(other, account, ip).equals("当前12345678（校园网）已在线，切换账号请先点击注销按钮！");
        Unicom.Session live = new Unicom.Session(",0," + account + "@UNICOM", ip);
        assert live.matches(account, 1) && !live.matches(account, 0);
        assert live.notice(account, 1).equals("当前账号已在线！");
        assert live.notice("87654321", 0).equals("当前12345678（中国联通）已在线，切换账号请先点击注销按钮！");
        assert live.disconnectUrl().equals(Unicom.logoutUrl(ip));
        assert live.loggedOut().equals("12345678已注销，请登录新账号！");
        for (String suffix : new String[]{"", "@tust", "@cmcc", "@telecom"}) {
            Unicom.Session normal = new Unicom.Session(account + suffix, ip);
            assert normal.disconnectUrl().contains("callback=dr1002");
            assert normal.disconnectUrl().contains("wlan_user_ip=" + ip);
            assert !normal.matches(account, 1);
        }
        assert new Unicom.Session("", ip).notice(account, 1).equals("当前未登录，请点击联网按钮！");
        assert !new Unicom.Session(account + "@unknown", ip).canDisconnect();
        assert !new Unicom.Session(account + "@unicom", "").canDisconnect();
        assert Unicom.onlineAccount("{\"uid\":\"12345678@tust\"}").equals("12345678@tust");
        assert other.probes == 0;
        System.out.println(Unicom.loginUrl(ip, account + "@unicom", "a+b&%="));
        System.out.println(Unicom.unbindUrl(3221225985L, account));
        System.out.println(Unicom.logoutUrl(ip));
        System.out.println(Unicom.parse(dashboard).display(account));
    }
}
