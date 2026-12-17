"""复用 XMU-Gym-reservation-script 的 ddddocr 本地识别方案，保留 MIT 授权。
取消上游失败时返回固定 mock_result 的行为，失败绝不生成可提交的占位码。
"""
import re
import threading
import time
from diagnostics import logger
from booking import CaptchaError, SafeError


class CaptchaSolver:
    def __init__(self):
        started = time.perf_counter()
        try:
            import ddddocr
            self._ocr = ddddocr.DdddOcr(show_ad=False, use_gpu=False)
        except Exception:
            logger.exception("验证码模型加载失败")
            raise SafeError("本地验证码模型加载失败，请重新安装项目依赖") from None
        self._lock = threading.Lock()
        logger.info("验证码模型已加载 elapsed_ms=%.1f", (time.perf_counter()-started)*1000)

    def solve(self, image_bytes):
        started = time.perf_counter()
        if not isinstance(image_bytes, bytes) or not image_bytes or len(image_bytes) > 2_000_000:
            logger.warning("验证码图片无效")
            raise CaptchaError("验证码图片无效")
        try:
            with self._lock:
                result = self._ocr.classification(image_bytes)
            if not isinstance(result, str) or not re.fullmatch(r"[A-Za-z0-9]{4}", result.strip()):
                raise ValueError()
            logger.info("验证码识别成功 elapsed_ms=%.1f", (time.perf_counter()-started)*1000)
            return result.strip().lower()
        except Exception:
            logger.exception("验证码识别失败 elapsed_ms=%.1f", (time.perf_counter()-started)*1000)
            raise CaptchaError("验证码未识别出四位有效字符") from None
