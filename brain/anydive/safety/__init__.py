"""AnyDive safety (A-7): the C-8 policy engine behind the C-6 ``Gate``.

- :mod:`.policy` loads and validates policy files (A-7.1).
- :mod:`.classify` and :mod:`.probe` assign action classes from the command and a readback of
  the element it acts on (A-7.2); :mod:`.secrets` refuses keys and tokens (A-7.6).
- :class:`PolicyGate` maps classes to allow, ask or deny. It never raises; errors deny.
  :func:`load_gate` builds one from a policy file (the CLI's ``--policy``, A-10).
"""

from anydive.safety.classify import Classification, Element, Facts, classify
from anydive.safety.gate import PolicyGate, RiskAssessor, RiskFinding, decide, load_gate
from anydive.safety.policy import (
    ActionClass,
    Policy,
    PolicyError,
    load_policy,
    parse_policy,
)
from anydive.safety.secrets import secret_kind

__all__ = [
    "ActionClass",
    "Classification",
    "Element",
    "Facts",
    "Policy",
    "PolicyError",
    "PolicyGate",
    "RiskAssessor",
    "RiskFinding",
    "classify",
    "decide",
    "load_gate",
    "load_policy",
    "parse_policy",
    "secret_kind",
]
