import unittest
from unittest.mock import patch

from software_update import PACKAGE, REPO, UpdateCheck


class UpdateTests(unittest.TestCase):
    @patch("software_update.webbrowser.open")
    @patch("software_update.requests.get")
    def test_only_download_exact_platform_package_on_request(self, get, open_url):
        check = UpdateCheck("1.1.9")
        name = f"XMU-Fit-v1.1.10-{PACKAGE}"
        get.return_value.json.return_value = {"tag_name": "v1.1.10", "assets": [
            {"name": name, "browser_download_url": "https://example.org"}]}
        check._fetch()
        open_url.assert_not_called()
        self.assertEqual(check.state["available"], "1.1.10")
        check.download()
        open_url.assert_called_once_with(f"https://github.com/{REPO}/releases/download/v1.1.10/{name}")

    @patch("software_update.requests.get")
    def test_no_download_for_old_or_malformed_release(self, get):
        check = UpdateCheck("1.2.0")
        for tag in ("v1.1.3", "v1.2.0", "v1/2/4", "v1.2.1"):
            get.return_value.json.return_value = {"tag_name": tag, "assets": []}
            check._fetch()
            self.assertNotIn("available", check.state)
            with self.assertRaises(ValueError):
                check.download()
