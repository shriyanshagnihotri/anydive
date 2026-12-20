"""Tests for check_links.py. Run: python3 -m unittest discover -s docs/tools"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_links


class SlugifyTest(unittest.TestCase):
    def test_matches_github_rules(self) -> None:
        cases = {
            "Mission, scope and non-goals": "mission-scope-and-non-goals",
            "DR-8 Safety controls, data handling and legal position": (
                "dr-8-safety-controls-data-handling-and-legal-position"
            ),
            "C-9 `anydive.toml` file": "c-9-anydivetoml-file",
            "What’s new?": "whats-new",
            "A [link](x.md) here": "a-link-here",
        }
        for heading, slug in cases.items():
            self.assertEqual(check_links.slugify(heading), slug, heading)


class CheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        patcher = mock.patch.object(check_links, "ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        check_links.anchors.cache_clear()
        (self.root / "docs").mkdir()
        (self.root / "docs" / "a.md").write_text("# Title\n\n## Same\n\n## Same\n\n<a id='custom'></a>\n")
        (self.root / "img.png").write_bytes(b"")

    def check(self, body: str) -> list[str]:
        page = self.root / "docs" / "page.md"
        page.write_text(body)
        return [p for _, t in check_links.targets(page) if (p := check_links.check_link(page, t))]

    def test_good_links_pass(self) -> None:
        body = (
            "[a](a.md) [t](a.md#title) [s](a.md#same-1) [c](a.md#custom) ![i](../img.png)\n"
            "[ext](https://example.com/missing) [self](#local)\n\n## Local\n"
            '<img src="../img.png" width="10">\n[ref]: a.md#same\n'
        )
        self.assertEqual(self.check(body), [])

    def test_missing_file_fails(self) -> None:
        self.assertEqual(len(self.check("[x](nope.md)\n")), 1)

    def test_missing_anchor_fails(self) -> None:
        self.assertEqual(len(self.check("[x](a.md#nope) [y](#nope)\n")), 2)

    def test_link_outside_repo_fails(self) -> None:
        self.assertEqual(len(self.check("[x](../../outside.md)\n")), 1)

    def test_code_is_ignored(self) -> None:
        self.assertEqual(self.check("`[x](nope.md)`\n\n```\n[y](nope.md)\n```\n"), [])


if __name__ == "__main__":
    unittest.main()
