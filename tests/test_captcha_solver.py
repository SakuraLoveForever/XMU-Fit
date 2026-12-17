import unittest
from unittest.mock import Mock, patch
from captcha_solver import CaptchaSolver
from booking import CaptchaError, SafeError


class SolverTests(unittest.TestCase):
    def test_reuses_ddddocr_local_cpu(self):
        with patch('ddddocr.DdddOcr') as engine:
            solver = CaptchaSolver()
        engine.assert_called_once_with(show_ad=False, use_gpu=False)
        solver._ocr.classification.return_value = 'KvQt'
        self.assertEqual(solver.solve(b'png-image'), 'kvqt')

    def test_model_failure_never_returns_mock_code(self):
        with patch('ddddocr.DdddOcr', side_effect=RuntimeError('secret')):
            with self.assertRaises(SafeError) as raised:
                CaptchaSolver()
        self.assertNotIn('secret', str(raised.exception))

    def test_bad_ocr_output_and_exception_rejected(self):
        with patch('ddddocr.DdddOcr'):
            solver = CaptchaSolver()
        for value in ['', 'abc', 'abcde', '中abc', 'ab-cd', None]:
            solver._ocr.classification.return_value = value
            with self.assertRaises(CaptchaError):
                solver.solve(b'image')
        solver._ocr.classification.side_effect = RuntimeError('secret')
        with self.assertRaises(CaptchaError) as raised:
            solver.solve(b'image')
        self.assertNotIn('secret', str(raised.exception))


if __name__ == '__main__':
    unittest.main()
