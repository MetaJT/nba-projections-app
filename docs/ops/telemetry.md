# Factory telemetry (local collector)

Claude Code sends usage telemetry (tokens, cost, time) over OTLP to a collector on this
machine. The collector writes it to a file. There is no hosted backend, token, or cost.
The telemetry settings are set by the launcher `telemetry/run_claude.py`; the collector
config is `telemetry/otel-collector.yaml`.

## Install

```
brew install opentelemetry-collector-contrib
```

Or download the `otelcol-contrib` release binary for your platform from
https://github.com/open-telemetry/opentelemetry-collector-releases/releases and put it on
your `PATH`. Check with `otelcol-contrib --version`.

## Start

From the repository root:

```
otelcol-contrib --config telemetry/otel-collector.yaml
```

The file exporter creates `telemetry/output/` on first start. Leave it running in its own terminal, then launch Claude Code (next section). The
collector listens on `localhost:4317` (OTLP over gRPC) only.

To check the config without starting it:

```
otelcol-contrib validate --config telemetry/otel-collector.yaml
```

## Launch

From the repository root:

```
python telemetry/run_claude.py
```

Put any `claude` arguments after it, for example `python telemetry/run_claude.py -p "say hi"`.
The launcher sets the telemetry variables and then replaces itself with `claude`. A session
started with plain `claude` exports nothing.

The launcher always removes `OTEL_LOG_USER_PROMPTS` and `OTEL_LOG_ASSISTANT_RESPONSES`
from the environment it passes on, so prompt and response text never reaches the collector
output even if your shell sets them.

Exit codes: 127 means `claude` was not found on `PATH`; 126 means `claude` was found but
could not be run (for example, it is not executable). Both print one line to stderr.

## Confirm data is arriving

Run a session through the launcher and wait about a minute for the export
interval. Then:

```
grep -c 'claude_code\.' telemetry/output/claude-code.json
```

A number above zero means records are arriving.

## Manual checks

CI does not run these checks. Jordan runs them by hand after any change to
`telemetry/run_claude.py` or `telemetry/otel-collector.yaml`, before that pull request
merges, and the result goes in that pull request.

1. Records arrive. Start the collector as `## Start` says. In a clean shell in the
   repository root, where `env | grep -E '^(OTEL_|CLAUDE_CODE_ENABLE_TELEMETRY)'` prints
   nothing, run `python telemetry/run_claude.py -p "say hi"`. Within 60 seconds after it
   exits, the output file has at least one record whose metric or event name starts with
   `claude_code.`. Put only the count of such records and the attribute names seen in the
   pull request: names only, no values.
2. Works with the collector stopped. With nothing listening on `localhost:4317`, the same
   command prints a reply and exits with code 0.
3. The config validates. Run
   `otelcol-contrib validate --config telemetry/otel-collector.yaml` from the repository
   root. It exits 0.

## Output file

`telemetry/output/claude-code.json` (relative to the repository root, so start the
collector from there).

This path is gitignored (`telemetry/output/`). The output must never be committed.

The collector rotates the file at about 10 MB and keeps 3 older files. The rotated files
land in `telemetry/output/` next to the main file, so they are gitignored too and must
never be committed.

## Stop

Press Ctrl-C in the collector's terminal. If the collector is not running, Claude Code
still works; the export just fails quietly.

## Personal data

Raw records contain `user.email` and account ids. Never paste raw records into pull
requests, tickets, `docs/factory/*`, or logs. Notes give only counts and metric, event, or
attribute names.
