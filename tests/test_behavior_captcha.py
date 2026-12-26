"""AJ-Captcha 行为验证协议、求解入口和下单流程的离线回归。"""
import base64
from collections import Counter
import io
import json
import threading
import unittest
from unittest.mock import Mock

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from PIL import Image, ImageDraw

from behavior_captcha import encrypt_payload, normalize_challenge
from booking import CaptchaError, Cancelled, SafeError
from captcha_solver import CaptchaSolver, assign_click_words
from ocr_process import IsolatedSolver
from xdty_booking.api.endpoints import XdtyApi
import test_booking as booking_fixture


SECRET = "0123456789abcdef"
CLICK = dict(captchaType="clickWord", challengeToken="token-1", secretKey=SECRET,
             originalImageBase64="ZmFrZS1pbWFnZQ==", wordList=["甲", "乙"])
SLIDER = dict(captchaType="blockPuzzle", challengeToken="token-2", secretKey=SECRET,
              originalImageBase64="ZmFrZS1pbWFnZQ==", jigsawImageBase64="ZmFrZS1qaWdzYXc=")


def tiny_png(width=310, height=155):
    output = io.BytesIO()
    Image.new("RGB", (width, height), (255, 255, 255)).save(output, format="PNG")
    return base64.b64encode(output.getvalue()).decode("ascii")


def decrypt(value, key=SECRET):
    decryptor = Cipher(algorithms.AES(key.encode()), modes.ECB()).decryptor()
    padded = decryptor.update(base64.b64decode(value)) + decryptor.finalize()
    unpadder = padding.PKCS7(algorithms.AES.block_size).unpadder()
    raw = unpadder.update(padded) + unpadder.finalize()
    return json.loads(raw)


class BehaviorProtocolTests(unittest.TestCase):
    def test_normalize_challenge_accepts_current_and_repdata_shapes(self):
        self.assertEqual(normalize_challenge(dict(status=1, data=CLICK)), CLICK)
        wrapped = dict(status=1, data=dict(repData=SLIDER))
        self.assertEqual(normalize_challenge(wrapped), SLIDER)

    def test_normalize_challenge_rejects_incomplete_or_failed_payloads(self):
        for response in (
            dict(status=0, info="fail", data=CLICK),
            dict(status=1, data=dict(CLICK, wordList=[])),
            dict(status=1, data={k: v for k, v in CLICK.items() if k != "secretKey"}),
            dict(status=1, data=dict(SLIDER, jigsawImageBase64="")),
            None,
        ):
            with self.subTest(response=response):
                with self.assertRaises(ValueError):
                    normalize_challenge(response)

    def test_encrypt_payload_matches_ecb_pkcs7_contract(self):
        payload = [{"x": 10, "y": 20}, {"x": 30, "y": 40}]
        value = encrypt_payload(payload, SECRET)
        self.assertEqual(decrypt(value), payload)
        with self.assertRaises(ValueError):
            encrypt_payload(payload, "short-key")

    def test_assign_click_words_orders_by_prompt_and_avoids_reuse(self):
        candidates = [
            dict(x=10, y=20, counts=Counter({"甲": 5})),
            dict(x=100, y=20, counts=Counter({"乙": 3, "甲": 1})),
            dict(x=200, y=20, counts=Counter({"丙": 2})),
        ]
        columns, score, all_positive = assign_click_words(["乙", "甲"], candidates)
        self.assertEqual(columns, (1, 0))
        self.assertEqual(score, 8)
        self.assertTrue(all_positive)
        self.assertEqual(assign_click_words(["甲", "乙", "丙"], candidates[:2]), (None, -1, False))


class BehaviorSolverTests(unittest.TestCase):
    def solver(self):
        solver = CaptchaSolver.__new__(CaptchaSolver)
        solver._lock = threading.Lock()
        solver._ocr = Mock()
        solver._det = Mock()
        return solver

    def test_clickword_uses_detected_box_centers_in_word_order(self):
        solver = self.solver()
        solver._det.detection.return_value = [[10, 10, 60, 60], [80, 10, 130, 60]]
        solver._classify_crop = Mock(side_effect=[Counter(), Counter(),
                                                  Counter({"甲": 6}), Counter({"乙": 6})])
        challenge = dict(captchaType="clickWord", originalImageBase64=tiny_png(), wordList=["甲", "乙"])
        result = solver.solve_behavior(challenge)
        self.assertEqual(result, dict(captchaType="clickWord", points=[[35, 35], [105, 35]]))
        self.assertEqual(solver._classify_crop.call_count, 4)

    def test_clickword_retries_missing_detection_and_unknown_types(self):
        solver = self.solver()
        solver._det.detection.return_value = []
        with self.assertRaises(CaptchaError):
            solver.solve_behavior(dict(captchaType="clickWord", originalImageBase64=tiny_png(), wordList=["甲"]))
        with self.assertRaises(CaptchaError):
            solver.solve_behavior(dict(captchaType="other"))

    def test_color_components_recover_solid_glyph(self):
        image = Image.new("RGB", (120, 90), (240, 240, 240))
        draw = ImageDraw.Draw(image)
        draw.line((20, 20, 55, 20), fill=(220, 20, 40), width=4)
        draw.line((37, 20, 37, 50), fill=(220, 20, 40), width=4)
        boxes = CaptchaSolver._color_boxes(image)
        self.assertTrue(any(CaptchaSolver._box_overlap(box, (20, 19, 56, 51)) > 0.8
                            for box, _ in boxes))

    def test_slider_uses_slide_match_target_x(self):
        solver = self.solver()
        solver._ocr.slide_match.return_value = {"target": [123, 9]}
        result = solver.solve_behavior(dict(captchaType="blockPuzzle",
                                            originalImageBase64=tiny_png(),
                                            jigsawImageBase64=tiny_png(60, 60)))
        self.assertEqual(result, dict(captchaType="blockPuzzle", x=123))
        solver._ocr.slide_match.assert_called_once()
        self.assertFalse(solver._ocr.slide_match.call_args.kwargs["simple_target"])


class BehaviorApiTests(unittest.TestCase):
    def test_behavior_endpoints_and_add_order_payload(self):
        client = Mock()
        client.base_url = "https://xdty.xmu.edu.cn/bdlp_h5_fitness_test"
        response = Mock(status_code=200)
        response.json.side_effect = [
            dict(status=1, data=dict(captchaType="clickWord")),
            dict(status=1, data=dict(captchaVerification="proof-1")),
            dict(status=1, data=dict(order_id="order-1")),
            dict(status=1, data=dict(order_id="order-2")),
        ]
        client.post.return_value = response
        api = XdtyApi(client)

        self.assertEqual(api.get_behavior_captcha()["data"]["captchaType"], "clickWord")
        call = client.post.call_args
        self.assertEqual(call.args[0], "public/index.php/index/Captcha/get")
        self.assertEqual(call.kwargs["data"], {})
        self.assertTrue(call.kwargs["referer"].endswith("/view/stadium/confirm.html"))
        self.assertEqual(call.kwargs["timeout"], (3, 15))

        self.assertEqual(api.verify_behavior_captcha("clickWord", "token-1", "encrypted")["data"]["captchaVerification"], "proof-1")
        call = client.post.call_args
        self.assertEqual(call.args[0], "public/index.php/index/Captcha/check")
        self.assertEqual(call.kwargs["data"], dict(captchaType="clickWord", challengeToken="token-1", pointJson="encrypted"))
        self.assertEqual(call.kwargs["timeout"], (3, 15))

        common = dict(stadium_id=16, venue_id=14, stadium_name="爱秋", project_name="健身",
                      area_name="健身房", date="2099-01-01", week="4", week_msg="周四",
                      interval_time="19:30-21:00", interval_id="behavior-101", area_id="67")
        api.add_order(captcha="", captcha_verification="proof-1", **common)
        data = client.post.call_args.kwargs["data"]
        self.assertEqual(data["captchaVerification"], "proof-1")
        self.assertNotIn("captcha", data)

        api.add_order(captcha="abcd", **dict(common, interval_id="behavior-102"))
        data = client.post.call_args.kwargs["data"]
        self.assertEqual(data["captcha"], "abcd")
        self.assertNotIn("captchaVerification", data)

    def test_isolated_worker_behavior_frame(self):
        solver = IsolatedSolver()
        solver._ready = Mock()
        solver._child = object()
        captured = {}

        def exchange(proc, timeout, data=None):
            captured["timeout"] = timeout
            captured["data"] = data
            return b'{"captchaType":"clickWord","points":[[1,2]]}'

        solver._exchange = exchange
        challenge = dict(captchaType="clickWord", originalImageBase64="eA==", wordList=["甲"])
        result = solver.solve_behavior(challenge)
        self.assertEqual(result, {"captchaType": "clickWord", "points": [[1, 2]]})
        self.assertEqual(captured["data"][:1], b"\x01")
        self.assertEqual(json.loads(captured["data"][1:].decode("utf-8")), challenge)
        self.assertEqual(captured["timeout"], 45)


class BehaviorBookingTests(unittest.TestCase):
    setUp = booking_fixture.BookingTests.setUp

    def enable(self, kind="clickWord", challenge=None):
        self.b.api.get_venue_config.return_value = dict(
            status=1, data=dict(info=dict(behavior_captcha=True, behavior_captcha_type=kind)))
        self.b.api.get_behavior_captcha.return_value = dict(status=1, data=dict(challenge or CLICK))
        self.b.api.verify_behavior_captcha.return_value = dict(
            status=1, data=dict(captchaVerification="verified-proof"))

    def test_clickword_auto_book_encrypts_points_and_uses_verification_field(self):
        self.enable()
        solver = Mock()
        solver.solve_behavior.return_value = dict(captchaType="clickWord", points=[[10, 20], [30, 40]])
        self.b.auto_book(self.slot, solver, threading.Event())
        self.assertTrue(self.slot._confirmed)
        solver.solve.assert_not_called()
        self.b.api.get_captcha.assert_not_called()
        self.b.api.choose_verify.assert_called_once()
        self.assertEqual(solver.solve_behavior.call_args.args[0], CLICK)
        self.b.api.verify_behavior_captcha.assert_called_once()
        kind, token, point_json = self.b.api.verify_behavior_captcha.call_args.args
        self.assertEqual((kind, token), ("clickWord", "token-1"))
        self.assertEqual(decrypt(point_json), [{"x": 10, "y": 20}, {"x": 30, "y": 40}])
        kwargs = self.b.api.add_order.call_args.kwargs
        self.assertEqual(kwargs["captcha"], "")
        self.assertEqual(kwargs["captcha_verification"], "verified-proof")

    def test_slider_auto_book_encrypts_x_and_y_five(self):
        self.enable("blockPuzzle", SLIDER)
        solver = Mock()
        solver.solve_behavior.return_value = dict(captchaType="blockPuzzle", x=123)
        self.b.auto_book(self.slot, solver, threading.Event())
        self.assertTrue(self.slot._confirmed)
        self.b.api.verify_behavior_captcha.assert_called_once()
        kind, token, point_json = self.b.api.verify_behavior_captcha.call_args.args
        self.assertEqual((kind, token), ("blockPuzzle", "token-2"))
        self.assertEqual(decrypt(point_json), {"x": 123, "y": 5})
        self.assertEqual(self.b.api.add_order.call_args.kwargs["captcha_verification"], "verified-proof")

    def test_behavior_rejection_fetches_fresh_challenge_and_retries(self):
        self.enable()
        self.b.api.get_behavior_captcha.side_effect = [
            dict(status=1, data=dict(CLICK)),
            dict(status=1, data=dict(CLICK, challengeToken="token-fresh")),
        ]
        self.b.api.verify_behavior_captcha.side_effect = [
            dict(status=1, data=dict(captchaVerification="proof-1")),
            dict(status=1, data=dict(captchaVerification="proof-2")),
        ]
        self.b.api.add_order.side_effect = [
            dict(status=0, info="验证失败，请重试"),
            dict(status=1, data=dict(order_id="new-order")),
        ]
        solver = Mock()
        solver.solve_behavior.return_value = dict(captchaType="clickWord", points=[[1, 2], [3, 4]])
        event = Mock()
        event.is_set.return_value = False
        event.wait.return_value = False
        self.b.auto_book(self.slot, solver, event, retry_wait=0)
        self.assertTrue(self.slot._confirmed)
        self.assertEqual(self.b.api.get_behavior_captcha.call_count, 2)
        self.assertEqual(self.b.api.verify_behavior_captcha.call_count, 2)
        self.assertEqual(self.b.api.add_order.call_count, 2)
        self.assertEqual(self.b.api.verify_behavior_captcha.call_args_list[1].args[1], "token-fresh")
        self.assertEqual(self.b.api.add_order.call_args.kwargs["captcha_verification"], "proof-2")

    def test_unknown_behavior_result_never_retries(self):
        self.enable()
        solver = Mock()
        solver.solve_behavior.return_value = dict(captchaType="clickWord", points=[[10, 20], [30, 40]])
        self.b.api.add_order.side_effect = TimeoutError()
        with self.assertRaises(SafeError):
            self.b.auto_book(self.slot, solver, threading.Event())
        self.assertEqual(self.b.api.get_behavior_captcha.call_count, 1)
        self.assertEqual(self.b.api.add_order.call_count, 1)

    def test_stop_after_behavior_solve_prevents_check_and_submit(self):
        self.enable()
        event = threading.Event()
        solver = Mock()

        def solved(challenge):
            event.set()
            return dict(captchaType="clickWord", points=[[10, 20], [30, 40]])

        solver.solve_behavior.side_effect = solved
        with self.assertRaises(Cancelled):
            self.b.auto_book(self.slot, solver, event)
        self.b.api.verify_behavior_captcha.assert_not_called()
        self.b.api.add_order.assert_not_called()

    def test_unflagged_verification_parameter_error_switches_to_behavior(self):
        self.b.api.get_venue_config.return_value = dict(status=1, data=dict(info=dict()))
        self.b.api.get_behavior_captcha.return_value = dict(status=1, data=dict(CLICK))
        self.b.api.verify_behavior_captcha.return_value = dict(
            status=1, data=dict(captchaVerification="recovered-proof"))
        self.b.api.add_order.side_effect = [
            dict(status=0, info="验证参数错误，请重新验证"),
            dict(status=1, data=dict(order_id="recovered-order")),
        ]
        solver = Mock()
        solver.solve.return_value = "abcd"
        solver.solve_behavior.return_value = dict(captchaType="clickWord", points=[[10, 20], [30, 40]])
        event = Mock()
        event.is_set.return_value = False
        event.wait.return_value = False
        self.b.auto_book(self.slot, solver, event, retry_wait=0)
        self.assertTrue(self.slot._confirmed)
        self.assertEqual(self.b.api.get_captcha.call_count, 1)
        self.assertEqual(self.b.api.get_behavior_captcha.call_count, 1)
        self.assertEqual(self.b.api.add_order.call_count, 2)
        self.assertEqual(self.b.api.add_order.call_args.kwargs["captcha_verification"], "recovered-proof")

    def test_behavior_mode_cannot_submit_old_captcha_and_vice_versa(self):
        self.enable()
        with self.b.fast_path():
            with self.assertRaises(SafeError):
                self.b.prepare(self.slot)
                self.b.submit(self.slot, "abcd", behavior=False)
        self.b.api.add_order.assert_not_called()


if __name__ == "__main__":
    unittest.main()
