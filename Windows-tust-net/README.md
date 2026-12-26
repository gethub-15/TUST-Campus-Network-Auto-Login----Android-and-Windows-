# 天科校园网 Windows 一键登录

天津科技大学校园网 Windows 小工具，用于手动填写账号密码后进行联网、注销和流量刷新。

## v1.3

注销前重新确认本机在线账号和线路。登录及流量、套餐查询使用界面选中的账号。

## v1.2

联通无线登录时选择中国联通，点击 WiFi联网。网线联网使用原版流程。可从学号框右侧箭头切换已保存账号。

## Windows 界面与构建

窗口较宽时，连接设置和套餐或流量信息左右排列。缩窄窗口可切换到上下布局。信息过长时，使用滚轮或滚动条查看。已用占比按已用流量除以已用与剩余流量之和显示，缺少任一数值时隐藏。点击左上角的 GitHub 图标可访问[项目仓库](https://github.com/gethub-15/TUST-Campus-Network-Auto-Login----Android-and-Windows-)。

Windows 上安装带 Tk 的 Python 3.9 或更高版本和 PyInstaller，在本目录执行 `python -m PyInstaller Windows-tust-net.spec`，输出位于 `dist`。图形资源已随源码提供。如需重绘，可在 Windows PowerShell 中运行 `.\draw-assets.ps1`。GitHub 标志归 GitHub 所有，仅用于链接仓库。

## 隐私说明

- 打开exe文件，输入个人校园网账号、密码进行登录。
- 如果勾选“保存账号密码到本机”，配置会保存在当前 Windows 用户的 `%APPDATA%\\TustCampusLogin\\config.json`，可从学号右侧下拉列表切换。点击列表中学号右侧的“×”，核对学号后确认即可删除本机记录。取消勾选并点击“联网”会移除当前账号的本地记录。

勾选保存后，完整填写的账号可在自动检测、刷新、联网或确认退出时保存。当前账号的密码会写入本地配置，请勿分享配置文件。
