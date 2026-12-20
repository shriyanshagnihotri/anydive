"""The Claude Code plugin (A-10.5): manifests are valid and the MCP command they launch parses."""

from __future__ import annotations

import json
from pathlib import Path

from anydive.cli import build_parser
from anydive.cli.paths import REPO
from anydive.mcp.specs import TOOL_SPECS

PLUGIN = REPO / "plugin"


def _json(path: Path) -> dict[str, object]:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_manifest_and_marketplace() -> None:
    manifest = _json(PLUGIN / ".claude-plugin" / "plugin.json")
    assert manifest["name"] == "anydive" and manifest["license"] == "Apache-2.0"
    market = _json(PLUGIN / ".claude-plugin" / "marketplace.json")
    entries = market["plugins"]
    assert isinstance(entries, list)
    assert entries[0] == entries[0] | {"name": "anydive", "source": "./"}


def test_mcp_server_command_is_a_valid_anydive_invocation() -> None:
    server = _json(PLUGIN / ".mcp.json")["mcpServers"]
    assert isinstance(server, dict)
    entry = server["anydive"]
    assert entry["command"] == "anydive"
    args = build_parser().parse_args(entry["args"])
    assert args.cmd == "mcp" and args.mcp_cmd == "serve" and args.target == "browser"
    assert str(args.env_file) == "~/.anydive/env"


def test_skill_names_every_tool() -> None:
    skill = (PLUGIN / "skills" / "anydive" / "SKILL.md").read_text(encoding="utf-8")
    assert skill.startswith("---\nname: anydive\ndescription: ")
    for spec in TOOL_SPECS:
        assert f"`{spec['name']}`" in skill
