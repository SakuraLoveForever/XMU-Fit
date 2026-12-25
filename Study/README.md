# 学校验证后台自测工具

`verify_backend.py` 是独立于 Tk 界面的命令行验证驱动，覆盖：

- `--login --save-session`：拉取 CAS 二维码并轮询扫码，确认后写入与桌面端共用的加密会话。
- `--replay --overlay`：离线回放 `Study/clickword_live/live` 的 42 份点选样本，并输出标注图。
- `--live --trials N`：真实拉取行为验证挑战，本地识别后提交学校 `Captcha/check`，核验 `captchaVerification`。

示例（仓库根目录）：

```powershell
.\.venv\Scripts\python.exe -B -X utf8 Study\verify_backend.py --replay --overlay
.\.venv\Scripts\python.exe -B -X utf8 Study\verify_backend.py --live --trials 1
.\.venv\Scripts\python.exe -B -X utf8 Study\verify_backend.py --login --save-session
```

`clickword_live` 是本地真实样本目录，不纳入版本库；离线回放需要保留自己的样本。
