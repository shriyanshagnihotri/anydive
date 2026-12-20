"""Tests for check_config_keys.py. Run: python3 -m unittest discover -s docs/tools"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_config_keys as ck  # noqa: E402

LOADER = '''
ROLES = ("planner", "judge")
def load_config(env, data):
    loop_section = data.get("loop", {})
    url = env.get("ANYDIVE_EXECUTOR_URL") or data.get("executor", {}).get("url")
    key = env.get("ANTHROPIC_API_KEY")
    a = _positive_int(loop_section, "keep_frames", 3)
    b = loop_section.get("route_easy")
'''

PAGE = """
## Environment variables

| Variable | Default |
| --- | --- |
| `ANTHROPIC_API_KEY` | unset |
| `ANYDIVE_EXECUTOR_URL` | x |

## Other environment variables

| Variable | Read by |
| --- | --- |
| `ANYDIVE_SHIM` | executor |

## The config file

```toml
[loop]
keep_frames = 3
```

| Key | Default |
| --- | --- |
| `models.planner` | a |
| `models.judge` | b |
| `loop.keep_frames` | 3 |
| `loop.route_easy` | false |
| `executor.url` | u |
"""


class ConfigKeysTest(unittest.TestCase):
    def test_reads_env_and_keys_from_loader_source(self) -> None:
        code = ck.read_code_settings(LOADER)
        self.assertEqual(code.env, {"ANYDIVE_EXECUTOR_URL", "ANTHROPIC_API_KEY"})
        self.assertEqual(
            code.keys,
            {
                "models.planner",
                "models.judge",
                "loop.keep_frames",
                "loop.route_easy",
                "executor.url",
            },
        )

    def test_matching_page_has_no_problems(self) -> None:
        code = ck.read_code_settings(LOADER)
        docs = ck.read_doc_settings(PAGE)
        self.assertEqual(docs.other_env, {"ANYDIVE_SHIM"})
        self.assertEqual(ck.compare(code, docs, {"ANYDIVE_SHIM"}), [])

    def test_reports_undocumented_and_unknown_keys(self) -> None:
        code = ck.read_code_settings(LOADER)
        page = PAGE.replace("| `loop.route_easy` | false |\n", "| `loop.made_up` | 1 |\n")
        page = page.replace("keep_frames = 3", "keep_frames = 3\nbogus = 1")
        problems = ck.compare(code, ck.read_doc_settings(page), set())
        text = "\n".join(problems)
        self.assertIn("reads loop.route_easy", text)
        self.assertIn("lists loop.made_up", text)
        self.assertIn("sets loop.bogus", text)
        self.assertIn("ANYDIVE_SHIM, which no code reads", text)

    def test_real_page_matches_real_loader(self) -> None:
        self.assertEqual(ck.main([]), 0)


if __name__ == "__main__":
    unittest.main()
