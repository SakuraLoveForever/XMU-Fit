"""本地验证码识别：四位图形码与 AJ-Captcha 点选/滑块行为验证。

四位图形码沿用 ddddocr classification；行为验证复用同一个 ddddocr，
点选文字使用检测框 + 多角度分类 + 最优一一匹配，滑块使用 slide_match。
所有识别都在本地 CPU 完成，失败时不生成占位凭证。
"""
import base64
from collections import Counter
import io
import itertools
import re
import threading
import time

from diagnostics import logger
from booking import CaptchaError, SafeError

# 逐级扩大角度/预处理只在需要时触发，避免每次点选都跑满所有组合。
_CLICKWORD_STAGE1_ANGLES = (0, 30, -30)
_CLICKWORD_STAGE2_ANGLES = (-15, 15, -45, 45)
_CLICKWORD_ALL_ANGLES = (0, 30, -30, -15, 15, 45, -45)


def assign_click_words(words, candidates):
    """把提示文字一一匹配到检测框，返回 (按提示顺序的下标, 总分, 是否全命中)。"""
    if not isinstance(words, (list, tuple)) or not words:
        return None, -1, False
    if not isinstance(candidates, (list, tuple)) or len(candidates) < len(words):
        return None, -1, False
    best = None
    best_score = -1
    best_all_positive = False
    for columns in itertools.permutations(range(len(candidates)), len(words)):
        score = 0
        all_positive = True
        for word, index in zip(words, columns):
            counts = candidates[index].get("counts") or {}
            hits = int(counts.get(word, 0))
            score += hits
            if hits <= 0:
                all_positive = False
        if score > best_score:
            best, best_score, best_all_positive = columns, score, all_positive
            if all_positive and best_score >= len(words) * 3:
                break
    return best, best_score, best_all_positive


class CaptchaSolver:
    def __init__(self):
        started = time.perf_counter()
        try:
            import ddddocr
            self._ocr = ddddocr.DdddOcr(show_ad=False, use_gpu=False)
        except Exception:
            logger.exception("验证码模型加载失败")
            raise SafeError("本地验证码模型加载失败，请重新安装项目依赖") from None
        self._det = None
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
        except CaptchaError:
            raise
        except Exception:
            logger.exception("验证码识别失败 elapsed_ms=%.1f", (time.perf_counter()-started)*1000)
            raise CaptchaError("验证码未识别出四位有效字符") from None

    # ---------- AJ-Captcha 行为验证 ----------

    @staticmethod
    def _decode_image(value):
        if not isinstance(value, str) or not value or len(value) > 2_000_000:
            raise CaptchaError("行为验证码图片无效")
        if value.startswith("data:"):
            head, sep, tail = value.partition(",")
            if not sep:
                raise CaptchaError("行为验证码图片无效")
            value = tail
        try:
            raw = base64.b64decode(value, validate=True)
        except Exception:
            raise CaptchaError("行为验证码图片无效") from None
        if not raw or len(raw) > 1_500_000:
            raise CaptchaError("行为验证码图片无效")
        return raw

    def _get_detector(self):
        if self._det is None:
            import ddddocr
            self._det = ddddocr.DdddOcr(det=True, ocr=False, show_ad=False, use_gpu=False)
        return self._det

    @staticmethod
    def _isolate_character(crop):
        """把纯色字符从实景照片背景中抠成白底黑字，识别失败时返回 None。"""
        try:
            import numpy as np
            from PIL import Image
            rgb = np.asarray(crop.convert("RGB"), dtype=np.int16)
            flat = rgb.reshape(-1, 3)
            colors, counts = np.unique(flat, axis=0, return_counts=True)
            saturation = colors.max(axis=1) - colors.min(axis=1)
            valid = (counts >= 6) & (saturation >= 40)
            if not valid.any():
                return None
            index = int(np.argmax(np.where(valid, counts, 0)))
            base = colors[index]
            mask = np.abs(rgb - base).max(axis=2) <= 30
            if int(mask.sum()) < 12:
                return None
            canvas = np.full(rgb.shape, 255, dtype=np.uint8)
            canvas[mask] = 0
            return Image.fromarray(canvas)
        except Exception:
            return None

    def _classify_crop(self, crop, angles, mode):
        """按角度/预处理分类一个字符裁剪，返回字符计数。"""
        from PIL import Image, ImageOps
        counts = Counter()
        for angle in angles:
            rotated = crop.rotate(angle, expand=True, fillcolor=(255, 255, 255)).resize((64, 64))
            if mode == "orig":
                variant = rotated
            elif mode == "gray":
                variant = ImageOps.autocontrast(ImageOps.grayscale(rotated), cutoff=10)
            else:
                import numpy as np
                gray = ImageOps.autocontrast(ImageOps.grayscale(rotated), cutoff=10)
                variant = Image.fromarray(((np.array(gray) < 140) * 255).astype("uint8"))
            buffer = io.BytesIO()
            variant.save(buffer, format="PNG")
            try:
                text = self._ocr.classification(buffer.getvalue())
            except Exception:
                continue
            if isinstance(text, str):
                for char in text.strip():
                    counts[char] += 1
        return counts

    @staticmethod
    def _normalize_boxes(boxes, width, height):
        result = []
        if not isinstance(boxes, (list, tuple)):
            return result
        for box in boxes:
            if not isinstance(box, (list, tuple)) or len(box) < 4:
                continue
            try:
                x1, y1, x2, y2 = (int(round(float(v))) for v in box[:4])
            except (TypeError, ValueError, OverflowError):
                continue
            x1, x2 = max(0, min(width - 1, x1)), max(0, min(width - 1, x2))
            y1, y2 = max(0, min(height - 1, y1)), max(0, min(height - 1, y2))
            if x2 - x1 < 8 or y2 - y1 < 8:
                continue
            result.append((x1, y1, x2, y2))
        return result

    @staticmethod
    def _box_overlap(a, b):
        ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
        ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
        if ix2 <= ix1 or iy2 <= iy1:
            return 0.0
        inter = (ix2 - ix1) * (iy2 - iy1)
        smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
        return inter / max(1, smaller)

    @classmethod
    def _color_boxes(cls, image):
        """Pure-colour connected components recover glyphs ddddocr detection misses.

        This covers dark text on busy photos, pale low-saturation glyphs and
        glyphs close to the watermark/edge. Noise boxes are harmless here: only
        a wordList match gives them a role in the final assignment.
        """
        try:
            import cv2
            import numpy as np
            rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
            flat = rgb.reshape(-1, 3)
            colors, counts = np.unique(flat, axis=0, return_counts=True)
            saturation = colors.max(axis=1) - colors.min(axis=1)
            indexes = np.where((counts >= 45) & (counts <= 340) & (saturation >= 5))[0]
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
            found = []
            for index in indexes:
                color = colors[index]
                mask = (np.abs(rgb - color).max(axis=2) <= 12).astype(np.uint8)
                dilated = cv2.dilate(mask, kernel)
                total, labels, stats, _ = cv2.connectedComponentsWithStats(dilated, connectivity=8)
                for component in range(1, total):
                    x, y, bw, bh, area = stats[component]
                    if bw < 18 or bh < 18 or bw > 80 or bh > 80:
                        continue
                    ys, xs = np.nonzero(mask[y:y + bh, x:x + bw])
                    if len(xs) < 45:
                        continue
                    x1, x2 = x + int(xs.min()), x + int(xs.max()) + 1
                    y1, y2 = y + int(ys.min()), y + int(ys.max()) + 1
                    if x2 - x1 < 18 or y2 - y1 < 18 or x2 - x1 > 70 or y2 - y1 > 70:
                        continue
                    found.append(((int(x1), int(y1), int(x2), int(y2)), bool(saturation[index] < 40)))
            # Anti-aliased edge colours yield near-identical boxes; keep one.
            found.sort(key=lambda item: -((item[0][2] - item[0][0]) * (item[0][3] - item[0][1])))
            kept = []
            for box, low_saturation in found:
                if any(cls._box_overlap(box, other) >= 0.8 for other, _ in kept):
                    continue
                kept.append((box, low_saturation))
            return kept
        except Exception:
            return []

    def _solve_clickword(self, original_value, words):
        from PIL import Image
        raw = self._decode_image(original_value)
        try:
            image = Image.open(io.BytesIO(raw)).convert("RGB")
        except Exception:
            raise CaptchaError("行为验证码图片无效") from None
        width, height = image.size
        if width < 20 or height < 20 or width > 2000 or height > 1000:
            raise CaptchaError("行为验证码图片尺寸异常")
        try:
            detected = self._get_detector().detection(raw)
        except Exception:
            raise CaptchaError("行为验证码文字检测失败") from None
        detected = self._normalize_boxes(detected, width, height)

        def candidate_for(box, isolate=True, pad=1):
            x1, y1, x2, y2 = box
            crop = image.crop((max(0, x1 - pad), max(0, y1 - pad), min(width, x2 + pad), min(height, y2 + pad)))
            return {
                "x": int(round((x1 + x2) / 2)), "y": int(round((y1 + y2) / 2)),
                "crop": crop, "isolated": self._isolate_character(crop) if isolate else None,
                "counts": Counter(),
            }

        def candidates_for(boxes):
            return [candidate_for(box) for box in boxes]

        candidates = candidates_for(detected)
        columns, score, all_positive = None, -1, False

        def succeeded():
            return columns is not None and all_positive and score >= len(words) * 2

        def classify(angles, mode, sources=None, force_crop=False):
            nonlocal columns, score, all_positive
            for candidate in (sources if sources is not None else candidates):
                use_isolated = candidate.get("isolated") is not None and not force_crop and mode == "orig"
                source = candidate["isolated"] if use_isolated else candidate["crop"]
                candidate["counts"].update(self._classify_crop(source, angles, mode))
            columns, score, all_positive = assign_click_words(words, candidates)
            return succeeded()

        # Fast path (most live samples): detected boxes + isolated glyph colour.
        if classify(_CLICKWORD_STAGE1_ANGLES, "orig") or classify(_CLICKWORD_STAGE2_ANGLES, "orig"):
            return [(candidates[index]["x"], candidates[index]["y"]) for index in columns]

        # Supplement boxes from whole-image colour components. Add boxes the
        # detector missed, or clearly larger boxes that include a clipped glyph.
        extras = []
        for box, low_saturation in self._color_boxes(image):
            overlaps = [(self._box_overlap(box, existing), existing) for existing in detected]
            best, primary = max(overlaps, key=lambda pair: pair[0]) if overlaps else (0.0, None)
            area = (box[2] - box[0]) * (box[3] - box[1])
            primary_area = ((primary[2] - primary[0]) * (primary[3] - primary[1])) if primary else 0
            if best >= 0.55 and area <= primary_area * 1.15:
                continue
            extras.append((box, low_saturation))
        if extras:
            # Low-saturation glyphs (e.g. pale text over a yellow flower) are
            # recognised directly from the photo; vivid glyphs use colour isolation.
            added = [candidate_for(box, isolate=not low_saturation, pad=4) for box, low_saturation in extras]
            candidates.extend(added)
            if (classify(_CLICKWORD_STAGE1_ANGLES, "orig", added)
                    or classify(_CLICKWORD_STAGE2_ANGLES, "orig", added)):
                return [(candidates[index]["x"], candidates[index]["y"]) for index in columns]

        # Last resort: raw (not colour-isolated) crops, then grayscale/binary.
        for angles, mode, force in (
            (_CLICKWORD_STAGE1_ANGLES, "orig", True),
            (_CLICKWORD_STAGE2_ANGLES, "orig", True),
            (_CLICKWORD_ALL_ANGLES, "gray", True),
            (_CLICKWORD_ALL_ANGLES, "bin", True),
        ):
            if classify(angles, mode, None, force):
                return [(candidates[index]["x"], candidates[index]["y"]) for index in columns]

        if columns is None or not all_positive or score <= 0:
            raise CaptchaError("行为验证码未识别出目标文字")
        return [(candidates[index]["x"], candidates[index]["y"]) for index in columns]

    def _solve_block_puzzle(self, challenge):
        from PIL import Image
        original = self._decode_image(challenge.get("originalImageBase64"))
        jigsaw = self._decode_image(challenge.get("jigsawImageBase64"))
        try:
            width = Image.open(io.BytesIO(original)).width
        except Exception:
            raise CaptchaError("滑块验证码图片无效") from None
        for simple in (False, True):
            try:
                result = self._ocr.slide_match(jigsaw, original, simple_target=simple)
            except Exception:
                continue
            target = result.get("target") if isinstance(result, dict) else None
            if isinstance(target, (list, tuple)) and target:
                try:
                    x = int(round(float(target[0])))
                except (TypeError, ValueError, OverflowError):
                    continue
                if 0 <= x <= width:
                    return x
        raise CaptchaError("滑块验证码识别失败")

    def solve_behavior(self, challenge):
        """识别行为挑战：点选返回 points，滑块返回 x。"""
        started = time.perf_counter()
        if not isinstance(challenge, dict):
            raise CaptchaError("行为验证码数据无效")
        kind = challenge.get("captchaType")
        with self._lock:
            try:
                if kind == "clickWord":
                    words = challenge.get("wordList")
                    if not isinstance(words, list) or not words or not all(isinstance(word, str) and word.strip() for word in words):
                        raise CaptchaError("行为验证码目标文字异常")
                    points = self._solve_clickword(challenge.get("originalImageBase64"), [word.strip() for word in words])
                    result = {"captchaType": kind, "points": [[int(x), int(y)] for x, y in points]}
                elif kind == "blockPuzzle":
                    x = self._solve_block_puzzle(challenge)
                    result = {"captchaType": kind, "x": int(x)}
                else:
                    raise CaptchaError("不支持的行为验证码类型")
            except CaptchaError:
                raise
            except Exception:
                logger.warning("行为验证码识别异常 type=%s", str(kind)[:20])
                raise CaptchaError("行为验证码未识别成功") from None
        logger.info("行为验证码识别成功 type=%s elapsed_ms=%.1f", str(kind)[:20], (time.perf_counter()-started)*1000)
        return result
