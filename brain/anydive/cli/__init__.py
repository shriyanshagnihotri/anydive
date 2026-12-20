"""AnyDive command-line tool (C-10). Replaced by A-10.1."""

import sys

from anydive import __version__


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``anydive`` command."""
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["--version"]:
        print(__version__)
        return 0
    print("anydive: not implemented yet (A-10)", file=sys.stderr)
    return 2
