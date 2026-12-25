r"""学校预约验证方式的后台自动化 CLI（无界面）。

覆盖两层「学校验证」：
  1. 登录验证（CAS 企业微信扫码 -> 场馆 PHPSESSID），支持无界面扫码。
  2. 预约验证（AJ-Captcha 点选文字 / 滑块 -> captchaVerification），本地识别后
     提交给学校 Captcha/check 校验。

用法（仓库根目录）：
  .venv\Scripts\python.exe -B -X utf8 Study\verify_backend.py --replay
  .venv\Scripts\python.exe -B -X utf8 Study\verify_backend.py --live
  .venv\Scripts\python.exe -B -X utf8 Study\verify_backend.py --live --trials 5
  .venv\Scripts\python.exe -B -X utf8 Study\verify_backend.py --login --save-session

退出码：0 成功；2 需要重新扫码；3 学校校验未通过；4 离线样本识别失败。
"""
from __future__ import annotations

import argparse
import base64
import json
import logging
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import auth  # noqa: E402
from cas_client import AuthenticationUnavailable, CasQrLoginClient  # noqa: E402
from captcha_solver import CaptchaSolver  # noqa: E402
from behavior_captcha import encrypt_payload, normalize_challenge  # noqa: E402
from xdty_booking.api.client import ApiClient  # noqa: E402
from xdty_booking.api.endpoints import XdtyApi  # noqa: E402

LIVE = ROOT / "Study" / "clickword_live" / "live"
OVERLAY = ROOT / "Study" / "clickword_live" / "overlay"
QR_PATH = ROOT / "Study" / "qr_login.png"


def redact(value, keep=8):
    if not isinstance(value, str):
        return value
    return value if len(value) <= keep else f"{value[:keep]}…({len(value)} chars)"


def build_payload(challenge, solution):
    kind = challenge.get("captchaType")
    if kind == "clickWord":
        points = solution.get("points") if isinstance(solution, dict) else solution
        words = challenge.get("wordList") or []
        if not isinstance(points, (list, tuple)) or len(points) != len(words):
            raise ValueError("识别点数与目标文字数量不一致")
        payload = []
        for point in points:
            x, y = int(round(float(point[0]))), int(round(float(point[1])))
            payload.append({"x": x, "y": y})
        return payload
    if kind == "blockPuzzle":
        x = int(round(float(solution.get("x") if isinstance(solution, dict) else solution)))
        return {"x": x, "y": 5}
    raise ValueError(f"不支持的验证码类型: {kind}")


def make_api(session):
    client = ApiClient()
    client.set_session_token(str(session["sid"]))
    return XdtyApi(client, str(session["uid"])), client


def renew_session(session):
    """用已保存的签名参数重放 checkLogin；失败返回 None（不修改磁盘凭据）。"""
    params = session.get("auth_params")
    if not isinstance(params, dict) or not params.get("token"):
        return None
    client = CasQrLoginClient()
    sid = client._do_check_login(dict(params))
    return sid or None


def login_flow(save_session=False, timeout=240):
    """无界面扫码：二维码写入 Study/qr_login.png，轮询到确认后换取会话。"""
    cas = CasQrLoginClient()
    _, raw = cas.init_qr_session()
    QR_PATH.parent.mkdir(parents=True, exist_ok=True)
    QR_PATH.write_bytes(raw)
    print(f"[login] 二维码已写入 {QR_PATH}")
    print("[login] 请用企业微信扫码并确认登录，等待中…")
    deadline = time.time() + timeout
    while time.time() < deadline:
        code, desc = cas.check_status()
        print(f"[login] {code} {desc}")
        if code == "1":
            result = cas.exchange_and_login()
            session = {
                "uid": result["auth_params"]["uid"],
                "sid": result["phpsessid"],
                "auth_params": result["auth_params"],
            }
            print(f"[login] 成功 uid={session['uid']} sid={redact(session['sid'])}")
            print(f"[login] 会话状态: {result['user_info'].get('status')}")
            if save_session:
                auth.save("session", session)
                print("[login] 已写入加密会话存储（与桌面端共用）")
            return session
        if code == "3":
            print("[login] 二维码已过期")
            return None
        time.sleep(2)
    print("[login] 等待超时")
    return None


def solve_challenge(solver, api, challenge, verbose=True):
    started = time.perf_counter()
    solution = solver.solve_behavior(challenge)
    solve_ms = (time.perf_counter() - started) * 1000
    payload = build_payload(challenge, solution)
    proof_json = encrypt_payload(payload, challenge.get("secretKey"))
    started = time.perf_counter()
    result = api.verify_behavior_captcha(challenge["captchaType"], challenge["challengeToken"], proof_json)
    verify_ms = (time.perf_counter() - started) * 1000
    ok = isinstance(result, dict) and result.get("status") == 1
    verification = ""
    if ok:
        data = result.get("data")
        verification = data.get("captchaVerification") if isinstance(data, dict) else ""
        ok = bool(verification)
    if verbose:
        print(
            f"[verify] type={challenge['captchaType']} words={challenge.get('wordList')} "
            f"points={payload} solve_ms={solve_ms:.0f} verify_ms={verify_ms:.0f} "
            f"status={result.get('status') if isinstance(result, dict) else '?'} "
            f"info={str(result.get('info', ''))[:60] if isinstance(result, dict) else ''}"
        )
    return {
        "ok": ok,
        "stage": "verify",
        "solve_ms": round(solve_ms),
        "verify_ms": round(verify_ms),
        "payload": payload,
        "verification": verification,
    }


def live_mode(solver, trials, delay, save_session=False, session=None):
    session = dict(session) if session is not None else (auth.load("session") or {})
    if not session.get("sid") or not session.get("uid"):
        print("[live] 本地没有会话，先执行 --login")
        return 2
    api, client = make_api(session)
    probe = api.my_subscribe(1)
    if not (isinstance(probe, dict) and probe.get("status") == 1):
        print(f"[live] 会话已失效: {str(probe.get('info', ''))[:60]}")
        sid = renew_session(session)
        if sid:
            client.set_session_token(sid)
            api.set_uid(str(session["uid"]))
            session["sid"] = sid
            probe = api.my_subscribe(1)
            if probe.get("status") == 1 and save_session:
                try:
                    auth.save("session", session)
                    print("[live] 已把续期会话写入加密存储")
                except Exception as error:
                    print(f"[live] 续期成功但保存会话失败: {type(error).__name__}")
            print(f"[live] 静默续期 {'成功' if probe.get('status') == 1 else '失败'}")
        if not (isinstance(probe, dict) and probe.get("status") == 1):
            print("[live] 需要重新扫码登录：--login --save-session")
            return 2
    results = []
    for index in range(trials):
        if index:
            time.sleep(delay)
        try:
            response = api.get_behavior_captcha()
            if isinstance(response, dict) and response.get("status") == -1:
                print("[live] 中途登录失效")
                return 2
            if not isinstance(response, dict) or response.get("status") != 1:
                print(f"[live] 获取挑战失败: {str(response.get('info', ''))[:80] if isinstance(response, dict) else response}")
                results.append({"ok": False, "stage": "challenge"})
                continue
            challenge = normalize_challenge(response)
            result = solve_challenge(solver, api, challenge)
            results.append(result)
        except Exception as error:
            print(f"[live] 第 {index + 1} 轮异常: {type(error).__name__}: {str(error)[:100]}")
            results.append({"ok": False, "stage": "exception", "error": type(error).__name__})
    success = sum(1 for item in results if item.get("ok"))
    print(f"[live] 完成 {success}/{len(results)} 轮，学校返回 captchaVerification 视为成功")
    return 0 if results and success == len(results) else 3


def replay_mode(solver, overlay=False):
    files = sorted(LIVE.glob("*.json"))
    if not files:
        print(f"[replay] 未找到样本: {LIVE}")
        return 4
    durations, failed = [], []
    if overlay:
        OVERLAY.mkdir(parents=True, exist_ok=True)
    for meta_file in files:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        image = LIVE / meta["file"]
        if not image.exists():
            continue
        challenge = {
            "captchaType": "clickWord",
            "wordList": meta["wordList"],
            "originalImageBase64": base64.b64encode(image.read_bytes()).decode("ascii"),
        }
        started = time.perf_counter()
        try:
            solution = solver.solve_behavior(challenge)
            points = solution.get("points") or []
            if len(points) != len(meta["wordList"]):
                raise ValueError("点数不匹配")
        except Exception as error:
            failed.append((meta["file"], f"{type(error).__name__}: {str(error)[:60]}"))
            continue
        durations.append((time.perf_counter() - started) * 1000)
        if overlay:
            from PIL import Image, ImageDraw
            im = Image.open(image).convert("RGB")
            draw = ImageDraw.Draw(im)
            for number, (x, y) in enumerate(points, 1):
                draw.ellipse([x - 8, y - 8, x + 8, y + 8], outline=(255, 0, 0), width=2)
                draw.text((x + 9, y - 7), str(number), fill=(255, 0, 0))
            im.save(OVERLAY / meta["file"])
    total = len(durations) + len(failed)
    print(f"[replay] 样本 {total}，识别成功 {len(durations)}，失败 {len(failed)}")
    if durations:
        print(f"[replay] 耗时 median={statistics.median(durations):.0f}ms max={max(durations):.0f}ms")
    for name, reason in failed:
        print(f"[replay] FAIL {name}: {reason}")
    return 0 if not failed else 4


def main():
    parser = argparse.ArgumentParser(description="学校验证方式后台自动化")
    parser.add_argument("--live", action="store_true", help="真实拉取挑战并提交学校校验")
    parser.add_argument("--replay", action="store_true", help="离线回放 Study 点选样本")
    parser.add_argument("--login", action="store_true", help="无界面扫码登录")
    parser.add_argument("--save-session", action="store_true", help="登录成功后写入加密会话")
    parser.add_argument("--trials", type=int, default=1, help="live 轮数")
    parser.add_argument("--delay", type=float, default=1.0, help="live 轮间隔秒")
    parser.add_argument("--overlay", action="store_true", help="replay 时输出标注图")
    parser.add_argument("--quiet", action="store_true", help="关闭诊断日志")
    args = parser.parse_args()
    if args.quiet:
        logging.disable(logging.CRITICAL)
    logged_in = None
    if args.login:
        logged_in = login_flow(args.save_session)
        if not logged_in:
            return 2
        if not args.live and not args.replay:
            return 0
    solver = CaptchaSolver()
    if args.replay:
        return replay_mode(solver, args.overlay)
    return live_mode(solver, max(1, args.trials), max(0.0, args.delay),
                     args.save_session, session=logged_in)


if __name__ == "__main__":
    sys.exit(main())
