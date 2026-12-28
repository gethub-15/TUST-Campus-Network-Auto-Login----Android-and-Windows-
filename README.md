# 天津科技大学校园网一键登录

**天科校网** 支持在手机、平板、电视和 Windows 电脑上登录或注销校园网，查看当前在线账号，查询流量和中国联通套餐。iPhone 和 iPad 还可以直接在主屏幕小组件上操作。

## 下载与安装

| 平台 | 下载 | 使用方式 |
| --- | --- | --- |
| Android 手机、Android TV、电视盒子 | [下载 APK · v1.4](https://github.com/gethub-15/TUST-Campus-Network-Auto-Login----Android-and-Windows-/releases/download/v1.4/Android-tust-net-v1.4.apk) | 安装后打开，支持触屏和电视遥控器 |
| Windows | [下载 EXE · v1.4](https://github.com/gethub-15/TUST-Campus-Network-Auto-Login----Android-and-Windows-/releases/download/v1.4/Windows-tust-net-v1.4.exe) | 直接运行，支持 Wi-Fi 和网线联网 |
| iPhone、iPad | [下载 TUST.scriptable · v1.0](https://github.com/gethub-15/TUST-Campus-Network-Auto-Login----Android-and-Windows-/raw/refs/heads/main/iOS-tust-net/TUST.scriptable) | 用 Scriptable 打开，按下方步骤添加桌面小组件 |

[查看 Android 和 Windows 历史版本](https://github.com/gethub-15/TUST-Campus-Network-Auto-Login----Android-and-Windows-/releases) · [查看 iOS 完整使用说明](./iOS-tust-net/README.md)

## 首次联网

### Android 手机与电视

连接校园 Wi-Fi，打开应用，填写学号和密码，选择联网方式后点 **联网**。

电视上用遥控器将焦点移到学号右侧的下拉箭头，按确定打开历史账号列表。用上下键选择账号，再按确定切换。按返回键可以取消。

### Windows

运行 EXE，填写学号和密码，按接入方式选择按钮。

- **WiFi联网** 适用于无线连接。使用联通校园网时，先选择 **中国联通**，再点 **WiFi联网**。
- **网线联网** 适用于有线连接。

### iOS / iPadOS 桌面小组件

在 App Store 安装 **Scriptable**，无需配置快捷指令。

1. 用 Scriptable 打开下载的 `TUST.scriptable`，点 **Add to My Scripts**，再点右下角的黑色三角形 **▶** 运行脚本。
2. 连接 `TUST` Wi-Fi。**如果弹出认证窗口，请点右上角 ×，选择「不连接互联网使用」，保持 Wi-Fi 连接。**
3. 回到「天科校网」，点 **＋ 添加账号**，填写学号和密码，选择联网方式。点 **保存**，再点 **联网**。选择中国联通时，学号后无需加 `@unicom`。
4. 长按主屏幕空白处，点 **编辑 → 添加小组件**，搜索 **Scriptable**，推荐选择小号。添加后长按卡片，点 **编辑小组件**。

| 设置项 | 选择内容 |
| --- | --- |
| Script（脚本） | `TUST` |
| When Interacting（交互方式） | Run Script（运行脚本） |
| Parameter（参数） | 留空 |

卡片底部从左到右依次为 **选择账号、刷新、联网或注销**。点中间的刷新图标可以重新检测在线账号，并查询所选账号的流量或套餐。点卡片空白处可打开主界面。

中国移动和中国电信在 iOS 端尚未测试。

## 多账号与流量查询

**查另一个账号的套餐，无需先注销。** 例如，账号 A 已在线，选择账号 B 后点刷新，就能查看 B 的信息。要改用 B 上网，再点 **注销** 断开 A，确认 A 已下线后，点 **联网** 登录 B。

- **校园网** 可查询已用流量和可用流量。主界面还可查看总流量、当前在线设备数等信息。
- **中国联通** 显示账号状态、套餐名称和不限量标记。
- **删除账号** 时，展开历史账号列表，点对应记录右侧的 **×** 并确认。此操作只清除本机记录和密码，不会注销网络。

> 自助服务锁定会影响查询。遇到锁定提示，请按校方提示处理，不要连续尝试。
>
> 多台设备共用同一路由器时，注销当前在线账号可能让其他设备一起断网。

## 更新记录

- **Android / Windows v1.4**　本地账号和密码加密保存，首次打开自动迁移旧记录。Windows 更新顶部图片和联网方式选中框。
- **iOS v1.0**　新增 Scriptable 桌面小组件，支持选择账号、联网、注销和刷新流量或套餐。
- **Android / Windows v1.3**　区分当前在线账号和界面所选账号，修正跨账号注销与查询逻辑。
- **Android / Windows v1.2**　新增本机账号删除和自助服务锁定提示，修复中国联通重新联网及 Android TV 遥控器切换账号的问题。

## 隐私与反馈

首次使用时请自行填写学号和密码。学校认证和自助查询接口使用明文 HTTP，请仅在可信网络上使用。

- **Android** 使用 AES-256-GCM 加密保存登录信息，密钥由 Android Keystore 管理。升级时请直接覆盖安装。
- **Windows** 勾选「保存账号密码到本机」后，配置保存在 `%APPDATA%\TustCampusLogin\config.json`。v1.4 使用当前 Windows 用户的 DPAPI 加密。请退出旧版后用同一用户运行新版。
- **iOS / iPadOS** 将密码保存在 Scriptable 钥匙串中。小组件会显示完整学号，分享截图前请遮挡。

Android 和 Windows 检测联通网络连通性时会访问 `www.msftconnecttest.com`，该请求不携带学号或密码。

如遇问题，请到 [GitHub Issues](https://github.com/gethub-15/TUST-Campus-Network-Auto-Login----Android-and-Windows-/issues) 提交设备类型、系统版本、联网方式和报错内容。请勿上传个人账号、密码、配置文件、原始 HAR 抓包、Cookie、令牌或签名密钥。

## 声明

本软件由 Codex 编写。作者为天津科技大学机械工程学院的鼟小二。
