"""Regression coverage for links between the exported platform manuals."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import build_doc_html as exporter
else:
    import build_doc_html as exporter


class ExportLinksTest(unittest.TestCase):
    def test_training_section_links_and_duplicate_headings(self):
        label = "道具身份模板与遮挡分层"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "系统.md").write_text(
                f"# 系统\n\n[模型](模型.md) [分层](模型.md#{label}) "
                "[外部](https://example.org/manual.md#test)\n",
                encoding="utf-8",
            )
            (root / "模型.md").write_text(
                f"# 模型\n\n[本节](#{label})\n\n### {label}\n\n### {label}\n",
                encoding="utf-8",
            )
            out = root / "export"
            with patch.multiple(exporter, DOCS_DIR=root, OUT_DIR=out):
                exporter.main()
            index = (out / "系统.html").read_text(encoding="utf-8")
            model = (out / "模型.html").read_text(encoding="utf-8")
            self.assertIn('href="模型.html"', index)
            self.assertIn(f'href="模型.html#{label}"', index)
            self.assertIn('href="https://example.org/manual.md#test"', index)
            self.assertIn(f'href="#{label}"', model)
            self.assertEqual(model.count(f'id="{label}"'), 1)
            self.assertIn(f'id="{label}-1"', model)
            self.assertIn("<title>模型</title>", model)


if __name__ == "__main__":
    unittest.main()
