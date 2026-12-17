# XMU Fit · Mac 测试版

适用于 Apple Silicon 和 macOS 15 及以上版本。安装包内置 Python、Tk 和本地验证码模型，不需要另装运行环境。

1. 在 [Releases](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest) 下载 [XMU-Fit-macOS-arm64.dmg](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest/download/XMU-Fit-macOS-arm64.dmg) 和 [XMU-Fit-macOS-arm64.sha256](https://github.com/SakuraLoveForever/XMU-Fit/releases/latest/download/XMU-Fit-macOS-arm64.sha256)，保存到同一目录。
2. 在下载目录执行 `shasum -a 256 -c XMU-Fit-macOS-arm64.sha256`，确认结果为 OK。
3. 退出旧版，打开 DMG，把 **XMU Fit.app** 和 **XMU Fit 网页版.app** 一起拖入「应用程序」，再弹出磁盘。请将两个应用保持在同一目录，保留主程序的原名。当前采用本地临时签名，未经 Apple Developer ID 签名或公证。系统可能阻止首次打开，请先确认来源和校验值，遵循本机安全策略。
4. 首次使用请在「账号与系统」检查「启动时自动开始预约」。只做体验时先关闭并保存，再扫码。会话与配置保存在钥匙串，本地记录在 `~/Library/Application Support/Fitness`。Windows 的加密会话无法在 Mac 上直接使用。

## 选择入口

- 双击 **XMU Fit** 打开桌面版。点击顶部 FIT 菜单中的「打开网页版」，可以同时使用浏览器。
- 双击 **XMU Fit 网页版** 启动主程序并打开默认浏览器。若主程序已在运行，会直接打开同一后台的页面。两个入口共用账号、设置和任务。
- 关掉标签页后任务仍会继续。再次双击网页版即可重新打开。网页中的「退出程序」会同时退出主程序。网页地址仅限本机访问，重启后端时端口可能改变。扫码和确认对话框可能在浏览器外弹出。

开启「关闭窗口时收至菜单栏」后，从顶部 FIT 菜单或 Dock 恢复。退出前需要等已提交的请求返回。防休眠只在活动任务期间生效，合盖或强制睡眠后任务可能暂停。通知能否显示取决于系统设置。

## 构建与验证

在仓库根目录使用 Apple Silicon 原生终端、带 Tk 的 Python 3.13、Node 24、Rust 1.100.1 和 Xcode 命令行工具。

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install --only-binary=:all: -r backend/macos/requirements.txt
(cd desktop && npm ci && npm run build)
cargo +1.100.1 build --locked --release --manifest-path desktop/src-tauri/Cargo.toml
bash backend/macos/build.sh
```

产物位于 `desktop/dist-mac/`。脚本使用合成数据，验证后端、安装包签名与校验和、从磁盘映像复制出的应用、OCR 模型和三个尺寸的 WebKit 界面。CI 在临时 Mac 上额外读写并清理一条测试钥匙串记录。

线上验收需要在获准使用的 Mac 上扫码，验证重启后登录状态、校园网场次读取、通知显示、菜单栏恢复、登录启动和睡眠唤醒。自动测试不使用真实账号，不提交或取消订单。
