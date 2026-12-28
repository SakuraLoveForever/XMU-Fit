"""Keep the public agreement identical to the text shown by the application."""
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class AgreementDocumentTests(unittest.TestCase):
    def test_readme_contains_current_agreement_in_full(self):
        agreement = json.loads((ROOT / "desktop/agreement.json").read_text("utf-8"))
        readme = (ROOT / "README.md").read_text("utf-8")
        start = "<!-- agreement-content:start -->"
        end = "<!-- agreement-content:end -->"
        self.assertEqual(readme.count(start), 1)
        self.assertEqual(readme.count(end), 1)
        public_text = readme.split(start, 1)[1].split(end, 1)[0]
        actual = [line for line in public_text.splitlines() if line.strip()]
        expected = [f'协议版本 {agreement["version"]}', agreement["intro"]]
        for section in agreement["sections"]:
            expected.extend([f'### {section["title"]}', section["text"]])
        self.assertEqual(actual, expected)
        self.assertIn('<a id="software-agreement"></a>', readme)
        self.assertIn('[《软件使用协议与免责声明》全文](#software-agreement)', readme)


if __name__ == "__main__":
    unittest.main()
