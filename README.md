<a id="top"></a>

<div align="center">

<img src="docs/images/banner.png" width="100%" alt="XMU FIT 厦大体育预约助手，支持 Windows、macOS 桌面和本地网页" />

<br><br>

[![Windows](https://img.shields.io/badge/Windows-x64-6354D7?style=flat-square)](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)
[![macOS](https://img.shields.io/badge/macOS-Apple_Silicon-212338?style=flat-square)](backend/macos/README.md)
[![Desktop](https://img.shields.io/badge/Desktop-Tauri%202-212338?style=flat-square)](desktop/src-tauri)
[![UI](https://img.shields.io/badge/UI-React%2019-212338?style=flat-square)](desktop)
[![Python](https://img.shields.io/badge/Python-3.14-212338?style=flat-square)](requirements.txt)

**把今天和明天想去的场次，排进一张时间表。**

[![下载 Windows 版](https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD_Windows_%E7%89%88-x64-6354D7?style=for-the-badge)](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)
[![下载 Mac 版](https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD_Mac_%E7%89%88-Apple_Silicon-212338?style=for-the-badge)](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)

[全部版本与校验文件](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)　·　[Mac 安装说明](backend/macos/README.md)　·　[第一次使用](#第一次使用)　·　[看看界面](#界面预览)　·　[反馈问题](https://github.com/SakuraLoveForever/XMU-Fit/issues)　·　[加入交流群](#加入社区)　·　[English](#quick-start)

</div>

XMU Fit 是面向厦门大学翔安、思明校区的非官方个人项目。你可以在同一个窗口查看两天的免费场次，选好能参加的时间，按优先级尝试预约，并在「我的预约」里核对或取消订单。桌面窗口和本地网页共用一个后台。

> [!IMPORTANT]
> 仅供本人在学校允许的范围内使用。请先确认校方对自动化访问的规定。只选择能到场的时段，不能参加请及时取消。学校的资格、限额、开放时间及取消规则始终适用。软件不保证预约成功。

## 第一次使用

### 1　按系统选择安装包

打开 [最新发行版](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)，在 Assets 中选择与电脑匹配的文件，不要下载 Source code。下表以 v1.1.3 为例。

| 系统 | 安装包 | 如何启动 |
| --- | --- | --- |
| Windows 10 / 11 x64 | `XMU-Fit-v1.1.3-Windows-x64.zip` | 完整解压后双击 `Fitness.exe`，保留同目录的 `runtime/`。内置 Python，无需安装依赖或执行脚本。桌面窗口需要 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。 |
| macOS 15+，Apple Silicon | `XMU-Fit-v1.1.3-macOS-arm64.dmg` | 打开镜像，按 [Mac 安装说明](backend/macos/README.md) 将应用拖入「应用程序」，再启动 **XMU Fit**。 |

### 2　登录并选择场次

打开「系统设置 → 账号与系统」，使用企业微信扫码或在助手打开的学校认证窗口登录。认证成功后，助手会自动验证登录状态并刷新场次；如有需要仍可点击「验证登录」。在其他浏览器窗口登录不会同步凭据。

到「通知渠道」配置飞书或关闭不使用的渠道，再回预约大厅选择场馆。今天和明天各有一个「全选」按钮，再点「全不选」只清空该列。若之前两天共用时段，操作单列将切换为独立选择，另一列保持不变。

### 3　使用本地网页版（可选）

启动桌面应用后，在侧栏、Windows 托盘或 Mac 顶部 FIT 菜单中选择「打开网页版」。浏览器和桌面共用登录状态、设置和后台任务。关闭浏览器标签页不会停止预约。

> [!WARNING]
> **启动时自动开始预约默认开启。** 已保存会话和选择后，再次启动可能自动提交预约。只想查看场次时，请先在「系统设置」的后台运行选项中关闭并保存。要停止后台并退出应用，请选择「退出程序」，也可从托盘或菜单栏退出。

### 检查更新

在「系统设置 → 账号与系统」手动检查 GitHub 上的最新发行版。确认下载后由浏览器打开链接，不会静默安装。请等预约提交、测试订单取消等任务完成并彻底退出旧版，再解压到新目录或替换 Mac 应用。

**Windows 换目录后**，如果之前启用了「登录 Windows 后启动」，请从新目录启动应用，在「账号与系统」取消勾选并保存后台选项，再勾选并保存。这样下次登录才会打开新版。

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
- **预约测试模式** 每次启动默认关闭，适用于各运动的手动测试。在预约大厅勾选后，点击任一页面顶部的提醒可以返回设置。默认成功后 3 分钟自动取消，等待时间可设为 1–1440 分钟。开启测试期间自动计划暂停，请手动开始预约。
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

## 运行日志

所有运动项目共用一张日志表。通过「全部」「预约成功」「异常」切换记录，再按模块、业务状态或关键词筛选。点击事件查看脱敏原文，关闭自动滚动可停留在当前阅读位置。

HTTP 列表示网络请求结果。即使 HTTP 为 200，场次仍可能无余量，预约也可能被拒绝。请以业务状态列和官方订单为准。「耗时」表示当前操作用时，「间隔」表示同一场馆连续两轮自动查询的发起时间差。没有记录的数据用「—」表示。

批量同步订单时，正常的列表和详情请求合并为一条摘要，显示订单数、复用的历史订单数、实际查询详情的次数和总耗时。请求失败和限流仍单独记录。

## 订单、通知与隐私

**测试模式也会生成真实订单，受学校的取消期限和次数限制。** 请预留足够时间。首笔成功后本轮测试停止抢场，程序会核对这次新增的免费预约，到期后尝试取消。停止监控或关闭测试模式不会撤销已登记的取消任务。请保持电脑唤醒、程序运行和账号登录。退出期间无法按时取消，重启后需使用原账号继续核对。若无法唯一确认订单或学校没有确认取消，请及时在官方小程序查看和处理。

进入「我的预约」时，程序先显示当前账号上次完整查询保存的历史记录，再从学校读取订单列表。已结束、已取消和学校明确标记为「未核销」的历史订单只在首次读取或列表信息变化时补查详情。有效预约及其他待核对订单会实时检查。历史记录按账号加密保存在本机，重启程序也能复用。

在预约大厅设置「最近核对订单数」并点击「保存数量」，默认 5 笔，可设为 1 至 1000。同步「我的预约」和测试取消后，程序按学校列表顺序核对近期详情。较早的历史订单优先显示缓存或列表信息。程序仍会读取所有列表页，额外检查有效预约、待核对订单和取消目标，因此实际请求数可能超过设置值。

测试预约取消后，程序会核对本次提交、官方取消结果和可能冲突的订单。遇到其他需要解除防重的记录或无法识别的待确认提交，手动刷新可能需要核对完整历史。缓存不能用于解除防重。

自动监控、提交或计划预检期间，「我的预约」优先显示已有记录和本地回执，暂停后台补查。已发出的请求可以收尾，过期的显示结果不会用于解除防重。预约流程自身仍会核对登录状态和官方订单。

| 你看到的状态 | 建议操作 |
| --- | --- |
| 预约成功，待官方同步 | 先看本地回执，等待官方记录返回。自动同步当前预约时会保留已显示的历史 |
| 结果待核对 | 先刷新官方订单，不要重复提交。程序会保留对应的防重记录 |
| 可取消的免费订单 | 在「我的预约」点取消并仔细核对日期、时段和场地。以校方确认结果为准 |
| 通知平台已接收 | 表示平台接受了请求，无法据此确认手机已收到或用户已读 |

飞书机器人、PushPlus 微信通知和 Windows 通知可单独开关。应用会连接学校服务，启用外部通知后还会向相应服务发送消息。验证码识别在本机完成。

Windows 使用 DPAPI 保护会话及通知密钥，Mac 使用系统钥匙串。Windows 的订单防重、统计、提醒和日志位于 `%LOCALAPPDATA%\Fitness`。本地网页版按需监听 `127.0.0.1` 随机端口，仅供可信个人电脑使用，请勿转发到公网。**提交 Issue 前请遮盖姓名、学号、二维码、订单号和凭据，不要上传数据目录或完整日志。**

<details>
<summary><strong>常见问题</strong></summary>

**为什么显示已登录，却看不到想要的场地？**

学校返回的目录取决于账号资格、校区和当前开放情况。仅启用计划时，可以切换场馆、修改每日限制和保存或加载快捷配置，无需暂停计划。计划执行时使用当时的场馆和预约设置。切换场馆后请检查所选时段。

**可以在手机上打开 GitHub 页面预约吗？**

仓库提供下载和源码。网页版由本机程序提供，默认只有运行程序的电脑可以访问。电脑休眠或关机时无法继续执行任务。

**为什么扫码失败或会话失效？**

请用官方入口确认账号状态及网络可用性，再重新扫码。学校接口可能变更。请勿将授权链接、会话或截图中的二维码发给他人。

</details>

## Quick start

Download the package for your computer from [Releases](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest). Both packages include Python. No setup script is needed.

- **Windows 10/11 x64:** Extract the entire ZIP, then run `Fitness.exe`. Keep `runtime/` next to it. The desktop window requires Microsoft Edge WebView2.
- **macOS 15+ on Apple Silicon:** Open the DMG and drag **XMU Fit.app** to Applications. The app is not notarized by Apple. Check the package checksum and follow your device’s security policy.

**Automatic booking on launch is enabled by default.** Disable it in settings before signing in if you only want to browse. Use the QR code or the school sign-in window opened by the app. Choose **打开网页版** in the sidebar for browser access. Closing the tab does not stop background tasks. Use **退出程序** to quit.

## 开发与验证

Windows 和 macOS 共用源码和根目录 `VERSION`。发布新版本时同时更新 `VERSION` 与 [更新日志](CHANGELOG.md)，不再自动递增补丁号。GitHub Actions 在两个平台分别构建和测试，均通过后才可发布。Pull Request 不发布。

| 平台 | 本机构建产物 | 分发文件（以 v1.1.3 为例） |
| --- | --- | --- |
| Windows x64 | `release/Windows/Fitness.exe` 和旁边的 `runtime/` | `release/packages/XMU-Fit-v1.1.3-Windows-x64.zip` |
| Apple Silicon | `release/macOS/Fitness.dmg` | `release/packages/XMU-Fit-v1.1.3-macOS-arm64.dmg` |

校验文件将扩展名替换为 `.sha256`，例如 `XMU-Fit-v1.1.3-Windows-x64.sha256`。构建记录见 [Desktop checks](https://github.com/SakuraLoveForever/XMU-Fit/actions)。

| 目录 | 内容 |
| --- | --- |
| [backend](backend/) | 共用的预约、订单、计划、通知和登录逻辑 |
| [backend/windows](backend/windows/) | Windows 托盘、启动项和本地网页入口 |
| [backend/macos](backend/macos/) | Mac 菜单栏、启动项和应用入口 |
| [scripts](scripts/) | Windows 和 macOS 的开发、构建脚本 |
| [desktop](desktop/) | 共用的 React 界面和 Tauri 外壳 |
| [tests](tests/) | 离线测试及运行入口 |
| [docs](docs/) | 界面预览、设计规范和通信协议 |

开发命令均在仓库根目录运行。**只使用发行版不需要以下步骤。**

### Windows 本地构建

桌面端使用 Tauri 2，React 负责界面，Python 控制器负责调度、查询、串行提交和订单核对。两个入口共用状态。源码包不含编译产物，构建需要 Python 3.14 x64、Node.js、Rust MSVC 工具链及 Windows C++ 构建工具。详见 [构建说明](desktop/README.md)、[桥接协议](docs/bridge_contract.md) 和 [设计系统](docs/DESIGN_SYSTEM.md)。

```powershell
.\scripts\windows\setup.ps1
.\scripts\windows\build.ps1
.\.venv\Scripts\python.exe -B -X utf8 tests/run.py -v
.\.venv\Scripts\python.exe -B -X utf8 desktop\verify.py local
```

网页版隐藏检查单独使用 Playwright 和本机 Edge，仅开发验证时需要。

```powershell
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe -B -X utf8 desktop\verify_web.py
```

公开测试不包含历史版本回放和依赖真实验证码图片的私有样本测试。离线检查覆盖选择、调度、防重、停止和界面状态，不能代表每个场馆的线上下单能力。

### macOS 本地构建

在 Apple Silicon Mac 上按 [开发环境说明](backend/macos/README.md) 准备依赖，再运行：

```sh
bash scripts/macos/build.sh
```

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

## 加入社区

<div align="center">

<a href="docs/images/qq-group.png"><img src="docs/images/community-banner.png" width="100%" alt="加入 XMU Fit 交流群，交流使用体验、反馈问题和提出建议。点击查看高清入群二维码。" /></a>

**QQ 群号：`1138337214`**

用 QQ 扫码，或复制群号搜索入群。手机上可点击横幅查看高清二维码。

[反馈问题](https://github.com/SakuraLoveForever/XMU-Fit/issues)　·　[下载最新版](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)　·　[返回顶部 ↑](#top)

</div>

---

<div align="center">

**XMU FIT**

让预约更简单，让运动成为日常。

*Made with ♥ for XMUers.*

</div>
