"""Command-line interface."""

import argparse
from collections.abc import Sequence

from nba_bot import __version__


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return an exit code instead of raising SystemExit."""
    parser = argparse.ArgumentParser(prog="nba_bot", description="NBA projection bot.")
    parser.add_argument("--version", action="version", version=__version__)
    try:
        parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 1
    return 0
