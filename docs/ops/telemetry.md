# Factory telemetry (local collector)

Claude Code sends usage telemetry (tokens, cost, time) over OTLP to a collector on this
machine. The collector writes it to a file. There is no hosted backend, token, or cost.
The settings are in `.claude/settings.json` (`env` block); the collector config is
`telemetry/otel-collector.yaml`.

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

The file exporter creates `telemetry/output/` on first start. Leave it running in its own terminal, then start Claude Code in this repository. The
collector listens on `localhost:4317` (OTLP over gRPC) only.

To check the config without starting it:

```
otelcol-contrib validate --config telemetry/otel-collector.yaml
```

## Confirm data is arriving

Run a Claude Code session in this repository and wait about a minute for the export
interval. Then:

```
grep -c 'claude_code\.' telemetry/output/claude-code.json
```

A number above zero means records are arriving.

## Output file

`telemetry/output/claude-code.json` (relative to the repository root, so start the
collector from there).

This path is gitignored (`telemetry/output/`). The output must never be committed.

## Stop

Press Ctrl-C in the collector's terminal. If the collector is not running, Claude Code
still works; the export just fails quietly.
