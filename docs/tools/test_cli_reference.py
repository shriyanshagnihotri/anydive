"""Tests for cli_reference.py. Need the brain's environment; skipped without it.

    uv run --project brain --frozen python -m unittest discover -s docs/tools
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

HAVE_BRAIN = importlib.util.find_spec("anydive") is not None


@unittest.skipUnless(HAVE_BRAIN, "needs the brain environment (uv run --project brain)")
class CliReferenceTest(unittest.TestCase):
    def setUp(self) -> None:
        import cli_reference

        self.cr = cli_reference
        self.path = cli_reference.ROOT / "README.md"

    def usage(self, block: str) -> list[str]:
        return self.cr.check_usage(self.path, f"```sh\n{block}\n```\n")

    def test_accepts_real_commands_with_continuations(self) -> None:
        block = (
            "anydive --env-file ~/.anydive/env run --target browser \\\n"
            "  --assert 'text_visible:Order confirmed' \"Do it\"\n"
            "anydive trace export last --html -o run.html && anydive executor stop --target browser\n"
            "anydive bench run --suite browser --anything-goes"
        )
        self.assertEqual(self.usage(block), [])

    def test_reports_unknown_option_and_command(self) -> None:
        problems = self.usage("anydive run --no-such-flag x\nanydive trace delete last")
        self.assertEqual(len(problems), 2)
        self.assertIn("has no --no-such-flag", problems[0])
        self.assertIn("has no command delete", problems[1])

    def test_ignores_prose_and_other_binaries(self) -> None:
        text = "anydive run --bogus in prose\n```sh\nbin/anydive-shim --setup\n```\n"
        self.assertEqual(self.cr.check_usage(self.path, text), [])

    def test_reference_section_missing_an_option_is_reported(self) -> None:
        page = self.cr.CLI_MD.read_text(encoding="utf-8").replace("--max-cost", "--max-kost")
        self.assertTrue(any("--max-cost" in p for p in self.cr.check_reference(page)))


if __name__ == "__main__":
    unittest.main()
