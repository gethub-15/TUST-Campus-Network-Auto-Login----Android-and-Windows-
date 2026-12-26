package com.codex.campuslogin;

import java.net.URLEncoder;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Portal 使用带域账号，USS 使用学号。避免历史账号重复添加后缀。 */
final class Unicom {
    private static final String PORTAL = "http://10.10.102.50:801/eportal/portal/";
    private static final String MAC = "000000000000";
    private static final Pattern ROW = Pattern.compile(
            "(?is)<label\\b[^>]*>([^<>]+)</label>\\s*(?:</div>\\s*)?<div\\b[^>]*>(.*?)</div>");
    private static final Pattern UID = Pattern.compile(
            "(?i)(?:\\buid\\s*=|\"uid\"\\s*:)\\s*['\"]([^'\"]*)['\"]");
    static final String[] LABELS = {"校园网", "中国联通", "中国移动", "中国电信"};
    static final String[] SUFFIXES = {"", "@unicom", "@cmcc", "@telecom"};
    static final String ONLINE = "当前账号已在线！";
    static final String OFFLINE = "当前未登录，请点击联网按钮！";
    static final String UNKNOWN = "未能确认本机在线账号或联网方式，请刷新后重试";

    static final String LOCK_NOTICE = "由于连续多次登录失败，您的账号已被系统锁定，请于半小时后再次尝试操作或联系网管中心解除锁定！";

    static boolean locked(String page) {
        String text = page.replaceAll("\\s+", "");
        return (text.contains("半小时") || text.contains("30分钟"))
                && Pattern.compile("(?:账号|账户)(?:已被系统|已被|已)锁定").matcher(text).find();
    }

    static String student(String account) {
        return account.trim().replaceFirst("^,0,", "").replaceFirst("(?i)@unicom$", "");
    }

    static String onlineAccount(String page) {
        Matcher match = UID.matcher(page);
        return match.find() ? match.group(1).trim() : "";
    }

    // Follow the gateway's own term.ip order. Never use an arbitrary USS device IP.
    static String portalIpv4(String page, String fallback) {
        String script = page.replaceAll("(?m)//[^\\r\\n]*", "");
        for (String key : new String[]{"v46ip", "ss5", "v4ip"}) {
            Matcher match = Pattern.compile("\\b" + key + "\\s*=\\s*['\"]([0-9.]+)['\"]").matcher(script);
            if (!match.find()) continue;
            String ip = match.group(1);
            String[] parts = ip.split("\\.", -1);
            boolean valid = parts.length == 4 && !"0.0.0.0".equals(ip) && !"255.255.255.255".equals(ip);
            for (String part : parts) {
                if (!part.matches("0|[1-9][0-9]{0,2}") || Integer.parseInt(part) > 255) {
                    valid = false;
                    break;
                }
            }
            if (valid) return ip;
        }
        Matcher hex = Pattern.compile("\\bss3\\s*=\\s*['\"]([0-9a-fA-F]{8})['\"]").matcher(script);
        if (hex.find()) {
            long raw = Long.parseLong(hex.group(1), 16);
            if (raw != 0 && raw != 0xffffffffL) {
                return (raw >> 24) + "." + ((raw >> 16) & 255) + "." + ((raw >> 8) & 255) + "." + (raw & 255);
            }
        }
        return fallback;
    }

    static String clientIpv4(String query, String page, String localIp) {
        if (query != null) {
            for (String key : new String[]{"ip","wlanuserip","userip","user-ip","client_ip","UserIP","uip","station_ip"}) {
                Matcher m = Pattern.compile("(?:^|&)" + key + "=([0-9.]+)(?:&|$)").matcher(query);
                if (m.find()) {
                    String ip = portalIpv4("v4ip='" + m.group(1) + "'", "");
                    if (!ip.isEmpty()) return ip;
                }
            }
        }
        return portalIpv4(page, localIp);
    }

    static final class Session {
        final String uid, ip, account;
        final int operator;

        Session(String uid, String ip) {
            this.uid = uid.trim().replaceFirst("^,0,", "");
            this.ip = ip;
            int at = this.uid.indexOf('@');
            account = at < 0 ? this.uid : this.uid.substring(0, at);
            String suffix = at < 0 ? "" : this.uid.substring(at);
            int index = -1;
            if (account.matches("[A-Za-z0-9_.-]+")) {
                if ("@tust".equalsIgnoreCase(suffix)) index = 0;
                for (int i = 0; i < SUFFIXES.length; i++) {
                    if (SUFFIXES[i].equalsIgnoreCase(suffix)) index = i;
                }
            }
            operator = index;
        }

        boolean matches(String selected, int line) {
            return operator >= 0 && operator == line && account.equals(studentNumber(selected));
        }

        boolean matches(String selected) {
            return matches(selected, 1);
        }

        boolean canDisconnect() {
            return operator >= 0 && !ip.isEmpty();
        }

        String notice(String selected, int line) {
            if (uid.isEmpty()) return ip.isEmpty() ? UNKNOWN : OFFLINE;
            if (operator < 0) return UNKNOWN;
            if (matches(selected, line)) return ONLINE;
            return "当前" + account + "（" + LABELS[operator] + "）已在线，切换账号请先点击注销按钮！";
        }

        String loggedOut() {
            return account + "已注销，请登录新账号！";
        }

        String disconnectUrl() throws Exception {
            if (!canDisconnect()) throw new IllegalStateException(UNKNOWN);
            if (operator == 1) return logoutUrl(ip);
            // Campus, CMCC and Telecom use the original non-Unicom portal logout.
            return PORTAL + "logout?callback=dr1002&login_method=1&user_account=drcom&user_password=123"
                    + "&wlan_user_ip=" + URLEncoder.encode(ip, "UTF-8")
                    + "&wlan_user_ipv6=&wlan_vlan_id=0&wlan_user_mac=000000000000"
                    + "&wlan_ac_ip=10.10.102.49&wlan_ac_name=&jsVersion=4.1.3&v=1873&lang=zh";
        }
    }

    static String studentNumber(String input) {
        return input.trim().replaceFirst("^,0,", "").replaceFirst("(?i)@(unicom|cmcc|telecom|tust)$", "");
    }

    interface Checks {
        Session readSession();
        boolean internetAvailable();
        void waitForSession(int millis) throws InterruptedException;
    }

    static final String NO_INTERNET = "网关显示本机在线，外网检测未通过，可刷新或重试联网";

    // Empty only when a fresh portal session and the bound network both agree.
    static String confirmSession(Checks checks, String account, String target) throws InterruptedException {
        String status = "";
        for (int delay : new int[]{400, 700, 1100}) {
            checks.waitForSession(delay);
            Session after = checks.readSession();
            if (!after.uid.isEmpty() && !after.matches(account)) {
                return after.notice(account, 1);
            }
            if (!after.ip.isEmpty() && !target.equals(after.ip)) {
                return "网关地址已变化，请重新点击联网";
            }
            if (after.uid.isEmpty() || after.ip.isEmpty()) {
                status = "网关尚未确认本机在线，请稍后重试联网";
                continue;
            }
            if (checks.internetAvailable()) return "";
            status = NO_INTERNET;
        }
        return status;
    }

    static String loginUrl(String ip, String account, String password) throws Exception {
        return PORTAL + "login?callback=dr1009&login_method=1&user_account="
                + URLEncoder.encode(",0," + student(account) + "@unicom", "UTF-8")
                + "&user_password=" + URLEncoder.encode(password, "UTF-8")
                + "&wlan_user_ip=" + ip + "&wlan_user_ipv6=&wlan_user_mac=" + MAC
                + "&wlan_ac_ip=10.10.102.49&wlan_ac_name=&jsVersion=4.1.3"
                + "&terminal_type=1&lang=zh-cn&v=5662&lang=zh";
    }

    static String unbindUrl(long numericIp, String account) throws Exception {
        return PORTAL + "mac/unbind?callback=dr1002&user_account="
                + URLEncoder.encode(student(account) + "@unicom", "UTF-8")
                + "&wlan_user_mac=" + MAC + "&wlan_user_ip=" + numericIp
                + "&jsVersion=4.1.3&v=2056&lang=zh";
    }

    static String logoutUrl(String ip) {
        return PORTAL + "logout?callback=dr1003&login_method=1&user_account=drcom&user_password=123"
                + "&ac_logout=1&register_mode=1&wlan_user_ip=" + ip
                + "&wlan_user_ipv6=&wlan_vlan_id=1&wlan_user_mac=" + MAC
                + "&wlan_ac_ip=&wlan_ac_name=&jsVersion=4.1.3&v=8864&lang=zh";
    }

    private static String plain(String html) {
        return html.replaceAll("(?is)<small\\b[^>]*>.*?</small>|<[^>]*>", " ")
                .replaceAll("(?i)&nbsp;|&#160;", " ").replace("&amp;", "&")
                .replaceAll("[\\s\\u3000\\u00a0]+", " ").trim();
    }

    static final class Plan {
        String account = "", status = "", name = "", billing = "", period = "", expiry = "";

        boolean matches(String user) {
            return !account.isEmpty() && student(account).equals(student(user));
        }

        private static String value(String s) {
            return s.isEmpty() ? "未知" : s;
        }

        String display(String user) {
            if (!matches(user)) {
                return "账号：" + student(user) + "\n状态：未知（未获取到该账号的套餐信息）\n流量：不限量";
            }
            String state = status.isEmpty() ? "未知" : ("正常".equals(status) ? "正常" : "欠费");
            return "账号：" + account + "\n状态：" + state + "\n套餐：" + value(name)
                    + "\n流量：不限量\n计费方式：" + value(billing)
                    + "\n计费周期：" + value(period) + "\n到期日期：" + value(expiry);
        }
    }

    static Plan parse(String html) {
        Plan plan = new Plan();
        Matcher rows = ROW.matcher(html);
        while (rows.find()) {
            String key = plain(rows.group(1)).replaceAll("[ ：:]", "");
            String value = plain(rows.group(2));
            switch (key) {
                case "账号": plan.account = value; break;
                case "状态": plan.status = value; break;
                case "套餐": plan.name = value; break;
                case "计费方式": plan.billing = value; break;
                case "计费周期": plan.period = value; break;
                case "到期日期": plan.expiry = value; break;
            }
        }
        return plan;
    }
}
