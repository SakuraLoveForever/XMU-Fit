<div align="center">

<img src="docs/images/banner.png" width="100%" alt="XMU FIT 厦大体育预约助手，支持 Windows、macOS 桌面和本地网页" />

<br><br>

[![Windows](https://img.shields.io/badge/Windows-x64-6354D7?style=flat-square)](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest/download/XMU-Fit-Windows-x64.zip)
[![macOS](https://img.shields.io/badge/macOS-Apple_Silicon-212338?style=flat-square)](backend/macos/README.md)
[![Desktop](https://img.shields.io/badge/Desktop-Tauri%202-212338?style=flat-square)](desktop/src-tauri)
[![UI](https://img.shields.io/badge/UI-React%2019-212338?style=flat-square)](desktop)
[![Python](https://img.shields.io/badge/Python-3.14-212338?style=flat-square)](requirements.txt)

**把今天和明天想去的场次，排进一张时间表。**

[![下载 Windows 版](https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD_Windows_%E7%89%88-x64-6354D7?style=for-the-badge)](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest/download/XMU-Fit-Windows-x64.zip)
[![下载 Mac 版](https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD_Mac_%E7%89%88-Apple_Silicon-212338?style=for-the-badge)](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest/download/XMU-Fit-macOS-arm64.dmg)

[全部版本与校验文件](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)　·　[Mac 安装说明](backend/macos/README.md)　·　[第一次使用](#第一次使用)　·　[看看界面](#界面预览)　·　[反馈问题](https://github.com/SakuraLoveForever/XMU-Fit/issues)

</div>

XMU Fit 是面向厦门大学翔安、思明校区的非官方个人项目。你可以在同一个窗口查看两天的免费场次，选好能参加的时间，按优先级尝试预约，并在「我的预约」里核对或取消订单。桌面窗口和本地网页共用一个后台。

> [!IMPORTANT]
> 仅供本人在学校允许的范围内使用。请先确认校方对自动化访问的规定。只选择能到场的时段，不能参加请及时取消。学校的资格、限额、开放时间及取消规则始终适用。软件不保证预约成功。

## 第一次使用

**Mac 用户**请把 DMG 中的 **XMU Fit** 和 **XMU Fit 网页版** 一起拖入「应用程序」。双击前者打开桌面窗口，双击后者打开默认浏览器。也可以从顶部 FIT 菜单选择「打开网页版」。详见 [Apple Silicon 安装与测试](backend/macos/README.md)。下面的解压和 Python 安装流程仅适用于 Windows。

### 1　下载并解压

在 [Releases](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest) 下载 **XMU-Fit-Windows-x64.zip**，解压到有写入权限的文件夹。例如 `D:\Apps\XMU-Fit`。请保留完整目录，单独复制 EXE 无法运行。

推荐使用 Windows 10 / 11 x64，安装 [Python 3.14 x64](https://www.python.org/downloads/windows/) 并确保终端可以运行 `python`。桌面窗口需要 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。

### 2　安装本机依赖

在解压后的项目目录打开 PowerShell，首次使用运行一次。

```powershell
python --version
.\setup.ps1
```

脚本会创建项目专用的 `.venv` 并安装 [Python 依赖](requirements.txt)。若本机策略不允许运行脚本，也可直接执行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3　任选一个入口

| 想怎么用 | 双击打开 | 关闭后 |
| --- | --- | --- |
| Windows 桌面 | `启动翔安健身房-新版.cmd` | 按设置退出或驻留托盘，两个校区都从这里进 |
| 本地浏览器 | `启动本地网页版.cmd` | 关掉标签页后，预约仍在后台运行 |

打开「系统设置 → 账号与系统」，本人完成学校扫码授权，再验证登录。到「通知渠道」配置飞书或关闭不使用的渠道，然后回预约大厅选择场馆。

> [!WARNING]
> **启动时自动开始预约默认开启。** 已保存会话和选择后，再次启动可能自动提交预约。只想查看场次时，请先在「系统设置 → Windows 后台运行」关闭并保存。要结束两个入口的后台，请使用「退出程序」或托盘的「退出」。

## 运动与场馆快捷配置

比如你周一 18:00 下课，想优先约 19:30 的健身房，18:00 也能去。先在大厅勾选这两个时段，再在「系统设置 → 预约策略」把 19:30 放在第一位。**大厅决定能约哪些时段，策略决定先试哪个。**

| 运动 | 可以怎么选 |
| --- | --- |
| 健身房 | 选校区和场馆，今天和明天可以各选不同的时间 |
| 羽毛球 | 默认固定时段、同馆任意场地。也可以固定一个场地，监控当天所有符合条件的时段 |
| 乒乓球 | 选球台后勾选时段 |
| 网球 | 选具体球场，按早晚或自定义优先级尝试 |

- **每日开始预约** 默认为北京时间 07:00。在预约首页修改时间并点「保存时间」。提前启动后，程序会在开始前约一分钟检查登录、核对官方订单并准备验证码模型。到点且检查通过后开始轮询。错过预检则先核对再查场次。跨午夜持续监控会在新的一天重新等待。一次和每周计划仍使用计划内的时间。
- **查询间隔** 控制一轮场次查询结束到下一轮的等待时间。登录、分页核对订单、验证码和提交前的场次复查会单独请求。日志里 `elapsed_ms` 是单次 HTTP 请求总耗时，`headers_ms` 是等到响应头的耗时，`after_headers_ms` 包括读取正文等后续处理。
- **每天约到一场后停止** 默认勾选，四个运动分别保存。今天成功只停今天，明天继续。取消勾选可能产生多笔订单，尤其要留意羽毛球「指定场地，任意时段」。
- **三个快捷配置位** 保存已应用的运动、场馆、预约范围、日期选择、时段和查询间隔。加载时按今天或明天重新计算日期，只刷新场次。每日开关跟随运动。
- **按计划运行** 支持一次定时和每周重复。点选星期、用日历指定例外日期，先预览未来七天再启用。按北京时间执行，电脑和程序需要保持运行。

## 界面预览

以下均为实际应用渲染的界面。账号、场次、订单和统计来自隔离示例，不能据此推断实时名额或预约成功率。点击图片可放大。

[![双日预约大厅](docs/images/home.png)](docs/images/home.png)

| 选择场馆与羽毛球模式 | 预约计划与日期例外 |
| :---: | :---: |
| [![运动与场馆](docs/images/sports.png)](docs/images/sports.png) | [![预约计划](docs/images/plan.png)](docs/images/plan.png) |
| **预约策略与时段顺序** | **统计与余量观察** |
| [![预约策略](docs/images/strategy.png)](docs/images/strategy.png) | [![统计示例](docs/images/stats.png)](docs/images/stats.png) |

[![核对有效预约和取消入口](docs/images/orders.png)](docs/images/orders.png)

## 订单、通知与隐私

进入「我的预约」时，程序先显示当前账号上次完整查询保存的历史记录，再从学校读取订单列表。已结束、已取消和学校明确标记为「未核销」的历史订单只在首次读取或列表信息变化时补查详情。有效预约及其他待核对订单会实时检查。历史记录按账号加密保存在本机，重启程序也能复用。

如需重新核对全部详情，点击「刷新官方记录」。用于展示的缓存不能解除预约防重。

| 你看到的状态 | 建议操作 |
| --- | --- |
| 预约成功，待官方同步 | 先看本地回执，等待官方记录返回。自动同步当前预约时会保留已显示的历史 |
| 结果待核对 | 先刷新官方订单，不要重复提交。程序会保留对应的防重记录 |
| 可取消的免费订单 | 在「我的预约」点取消并仔细核对日期、时段和场地。以校方确认结果为准 |
| 通知平台已接收 | 表示平台接受了请求，无法据此确认手机已收到或用户已读 |

飞书机器人、PushPlus 微信通知和 Windows 通知可单独开关。应用会连接学校服务，启用外部通知后还会向相应服务发送消息。验证码识别在本机完成。

会话及通知密钥由 Windows DPAPI 保护。订单防重、统计、提醒和日志位于 `%LOCALAPPDATA%\Fitness`。本地网页版按需监听 `127.0.0.1` 随机端口，仅供可信个人电脑使用，请勿转发到公网。**提交 Issue 前请遮盖姓名、学号、二维码、订单号和凭据，不要上传数据目录或完整日志。**

<details>
<summary><strong>常见问题</strong></summary>

**为什么显示已登录，却看不到想要的场地？**

学校返回的目录取决于账号资格、校区和当前开放情况。先刷新目录，切换场馆前停止任务并暂停已启用的计划。

**可以在手机上打开 GitHub 页面预约吗？**

仓库提供下载和源码。网页版由本机程序提供，默认只有运行程序的电脑可以访问。电脑休眠或关机时无法继续执行任务。

**为什么扫码失败或会话失效？**

请用官方入口确认账号状态及网络可用性，再重新扫码。学校接口可能变更。请勿将授权链接、会话或截图中的二维码发给他人。

</details>

## 开发与验证

Windows 和 macOS 共用一个主分支。每次推送到 `main`，GitHub Actions 会测试并打包两个平台，两端均通过后自动发布到 [Releases](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)。首个双平台版本为 `v1.1.0`，后续版本自动递增补丁号。Pull Request 只运行测试和打包。

每个 Release 提供 Windows ZIP、Mac DMG 和各自同名的 `.sha256` 校验文件。顶部下载按钮始终指向最新正式版本。构建产物也保存在 [Desktop checks](https://github.com/SakuraLoveForever/XMU-Fit/actions) 的 Artifacts 中，历史 Release 保留。

| 目录 | 内容 |
| --- | --- |
| [backend](backend/) | 共用的预约、订单、计划、通知和登录逻辑 |
| [backend/windows](backend/windows/) | Windows 托盘、启动项、本地网页入口和 PowerShell 构建脚本 |
| [backend/macos](backend/macos/) | Mac 菜单栏、启动项、应用入口和 DMG 构建脚本 |
| [desktop](desktop/) | 共用的 React 界面和 Tauri 外壳 |
| [tests](tests/) | 离线测试及运行入口 |
| [docs](docs/) | 界面预览、设计规范和通信协议 |

根目录的两个 Windows 启动脚本和桌面程序查找的 desktop_bridge.py 入口保留原路径。

### Windows 本地构建

桌面端使用 Tauri 2，React 负责界面，Python 控制器负责调度、查询、串行提交和订单核对。两个入口共用状态。源码包不含编译产物，构建需要 Node.js、Rust MSVC 工具链及 Windows C++ 构建工具。详见 [构建说明](desktop/README.md)、[桥接协议](docs/bridge_contract.md) 和 [设计系统](docs/DESIGN_SYSTEM.md)。

```powershell
.\setup.ps1
.\backend\windows\build-web.ps1
.\backend\windows\build.ps1
.\.venv\Scripts\python.exe -B -X utf8 tests/run.py -v
.\.venv\Scripts\python.exe -B -X utf8 desktop\verify.py local
```

网页版隐藏检查单独使用 Playwright 和本机 Edge，仅开发验证时需要。

```powershell
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe -B -X utf8 desktop\verify_web.py
```

公开测试不包含历史版本回放和依赖真实验证码图片的私有样本测试。离线检查覆盖选择、调度、防重、停止和界面状态，不能代表每个场馆的线上下单能力。

## 致谢与授权

本项目复用了 [hechen-coder 的 XMU-Gym-reservation-script](https://github.com/hechen-coder/XMU-Gym-reservation-script/tree/5282ef3527da5546a815fe1f24f4494aedec4008) 中的学校接口流程，使用 [ddddocr](https://github.com/sml2h3/ddddocr) 进行本地识别。保留 [上游 MIT 声明](LICENSE.upstream) 和 [ddddocr 许可声明](LICENSE.ddddocr)。各依赖遵循各自许可，以上声明适用于相应的上游代码和资源。

项目由个人维护，与厦门大学及其场馆管理方无隶属关系。使用中遇到问题，欢迎提供系统版本、复现步骤和脱敏后的错误提示。

## Star 趋势

<div align="center">
  <a href="https://github.com/SakuraLoveForever/XMU-Fit/stargazers">
    <img alt="XMU Fit 当前 GitHub Star 数" src="https://img.shields.io/github/stars/SakuraLoveForever/XMU-Fit?style=for-the-badge&amp;logo=github&amp;label=Stars&amp;color=6354D7">
  </a>
  <br><br>
  <a href="https://www.star-history.com/#SakuraLoveForever/XMU-Fit&amp;Date">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=SakuraLoveForever/XMU-Fit&amp;type=date&amp;legend=top-left&amp;theme=dark">
      <img alt="XMU Fit 的 GitHub Star 数量随时间的变化" width="720" src="https://api.star-history.com/svg?repos=SakuraLoveForever/XMU-Fit&amp;type=date&amp;legend=top-left">
    </picture>
  </a>
</div>
