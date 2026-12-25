"""AJ-Captcha 行为验证的协议辅助函数。

仅处理前端实际使用的 challenge 形状、坐标载荷和 AES 加密，不发起请求，
也不参与旧四位图形验证码流程。
"""
from __future__ import annotations

import base64
import json

MAX_TOKEN_LENGTH = 4096
MAX_IMAGE_BASE64_LENGTH = 2_000_000
MAX_WORDS = 12


def _required_text(data, name, limit):
    value = data.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"行为验证码缺少有效字段: {name}")
    return value


def normalize_challenge(response):
    """校验 Captcha/get 的响应并返回只含解题所需字段的字典。

    官方前端把 `rs.data` 直接当 challenge；部分 AJ-Captcha 部署把它放在
    `data.repData` 中，这里都兼容。字段不完整时抛 ValueError。
    """
    if not isinstance(response, dict) or response.get("status") != 1:
        raise ValueError("行为验证码加载失败")
    data = response.get("data")
    if isinstance(data, dict) and isinstance(data.get("repData"), dict):
        data = data["repData"]
    if not isinstance(data, dict):
        raise ValueError("行为验证码响应格式异常")
    captcha_type = "clickWord" if data.get("captchaType") == "clickWord" else "blockPuzzle"
    result = {
        "captchaType": captcha_type,
        "challengeToken": _required_text(data, "challengeToken", MAX_TOKEN_LENGTH),
        "secretKey": _required_text(data, "secretKey", 512),
        "originalImageBase64": _required_text(data, "originalImageBase64", MAX_IMAGE_BASE64_LENGTH),
    }
    if captcha_type == "clickWord":
        words = data.get("wordList")
        if not isinstance(words, list) or not 1 <= len(words) <= MAX_WORDS:
            raise ValueError("行为验证码缺少目标文字")
        cleaned = []
        for word in words:
            if not isinstance(word, str) or not word.strip() or len(word.strip()) > 8:
                raise ValueError("行为验证码目标文字异常")
            cleaned.append(word.strip())
        result["wordList"] = cleaned
    else:
        result["jigsawImageBase64"] = _required_text(data, "jigsawImageBase64", MAX_IMAGE_BASE64_LENGTH)
    return result


def encrypt_payload(payload, secret_key):
    """按官方 adapter 的规则返回 Base64(AES-ECB/PKCS7(JSON(payload)))。

    secretKey 是服务端下发的 UTF-8 字符串，长度对应 AES 的 16/24/32 字节。
    延迟导入 cryptography，让未安装新依赖时旧四位图形验证码流程仍可运行。
    """
    if not isinstance(secret_key, str) or not secret_key:
        raise ValueError("行为验证码缺少密钥")
    key = secret_key.encode("utf-8")
    if len(key) not in (16, 24, 32):
        raise ValueError("行为验证码密钥长度异常")
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    padder = padding.PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(raw) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    ciphertext = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(ciphertext).decode("ascii")

