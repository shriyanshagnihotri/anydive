"""``python -m anydive.providers.check``: check model roles, keys and the registry (A-6.5).

Offline: no network call, no key printed. A-10's ``anydive doctor`` can call :func:`main` or
:func:`anydive.providers.doctor` directly. Exit status 1 when any check fails.
"""

from __future__ import annotations

import sys

from anydive.config import ConfigError, load_config
from anydive.providers.registry import doctor, format_checks, load_registry


def main(argv: list[str] | None = None) -> int:
    """Print one line per check; return 1 if any failed."""
    del argv
    try:
        config = load_config()
        registry = load_registry(config.home)
    except ConfigError as exc:
        print(f"[FAIL] config: {exc}")
        return 1
    checks = doctor(config, registry)
    print(format_checks(checks))
    return 1 if any(c.ok is False for c in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
