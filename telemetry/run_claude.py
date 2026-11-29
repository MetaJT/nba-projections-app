"""Factory launcher: turn on Claude Code telemetry, then replace this process with claude.

Standard library only. Start every factory session with
``python telemetry/run_claude.py [claude args...]`` (decision D11).
"""

import os
import sys
from collections.abc import Mapping, Sequence
from typing import Final

TELEMETRY_ENV: Final[Mapping[str, str]] = {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "OTEL_METRICS_EXPORTER": "otlp",
    "OTEL_LOGS_EXPORTER": "otlp",
    "OTEL_EXPORTER_OTLP_PROTOCOL": "grpc",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4317",
}

STRIPPED_ENV: Final[tuple[str, ...]] = (
    "OTEL_LOG_USER_PROMPTS",
    "OTEL_LOG_ASSISTANT_RESPONSES",
)


def build_env(base: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of base without STRIPPED_ENV, with the telemetry settings on top."""
    env = {k: v for k, v in base.items() if k not in STRIPPED_ENV}
    env.update(TELEMETRY_ENV)
    return env


def main(argv: Sequence[str] | None = None) -> int:
    """Exec claude with telemetry on; return 127 if not on PATH, 126 on other exec errors."""
    args = sys.argv[1:] if argv is None else argv
    try:
        os.execvpe("claude", ["claude", *args], build_env(os.environ))
    except FileNotFoundError:
        print("run_claude: 'claude' was not found on PATH", file=sys.stderr)
        return 127
    except OSError as exc:
        print(f"run_claude: could not run 'claude': {type(exc).__name__}: {exc}", file=sys.stderr)
        return 126
    return 0  # pragma: no cover - execvpe does not return


if __name__ == "__main__":
    sys.exit(main())
