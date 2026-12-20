"""A-7.1 policy loader and validator, A-7.6 secrets rule."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from anydive.safety import ActionClass, PolicyError, load_policy, parse_policy, secret_kind
from anydive.safety.policy import Preapproval, domain_allowed

REPO = Path(__file__).resolve().parents[2]
A = ActionClass


def base(**extra: Any) -> dict[str, Any]:
    return {"version": 1, **extra}


@pytest.mark.parametrize("name", ["default.yaml", "ci.yaml", "bench.yaml"])
def test_shipped_policies_load(name: str) -> None:
    p = load_policy(REPO / "policy" / name)
    assert A.TYPE_SECRET in p.deny
    assert p.digest and p.source.endswith(name)


def test_packaged_default_matches_repo_default() -> None:
    packaged = REPO / "brain" / "anydive" / "safety" / "default_policy.yaml"
    assert packaged.read_text() == (REPO / "policy" / "default.yaml").read_text()


def test_load_without_path_uses_env_then_packaged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("ANYDIVE_POLICY", raising=False)
    assert load_policy().source == "<packaged default>"
    f = tmp_path / "p.yaml"
    f.write_text("version: 1\nmode: ci\n")
    monkeypatch.setenv("ANYDIVE_POLICY", str(f))
    assert load_policy().mode == "ci"


def test_ci_policy_has_no_preapprovals_and_ci_mode() -> None:
    p = load_policy(REPO / "policy" / "ci.yaml")
    assert p.mode == "ci" and p.preapproved == ()


def test_mode_only_tightens() -> None:
    p = parse_policy(base(mode="ci"))
    assert p.with_mode("interactive").mode == "ci"
    assert parse_policy(base()).with_mode("ci").mode == "ci"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (base(allwo={}), "unknown keys"),
        ({"version": 2}, "version must be 1"),
        (base(mode="yolo"), "mode must be"),
        (base(ask=["submit_from"]), "unknown action class"),
        (base(ask=["delete"], deny=["delete"]), "both in ask and deny"),
        (base(preapproved=["type_secret"]), "is denied"),
        (base(preapproved=[{"class": "security_settings"}]), "is denied"),
        (base(budgets={"max_steps": 0}), "max_steps"),
        (base(budgets={"max_cost": 1}), "unknown keys in budgets"),
        (base(approval_timeout_s=0), "approval_timeout_s"),
        (base(allow={"domains": [""]}), "non-empty strings"),
        (base(probe="yes"), "probe must be"),
    ],
)
def test_invalid_policies_are_rejected(data: dict[str, Any], message: str) -> None:
    with pytest.raises(PolicyError, match=message):
        parse_policy(data)


def test_type_secret_is_always_denied_even_if_omitted() -> None:
    p = parse_policy(base(deny=[]))
    assert A.TYPE_SECRET in p.deny


def test_unreadable_and_non_mapping_files(tmp_path: Path) -> None:
    with pytest.raises(PolicyError, match="cannot read"):
        load_policy(tmp_path / "missing.yaml")
    f = tmp_path / "list.yaml"
    f.write_text("- 1\n")
    with pytest.raises(PolicyError, match="mapping"):
        load_policy(f)
    f.write_text("version: [1\n")
    with pytest.raises(PolicyError, match="YAML"):
        load_policy(f)


def test_preapproval_scope() -> None:
    scoped = Preapproval(A.SUBMIT_FORM, domains=("127.0.0.1",))
    assert scoped.covers(A.SUBMIT_FORM, None, "127.0.0.1")
    assert not scoped.covers(A.SUBMIT_FORM, None, "evil.localhost")
    assert not scoped.covers(A.SUBMIT_FORM, None, None)
    assert not scoped.covers(A.DELETE, None, "127.0.0.1")
    assert Preapproval(A.DELETE).covers(A.DELETE, None, None)


def test_hard_rules_carry_allow_and_exclusions() -> None:
    rules = load_policy(REPO / "policy" / "default.yaml").hard_rules()
    assert rules.allow is not None and "127.0.0.1" in (rules.allow.domains or [])
    assert rules.exclude_from_capture is not None
    assert "1Password" in (rules.exclude_from_capture.apps or [])


def test_domain_match() -> None:
    assert domain_allowed("a.example.test", ["*.example.test"])
    assert not domain_allowed("example.test.evil", ["*.example.test"])
    assert not domain_allowed("evil.localhost", ["localhost"])
    assert not domain_allowed("", ["localhost"])


# --- A-7.6 secrets ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("sk-ant-api03-" + "a" * 40, "anthropic_key"),
        ("my key is sk-or-v1-" + "b" * 40, "openrouter_key"),
        ("ghp_" + "c" * 36, "github_token"),
        ("AKIA" + "ABCDEFGHIJKLMNOP", "aws_access_key"),
        ("-----BEGIN OPENSSH PRIVATE KEY-----", "private_key"),
        ("eyJhbGciOiJI.eyJzdWIiOiIx.SflKxwRJSMeKKF2QT4f", "jwt"),
        ("password: hunter22", "labelled_secret"),
        ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz", "bearer_token"),
    ],
)
def test_secret_patterns(text: str, kind: str) -> None:
    assert secret_kind(text, environ={}) == kind


@pytest.mark.parametrize(
    "text", ["Buy oat milk", "Quarterly notes", "Juniper", "skip-this", "hello world\n", ""]
)
def test_ordinary_text_is_not_a_secret(text: str) -> None:
    assert secret_kind(text, environ={}) is None


def test_environment_secret_values_are_refused() -> None:
    env = {"MY_SERVICE_TOKEN": "zq9-unusual-format-value", "HOME": "/Users/someone"}
    assert secret_kind("paste zq9-unusual-format-value here", env) == "environment_secret"
    assert secret_kind("/Users/someone", env) is None


def test_cli_adapter_finds_the_engine(tmp_path: Path) -> None:
    """A-10's ``--policy`` adapter calls ``anydive.safety.load_gate``."""
    from anydive.cli.policy import engine_available
    from anydive.cli.policy import load_gate as cli_load_gate
    from anydive.safety import PolicyGate

    assert engine_available()
    gate = cli_load_gate(REPO / "policy" / "default.yaml", interactive=False)
    assert isinstance(gate, PolicyGate) and gate.policy.mode == "ci"
    assert isinstance(cli_load_gate(None, interactive=True), PolicyGate)
