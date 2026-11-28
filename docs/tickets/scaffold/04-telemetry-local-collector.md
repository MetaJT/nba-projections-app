# 04: Factory telemetry to a local file collector

**Feature:** scaffold
**Status:** todo

> **Checks for this ticket:** the CI gates are not in force yet. No ruleset requires the
> `ci` check until feature 1 merges to `main` and Jordan applies the ruleset. The reviewer
> and Jordan are the only checks on this pull request (the `ci` job from ticket 02 will run
> on it, as information only).
>
> This ticket is factory tooling, not bot code. It is unblocked by decision D11 and stays
> last in feature 1. Jordan approved this ticket editing `.claude/settings.json` (D11).

## Goal

Point Claude Code's OpenTelemetry export (tokens, cost, time) at a collector running on
Jordan's machine that writes to a file, so factory usage is recorded at no cost and never
committed to the public repository.

## Scope

Design references: decision D11, section 8 feature 1, docs/factory/design.md ("Tokens,
cost, and time, added during the first feature").

- `.claude/settings.json` (new file) with an `env` block that turns on Claude Code
  telemetry and exports metrics and logs (events) over OTLP to an endpoint on `localhost`
  (or `127.0.0.1`).
- A collector config at `telemetry/otel-collector.yaml` for the OpenTelemetry Collector
  distribution that includes the file exporter (`otelcol-contrib`): an OTLP receiver
  bound to `localhost`/`127.0.0.1` on the same port and protocol as the settings, and a
  file exporter writing to a path under `telemetry/output/`, with pipelines for metrics
  and logs.
- `.gitignore`: add `telemetry/output/`.
- `docs/ops/telemetry.md`: how Jordan installs the collector, starts it from the repository
  root with this config, confirms data is arriving, and stops it; where the output file is;
  and that the file is gitignored and must never be committed.

## Out of scope

- Any hosted telemetry backend, account, token, or API key (D11: no hosted backend, no
  token, no cost).
- Tagging data with the worker (agent) that produced it. D11 does not specify how; if
  Claude Code's default attributes do not identify the worker, record that in the pull
  request as a follow-up for the architect rather than inventing a scheme here.
- Turning on prompt or tool-input logging (`OTEL_LOG_USER_PROMPTS` and similar). Not asked
  for by D11.
- Any key in `.claude/settings.json` other than `env` (no permissions, hooks, or model
  settings).
- Edits to `.claude/agents/`, `CLAUDE.md`, or any `nba_bot/` code.
- Dashboards or analysis of the telemetry data.

## Acceptance criteria

1. Given `.claude/settings.json`, when parsed with `json.loads`, then it is valid JSON whose
   only top-level key is `env`.
2. Given the `env` block, when read, then `CLAUDE_CODE_ENABLE_TELEMETRY` is `"1"`,
   `OTEL_METRICS_EXPORTER` is `"otlp"`, `OTEL_LOGS_EXPORTER` is `"otlp"`,
   `OTEL_EXPORTER_OTLP_PROTOCOL` is set, and `OTEL_EXPORTER_OTLP_ENDPOINT` has host
   `localhost` or `127.0.0.1`.
3. Given the `env` block, when searched for keys or values containing `TOKEN`, `KEY`,
   `SECRET`, `HEADERS`, or `Authorization`, then there are no matches, and the key
   `OTEL_LOG_USER_PROMPTS` is absent.
4. Given `telemetry/otel-collector.yaml`, when read, then it defines an `otlp` receiver
   whose endpoint host is `localhost` or `127.0.0.1` and whose port and protocol (grpc or
   http) match `OTEL_EXPORTER_OTLP_ENDPOINT` and `OTEL_EXPORTER_OTLP_PROTOCOL` in the
   settings.
5. Given `telemetry/otel-collector.yaml`, when read, then it defines a `file` exporter whose
   `path` is under `telemetry/output/`, and its `service.pipelines` include a `metrics`
   pipeline and a `logs` pipeline that each use the `otlp` receiver and the `file` exporter.
   The file defines no other exporter.
6. Given `.gitignore`, when `git check-ignore telemetry/output/claude-code.json` is run (or
   the same command with the exact output filename from the config), then it exits 0.
7. Given `docs/ops/telemetry.md`, when read, then it contains: the install step for
   `otelcol-contrib`, the exact command to start it from the repository root with
   `telemetry/otel-collector.yaml`, the output file path, how to stop it, and a statement
   that the output is gitignored and must never be committed.
8. Given the collector started exactly as `docs/ops/telemetry.md` says, when Jordan runs
   one Claude Code session in this repository and waits for the export interval, then the
   output file exists and contains at least one record whose metric name starts with
   `claude_code.` (manual check on Jordan's machine; the result is noted in the pull
   request).
9. Given the collector is not running, when a Claude Code session is run in this
   repository, then the session still starts and works (export failures do not block the
   agents) (manual check, noted in the pull request).

## Dependencies

01 (adds to its `.gitignore`). Built last in feature 1 per the design, after 03.

## Files likely touched

- `.claude/settings.json` (new)
- `telemetry/otel-collector.yaml` (new)
- `.gitignore`
- `docs/ops/telemetry.md` (new)

## Blast radius

`.claude/settings.json` is read by every Claude Code session in this repository, so every
factory worker is affected. A malformed file or an extra key (for example a permissions
block) could break or change how the agents run. A collector that listens on all
interfaces, or an output path that is not gitignored, could expose telemetry or commit it
to the public repository. No bot code is affected.

## Effort

Small.
