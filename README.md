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

[在线体验](https://sakuraloveforever.github.io/XMU-Fit/) · [视频介绍](#视频介绍) · [核心特性](#核心特性) · [快速开始](#快速开始) · [界面一览](#界面一览) · [系统架构](#系统架构) · [本地开发](#本地开发) · [加入交流群](#加入交流群) · [English](#quick-start-en)

</div>

> [!IMPORTANT]
> 本项目为非官方个人工具，请仅在校方允许的范围内自用。软件可能按已有设置自动提交真实预约，不保证预约成功。违规或未到场可能产生违约记录及账号限制。使用前请阅读[《软件使用协议与免责声明》全文](#software-agreement)，核对账号、场馆、日期和时段。
>
> Windows `v1.1.28` 会先播放启动动画，再向尚未同意的用户展示协议。勾选同意后记录保存在本机，后续启动、软件升级或协议更新均无需再次勾选，`v1.1.27` 的有效记录继续沿用。确认前不会启动预约后台，拒绝会退出。全文可在「系统设置 → 使用协议」查看。

---

## 视频介绍

https://github.com/user-attachments/assets/fce3add4-5a06-440e-8f74-9d0c41ed2b73

[下载高清原片](docs/videos/xmu-fit.mp4?raw=true) · 1 分钟 · 1080p · MP4（约 23 MB）

想约明晚七点的羽毛球场？跟着视频选好校区和时段，设置自动预约，再到「我的预约」确认场地和时间。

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
      多任务队列分阶段检查登录、订单和首选场馆。预检失败可提前提醒，验证码由本地 ONNX 模型识别。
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
      凭据由 Windows DPAPI / macOS 钥匙串本机加密保护，飞书、PushPlus、系统通知、邮件和 Server 酱均可单独开关。
    </td>
  </tr>
</table>

---

## 快速开始

### 1. 下载对应平台发行版

Windows 前往 [Latest Release](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest) 下载，macOS 请前往 [v1.1.27 发布页](https://github.com/SakuraLoveForever/XMU-Fit/releases/tag/v1.1.27)。安装包内置 Python 运行时，无需另配环境。

| 平台 | 发行包 | 启动方式 |
| :--- | :--- | :--- |
| **Windows 10 / 11 x64** | `XMU-Fit-v1.1.28-Windows-x64.zip` | 完整解压后双击 `Fitness.exe`（保持同目录 `runtime/` 完整；需 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)） |
| **macOS 15+ Apple Silicon（arm64）** | [v1.1.27 · `XMU-Fit-v1.1.27-macOS-arm64.dmg`](https://github.com/SakuraLoveForever/XMU-Fit/releases/tag/v1.1.27) | 打开 DMG 拖入「应用程序」，使用临时签名、未经 Apple 公证，详见 [macOS 安装说明](backend/macos/README.md) |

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

<br />

<p><strong>测试说明：以下两张截图中的预约仅用于功能测试，预约成功并截图后，均已手动取消。</strong></p>

<a href="docs/images/queue-success.jpg"><img src="docs/images/queue-success.jpg" alt="多任务队列实测预约成功" /></a><br />
<sub><strong>实机抢场成功回执（多任务队列依次命中翔安校区羽毛球场与健身房）</strong></sub>

<br />

<a href="docs/images/orders-success.png"><img src="docs/images/orders-success.png" alt="翔安校区爱秋体育馆羽毛球 10 号场地，12 月 27 日 16:00–17:00 和 28 日 19:00–20:00 均显示有效入场" /></a><br />
<sub><strong>连续两天预约成功（翔安校区爱秋体育馆羽毛球 10 号场地，12 月 27 日和 28 日均显示有效入场）</strong></sub>

<br />

<sub>最后两张为真实预约成功记录，其余模块截图使用离线模拟数据。点击任意图片可放大查看原图。</sub>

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
    N["飞书 / PushPlus / 系统通知 / 邮件 / Server 酱"]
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
- **多任务队列**按你保存的北京时间执行。若场馆在 `07:00` 开放，任务时间填 `07:00`，提前启动队列即可。系统会在开场前约 5 分钟检查登录，提前约 2 分钟合并核对同一入场日的预约记录，最后约 30 秒准备首选场馆。临近开场才启动时，会先补足必要核对。升级不会改动已有任务。
- **主任务和备用节点**在同一级别首次按队列顺序尝试，未尝试的任务优先，随后选择最早应重试的任务，同一重试时刻按原顺序执行。所有任务继续串行执行，每项最多重试 5 分钟。想同时预约羽毛球和健身房，请都设为主任务。备用节点仅在同一入场日所有主任务均失败后启用。遇到提交结果未知时暂停，先到「我的预约」核对。
- **选中场次后的优先重试**仅用于自动队列。场馆激活读取超时后，队列会在切换项目前为该场次再尝试一次激活，第二次读取最多等待 5 秒。任务仍按原窗口执行。该重试不会重新发送预约提交请求。
- **自动提交前检查**在同一场次、同一会话的校方预校验及取码结果仍有效时，自动模式直接提交，不再因取码耗时超过 5 秒而重复查询场次。本地防重复预约检查和手动提交的场次复查仍保留。
- **满场换选**仅在校方明确告知场次已满或被占用后，重新查询并按任务优先级尝试允许的其他场地或时段。固定场地模式仍只选指定场地。未开放、服务繁忙和限流时会等待。
- **多任务时段核对**按运动项目、场馆及预约模式隔离候选。编辑任务时可核对本馆时段。旧任务和自定义时间会保留，请检查提示并手动纠正。例如，选定 19:30–21:00 不会自动改约 20:00–21:00。实际查询时，若学校返回的场次足以确认全部目标与时段划分不符，任务会提示修改。数据不足时继续重试，部分目标有效时仍会按原规则选场。
- **今日预约时间线**是「运行日志」默认视图，从当天首条预约事件开始分页展示。可查看登录、订单和场馆预检、首次场次详情、后续变化、筛选、重试及结果。每个场地记录编号、剩余数量和状态。回看其他日期时可修改日期，取消「仅预约执行事件」可查看同一时间段的其他日志。旧版本未写入的详情无法补录。
- **查看执行耗时**可在「运行日志」的模块筛选中选择「耗时」，查看余量查询、选场、校验、识别、提交和本轮总耗时。首次查询显示相对任务计划时刻的偏差，重试显示首次查询时间及本轮准备耗时。没有查到合适场次的轮次不会有提交记录。
- **附近时段备选**可在多任务队列的羽毛球按时段任务中勾选「自动选取附近时段（任意场地）」，默认关闭。优先所选时段，无匹配时才尝试同馆当天前后各 1 个时段的任意免费场地，按任务的早场或晚场优先选择。相邻时段以学校返回的完整时段顺序为准，固定场地不限时段模式和其他项目不提供该选项。
- **实时和历史日志**点击「返回实时」可查看最近 500 条记录并自动跟随。点击「历史日志」可按日期、起止时间、模块和关键词查询本机保留的运行及轮转日志，每页 100 条，通过「上一页」「下一页」翻阅。选择一条可查看完整脱敏原文，小窗口会在该行下方展开详情。
- **预约测试模式**：用于实测完整下单与取消链路——开启后每笔新成功免费预约会在指定分钟后自动取消（真实订单，受校方取消次数与时限约束；软件重启后开关自动复位，但已登记的取消倒计时继续执行）。

</details>

<details>
<summary><strong>🔔 开抢前提醒、邮件和 Server 酱</strong></summary>

1. 打开「系统设置 → 通知渠道」，启用要接收提醒的渠道。
   - **邮件**可使用邮箱服务商提供的 SMTP 服务器、端口和授权码。按服务商要求选 SSL/TLS 或 STARTTLS，填写一个发件地址和一个收件地址。
   - **Server 酱**只需粘贴 [官方 SendKey](https://sct.ftqq.com/docs/getting-started/sendkey/)，支持以 `SCT` 开头的 Turbo 和以 `sctp` 开头的 Server 酱³。
2. 在「通知类型」的「预检失败」行勾选接收渠道，点击「保存设置」。飞书使用左侧单独的「开抢前预检失败」开关，点击「保存飞书」。预检失败可独立于普通异常提醒启用。
3. 测试按钮使用已保存的配置，确认后会发送真实测试消息。平台接收后仍需在收件端核实。需要入场提醒时，在「入场前提醒与待发通知」开启提醒并选择渠道、提前时间。

以 07:00 的多任务队列为例，提前启动后约 06:55 检查登录、06:58 核对订单、06:59:30 准备首选场馆。同一账号、入场日、计划时刻在每个渠道只提醒一次。暂停、停止或过了开场时间不会新增该次预检提醒。请保持程序运行。

</details>

<details>
<summary><strong>🔐 隐私、安全与防重机制</strong></summary>

- **本地优先**：会话凭据由 Windows DPAPI / macOS 钥匙串加密保存；验证码识别全程在本机完成；本地网页版仅监听 `127.0.0.1`，切勿转发至公网。
- **数据目录**：Windows 日志、防重库与统计文件位于 `%LOCALAPPDATA%\Fitness`；提交 Issue 前请务必遮盖姓名、学号、二维码、订单号与会话凭据。
- **智能订单核对**：历史已结束/已取消订单按账号本地加密缓存复用；「我的预约」的预约详情可查看有效场次的入场二维码，二维码仅保留在内存中，不写入缓存或日志。官方未提供二维码时可刷新记录或使用学校官方小程序，改签仍以官方小程序为准。

</details>

<a id="software-agreement"></a>

<details>
<summary><strong>软件使用协议与免责声明</strong></summary>

<!-- agreement-content:start -->
协议版本 1.0

XMU FIT 是非官方个人工具，与厦门大学及校方场馆管理部门无隶属关系。请仅在校方允许的范围内自用。点击同意后，软件可能按已有设置自动提交真实预约，不保证预约成功。请阅读以下全部条款，尤其是自动预约、违约风险和责任范围。

### 一、适用范围与使用规则

请使用本人有权使用的账号，并遵守法律法规、学校管理规定及场馆规则。不得将本工具用于商业用途（包括有偿代抢和倒卖名额），不得恶意占位、共享或盗用他人账号、绕过资格和次数限制，或干扰校方服务。学校对资格、放号、限额、支付、取消和违约的规定始终适用。第三方组件与参考代码仍遵循各自许可证，本说明不修改其许可。

### 二、自动预约与账号风险

同意后，启动自动预约、已启用的计划和待恢复任务可能按已保存的账号、场馆、日期与时段运行，并提交真实预约。请在使用前核对设置和账号资格，仅预约能按时到场的时段，无法前往时及时取消。违规使用、未到场或超出取消期限可能导致违约记录、预约资格受限或账号处理，具体后果以校方规则和处理结果为准。关闭浏览器标签页或收至托盘不等于停止任务，请使用停止或退出功能。

### 三、故障、结果与人工核验

校方接口变更、网络中断、设备休眠、会话过期、软件缺陷等可能造成预约失败、延迟、状态未知或取消失败。软件展示和通知可能存在延迟，不保证持续可用、结果准确或预约成功。请通过学校官方渠道核实最终订单、支付、取消和入场要求。提交中停止或退出可能需要等待已受理请求返回，遇到结果未知时先核实官方记录，避免重复操作。

### 四、账号信息与第三方服务

软件为完成登录和预约，会在本机处理会话、预约配置、订单、日志及统计信息，并向学校相关服务发送必要请求。请在可信设备上使用，保护系统账号、会话凭据、通知密钥和本地数据，不向公网转发本地网页版。启用飞书、PushPlus、邮件或 Server 酱等通知后，通知内容会按你的配置发送至相应服务，可能包含场馆、时段及预约状态，请先核对接收方及其隐私规则。分享截图、日志或反馈问题前，请遮盖姓名、学号、二维码、订单号、会话及密钥。

### 五、风险承担与责任范围

软件按现有功能提供，开发维护者不承诺特定预约成功率、不中断运行或适合你的具体用途。请结合自身情况决定是否使用，妥善保存必要记录并采取合理核验措施。因违规使用或未按规则操作产生的责任依法由相应责任方承担，其他损失也应依适用法律和实际过错确定。本协议不排除依法不得免除的责任，包括造成人身损害，以及因故意或重大过失造成对方财产损失的责任，也不限制用户依法享有的权利。

### 六、同意、查阅与停止使用

首次使用须主动勾选并点击同意后继续，拒绝将退出程序，同意前不启动预约后台。从 Windows v1.1.28 起，先播放启动动画，再向尚无有效同意记录的用户展示协议。同意记录保存在本机，之后启动、软件升级或协议更新均无需重复勾选，v1.1.27 的有效同意记录可继续使用。记录缺失、损坏或尚未同意时仍需确认。可随时在系统设置的使用协议页查阅全文。不愿继续使用时，请停止任务并退出程序。卸载或删除本地文件不会自动取消已生成的校方订单，需通过官方渠道核实并按规则处理。

<!-- agreement-content:end -->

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

Download the Windows package from [GitHub Releases](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest). The macOS package remains available on the [v1.1.27 release page](https://github.com/SakuraLoveForever/XMU-Fit/releases/tag/v1.1.27). Both packages include the Python runtime.

- **Windows 10/11 x64**: Extract `XMU-Fit-v1.1.28-Windows-x64.zip` completely and run `Fitness.exe` (keep `runtime/` alongside it; Microsoft Edge WebView2 required).
- **macOS 15+ Apple Silicon (arm64)**: Open `XMU-Fit-v1.1.27-macOS-arm64.dmg` and drag **XMU Fit.app** to Applications. The app uses an ad hoc signature and is not notarized by Apple. See the [Mac installation guide](backend/macos/README.md).

Sign in via WeCom QR code or the built-in school auth window. Auto-booking on launch is enabled by default — turn it off in **Settings → Account & System** if you only want to browse availability. Use **退出程序** (Quit) to stop background tasks completely.

</details>

---

## 加入交流群

<div align="center">

<a href="docs/images/qq-group.png">
  <img src="docs/images/community-banner.png" width="100%" alt="加入 XMU Fit QQ 交流群（群号 1126647015），点击查看高清入群二维码" />
</a>

**QQ 交流群：1126647015**

用 QQ 扫码，或搜索群号加入。点击横幅查看高清二维码。

</div>

---

## Star 趋势

<div align="center">

<a href="https://www.star-history.com/#SakuraLoveForever/XMU-Fit&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/SakuraLoveForever/XMU-Fit/star-history/star-history-dark.svg" />
    <img alt="XMU Fit Star History" width="680" src="https://raw.githubusercontent.com/SakuraLoveForever/XMU-Fit/star-history/star-history-light.svg" />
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
