<a id="top"></a>

<div align="center">

<img src="docs/images/banner.png" width="100%" alt="XMU FIT — 厦门大学体育场馆预约驾驶舱" />

<br /><br />

[![Release](https://img.shields.io/github/v/release/SakuraLoveForever/XMU-Fit?style=flat-square&color=6C4EF2&label=Release)](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)
[![Windows](https://img.shields.io/badge/Windows-10%2F11_x64-1E1B3A?style=flat-square&logo=windows11&logoColor=A980FF)](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)
[![macOS](https://img.shields.io/badge/macOS-Apple_Silicon-1E1B3A?style=flat-square&logo=apple&logoColor=D6C8FF)](backend/macos/README.md)
[![Tauri](https://img.shields.io/badge/Tauri_2_+_React_19-1E1B3A?style=flat-square&logo=tauri&logoColor=5DF2B8)](desktop)
[![Python](https://img.shields.io/badge/Python-3.14-1E1B3A?style=flat-square&logo=python&logoColor=FFC47D)](requirements.txt)
[![Stars](https://img.shields.io/github/stars/SakuraLoveForever/XMU-Fit?style=flat-square&color=6C4EF2&label=Stars)](https://github.com/SakuraLoveForever/XMU-Fit/stargazers)

<h3>把今明两日想去的场馆与时段，交由本地驾驶舱静默护航。</h3>
<sub>面向厦门大学翔安、思明校区的桌面端体育场馆预约助手 · 桌面应用与本地网页共用同一后台引擎</sub>

<br /><br />

[![在线交互体验](https://img.shields.io/badge/%E5%9C%A8%E7%BA%BF%E4%BA%A4%E4%BA%92%E4%BD%93%E9%AA%8C-%E5%85%8D%E8%B4%A6%E5%8F%B7_Live_Demo-10B981?style=for-the-badge&logo=sparkles&logoColor=white)](https://sakuraloveforever.github.io/XMU-Fit/)
&nbsp;
[![下载 Windows 版](https://img.shields.io/badge/%E7%AB%8B%E5%8D%B3%E4%B8%8B%E8%BD%BD-Windows_x64-6C4EF2?style=for-the-badge&logo=windows11&logoColor=white)](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)
&nbsp;
[![查看全部发行版](https://img.shields.io/badge/%E5%85%A8%E9%83%A8%E7%89%88%E6%9C%AC-Releases_%26_SHA256-1E1B3A?style=for-the-badge&logo=github&logoColor=D6C8FF)](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest)

<br />

[在线体验](https://sakuraloveforever.github.io/XMU-Fit/) · [核心特性](#核心特性) · [快速开始](#快速开始) · [界面一览](#界面一览) · [系统架构](#系统架构) · [本地开发](#本地开发) · [加入交流群](#社区与反馈) · [English](#quick-start-en)

</div>

> [!IMPORTANT]
> 本项目为非官方个人开源工具，仅供本人在校方允许的范围内自用。请仅预约能按时到场的时段，临时无法前往请及时取消；校方的资格、限额、放号时间与违约规则始终适用，软件不保证预约成功率。

---

## 核心特性

<table>
  <tr>
    <td width="33%" valign="top">
      <strong>🏟️ 四项运动双日驾驶舱</strong><br /><br />
      覆盖健身房、羽毛球（按时段 / 固定场地）、乒乓球与网球；支持拖拽连选、自定义优先级排序与每日一场防重锁定。
    </td>
    <td width="33%" valign="top">
      <strong>⚡ 光纤多任务与周计划</strong><br /><br />
      多任务队列默认每日自动滚动预约次日入场，支持主任务串行抢场、备用场馆自动兜底、周循环计划与特殊日期例外。
    </td>
    <td width="33%" valign="top">
      <strong>🎯 极速核对与本地 OCR</strong><br /><br />
      开抢前 60s 自动预检、本地 ONNX 验证码识别、瞬时抢场重试与靶向订单解锁，避免无效查单阻塞黄金放号窗口。
    </td>
  </tr>
  <tr>
    <td width="33%" valign="top">
      <strong>✨ 无边框悬浮动效与托盘</strong><br /><br />
      系统级纯透明悬浮冷启动与托盘棱镜唤醒动画，支持关闭收至托盘、开机自启、防休眠以及局域网本机共享网页版。
    </td>
    <td width="33%" valign="top">
      <strong>📊 订单回执与余量热力图</strong><br /><br />
      有效预约实时核对与一键取消、历史缓存加密复用、可视化余量热力图，以及带自动定时取消的预约测试模式。
    </td>
    <td width="33%" valign="top">
      <strong>🔒 本地加密与多端推送</strong><br /><br />
      凭据由 Windows DPAPI / macOS 钥匙串本机加密保护，支持飞书机器人、PushPlus 微信与系统通知独立开关，内置在线更新。
    </td>
  </tr>
</table>

---

## 快速开始

### 1. 下载对应平台发行版

前往 [Latest Release](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest) 下载 Assets 中的安装包（内置 Python 运行时，开箱即用，无需配置环境）：

| 平台 | 发行包（以 `v1.1.4` 为例） | 启动方式 |
| :--- | :--- | :--- |
| **Windows 10 / 11 x64** | `XMU-Fit-v1.1.4-Windows-x64.zip` | 完整解压后双击 `Fitness.exe`（保持同目录 `runtime/` 完整；需 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)） |
| **macOS 15+ Apple Silicon** | `XMU-Fit-v1.1.4-macOS-arm64.dmg` | 打开 DMG 拖入「应用程序」，详见 [macOS 安装说明](backend/macos/README.md) |

### 2. 三步启用

1. **扫码登录**：打开 `系统设置 → 账号与系统`，使用企业微信扫码或在内置认证窗口完成学校登录，后续启动自动静默校验凭据。
2. **选定场馆与时段**：在「预约大厅」勾选目标时段保存为常用模板，或直接拖进「多任务预约」队列自动滚动预约次日场次。
3. **静默常驻 / 网页访问**：可在托盘常驻运行，或点击侧栏「打开网页版」在浏览器中同步操控同一后台引擎。

> [!TIP]
> - **开机 / 启动自动预约默认开启**：若仅想浏览余量，请先在 `系统设置 → 账号与系统` 关闭「启动时自动开始预约」。
> - **双模式软件更新**：程序内支持 `在线检查并自动更新`（含 SHA-256 校验）以及一键直达 `GitHub 发布页` 手动下载。

---

## 界面一览

> [!TIP]
> **不想先下载安装？** 直接打开 **[✨ XMU Fit 在线交互体验（免账号 / 浏览器直达）](https://sakuraloveforever.github.io/XMU-Fit/)**，内置完整 React 19 真实界面与离线模拟引擎，可自由体验双日拖拽连选、模拟秒约、多任务队列、3D 全息通票、余量热力图与 `Ctrl+K` 指令面板（全程零登录、零网络请求）。

<div align="center">

[![双日预约大厅](docs/images/home.png)](docs/images/home.png)

<table>
  <tr>
    <td align="center" width="50%">
      <a href="docs/images/sports.png"><img src="docs/images/sports.png" alt="场馆目录与常用模板" /></a><br />
      <sub><strong>场馆目录与常用模板</strong></sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/images/queue.png"><img src="docs/images/queue.png" alt="光纤多任务预约队列" /></a><br />
      <sub><strong>光纤多任务队列（每日滚动预约次日 + 备用兜底）</strong></sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/images/plan.png"><img src="docs/images/plan.png" alt="周计划与例外日期" /></a><br />
      <sub><strong>周预约计划与未来七天时间轴</strong></sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/images/strategy.png"><img src="docs/images/strategy.png" alt="预约策略与时段排序" /></a><br />
      <sub><strong>时段优先级与预约测试模式</strong></sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/images/stats.png"><img src="docs/images/stats.png" alt="余量统计与热力图" /></a><br />
      <sub><strong>历史成功率与空位分布热力图</strong></sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/images/orders.png"><img src="docs/images/orders.png" alt="我的预约与官方核对" /></a><br />
      <sub><strong>3D 全息预约通票与一键取消</strong></sub>
    </td>
  </tr>
</table>

<sub>以上均为最新版本实机渲染截图（离线模拟数据），点击任意图片可放大查看高清原图。</sub>

</div>

---

## 系统架构

```mermaid
flowchart LR
  subgraph UI["前端交互层"]
    T["Tauri 2 桌面端<br/>React 19 · 透明悬浮动效"]
    W["本地共享网页版<br/>127.0.0.1 随机端口"]
  end

  subgraph Core["Python 本地调度核心"]
    C["统一控制器 · 状态同步"]
    Q["大厅监控 / 周计划 / 光纤多任务"]
    O["本地 ONNX OCR · 订单防重核对"]
    S["DPAPI / Keychain 加密存储"]
  end

  subgraph Ext["外部服务"]
    X["xdty.xmu.edu.cn"]
    N["飞书 / PushPlus / 系统通知"]
  end

  T & W <--> C
  C --> Q & O & S
  Q & O <--> X
  C --> N
```

---

## 进阶说明与常见问题

<details>
<summary><strong>📌 多任务队列、预约策略与测试模式</strong></summary>

- **大厅决定能约哪些，策略决定先试哪个**：勾选时段后可在「预约策略」拖动自定义优先级；「每天约到一场后停止」按运动项目独立生效。
- **光纤多任务队列**：从模板批量加入任务后，默认按北京时间 `06:59` 自动滚动预约次日入场；主任务串行尝试（5 分钟重试窗口），**备用节点**仅在同一入场日所有主任务均失败时触发兜底。
- **预约测试模式**：用于实测完整下单与取消链路——开启后每笔新成功免费预约会在指定分钟后自动取消（真实订单，受校方取消次数与时限约束；软件重启后开关自动复位，但已登记的取消倒计时继续执行）。

</details>

<details>
<summary><strong>🔐 隐私、安全与防重机制</strong></summary>

- **本地优先**：会话凭据由 Windows DPAPI / macOS 钥匙串加密保存；验证码识别全程在本机完成；本地网页版仅监听 `127.0.0.1`，切勿转发至公网。
- **数据目录**：Windows 日志、防重库与统计文件位于 `%LOCALAPPDATA%\Fitness`；提交 Issue 前请务必遮盖姓名、学号、二维码、订单号与会话凭据。
- **智能订单核对**：历史已结束/已取消订单按账号本地加密缓存复用；「我的预约」界面不展示入场核销码，如需核销或改签请以学校官方小程序为准。

</details>

<details>
<summary><strong>❓ 常见问题（FAQ）</strong></summary>

- **为什么看不到部分场地？** 场馆目录完全由校方接口根据当前账号身份、校区与开放状态动态返回。
- **为什么关掉浏览器标签页任务还在跑？** 网页版与桌面端共用同一后台进程；如需彻底停止所有任务，请点击侧栏或托盘菜单中的「退出程序」。
- **Windows 换目录后自启动仍打开旧版？** 程序启动时会自动刷新当前路径的开机自启注册表；如仍异常，在「账号与系统」取消勾选自启并保存后再重新勾选即可。

</details>

---

## 本地开发

<details>
<summary><strong>🛠️ 目录结构、构建与测试命令（仅源码开发者需要）</strong></summary>

| 目录 | 职责 |
| :--- | :--- |
| [desktop/](desktop/) | React 19 前端界面、透明悬浮启动页与 Tauri 2 Rust 外壳 |
| [backend/](backend/) | 预约引擎、多任务队列、订单核对、通知与平台托盘运行时 |
| [scripts/](scripts/) | Windows / macOS 一键环境初始化与打包脚本 |
| [tests/](tests/) | 离线单元测试套件与 WebView2 / Playwright 自动化验收 |
| [docs/](docs/) | [设计系统](docs/DESIGN_SYSTEM.md) · [桥接协议](docs/bridge_contract.md) · [桌面构建说明](desktop/README.md) |

**Windows 10 / 11 x64**（需 Python 3.14、Node.js、Rust MSVC 工具链）：

```powershell
.\scripts\windows\setup.ps1
.\scripts\windows\build.ps1
.\.venv\Scripts\python.exe -B -X utf8 tests/run.py -v
.\.venv\Scripts\python.exe -B -X utf8 desktop\verify.py local
```

**macOS Apple Silicon**（详见 [backend/macos/README.md](backend/macos/README.md)）：

```sh
bash scripts/macos/build.sh
```

</details>

<details>
<summary><a id="quick-start-en"></a><strong>🌐 Quick Start (English)</strong></summary>

Download the latest release package from [GitHub Releases](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest) (bundled Python runtime included):

- **Windows 10/11 x64**: Extract `XMU-Fit-v1.1.4-Windows-x64.zip` completely and run `Fitness.exe` (keep `runtime/` alongside it; Microsoft Edge WebView2 required).
- **macOS 15+ Apple Silicon**: Open `XMU-Fit-v1.1.4-macOS-arm64.dmg` and drag **XMU Fit.app** to Applications.

Sign in via WeCom QR code or the built-in school auth window. Auto-booking on launch is enabled by default — turn it off in **Settings → Account & System** if you only want to browse availability. Use **退出程序** (Quit) to stop background tasks completely.

</details>

---

## 社区与反馈

<div align="center">

<a href="docs/images/qq-group.png">
  <img src="docs/images/community-banner.png" width="100%" alt="加入 XMU Fit QQ 交流群（点击查看高清二维码）" />
</a>

**QQ 交流群：`1138337214`** · 点击横幅查看高清入群二维码

<br />

<a href="https://www.star-history.com/#SakuraLoveForever/XMU-Fit&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=SakuraLoveForever/XMU-Fit&type=date&legend=top-left&theme=dark" />
    <img alt="XMU Fit Star History" width="680" src="https://api.star-history.com/svg?repos=SakuraLoveForever/XMU-Fit&type=date&legend=top-left" />
  </picture>
</a>

</div>

---

## 致谢与声明

- 接口协议参考 [hechen-coder/XMU-Gym-reservation-script](https://github.com/hechen-coder/XMU-Gym-reservation-script/tree/5282ef3527da5546a815fe1f24f4494aedec4008)（[上游 MIT 声明](LICENSE.upstream)），本地验证码识别基于 [ddddocr](https://github.com/sml2h3/ddddocr)（[许可声明](LICENSE.ddddocr)）。
- 本项目与厦门大学及校方场馆管理部门无任何隶属关系；变更记录见 [CHANGELOG.md](CHANGELOG.md)。

<div align="center">

<br />

**XMU FIT** · 让预约更简单，让运动成为日常  
[反馈问题](https://github.com/SakuraLoveForever/XMU-Fit/issues) · [下载最新版](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest) · [返回顶部 ↑](#top)

</div>
