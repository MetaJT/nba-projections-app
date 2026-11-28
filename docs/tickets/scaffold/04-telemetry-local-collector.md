# 04: Factory telemetry to a local file collector

**Feature:** scaffold
**Status:** in progress (PR #5, round 2: amended after criterion 8 failed in round 1)

> **Checks for this ticket:** the CI gates are not in force yet. No ruleset requires the
> `ci` check until feature 1 merges to `main` and Jordan applies the ruleset. The reviewer
> and Jordan are the only checks on this pull request (the `ci` job from ticket 02 will run
> on it, as information only).
>
> This ticket is factory tooling, not bot code. It is unblocked by decision D11 and stays
> last in feature 1.
>
> **Round 2 amendment (2026-11-28).** Round 1 put the telemetry variables in
> `.claude/settings.json`; criterion 8 failed because Claude Code did not export from
> project settings. The architect revised D11: the variables move into a standard-library
> launcher, `telemetry/run_claude.py`, which sets them in the process environment and execs
> `claude`. `.claude/settings.json` is removed. Changed in this ticket: Goal, Scope, Out of
> scope, criteria 1 to 4 and 7 to 9 (rewritten), criteria 10 to 12 (new), Files likely
> touched, Blast radius. Criteria 5 and 6 are unchanged.

## Goal

Launch factory sessions through a committed launcher that turns on Claude Code's
OpenTelemetry export (tokens, cost, time) and points it at a collector on Jordan's machine
that writes to a file, so factory usage is recorded at no cost and never committed to the
public repository.

## Scope

Design references: decision D11 (including "Where the telemetry settings live", the
launcher contract, and "Personal data"), section 2.1, section 7.3, section 8 feature 1,
docs/factory/design.md ("Tokens, cost, and time, added during the first feature").

- **Delete `.claude/settings.json`** from the pull request (it was added in round 1). The
  pull request must not add or modify that file.
- `telemetry/run_claude.py` (new), standard library only, implementing the D11 launcher
  contract exactly:
  - `TELEMETRY_ENV: Final[Mapping[str, str]]` with exactly the five keys and values in D11.
  - `build_env(base: Mapping[str, str]) -> dict[str, str]`: a new dict, a copy of `base`
    with `TELEMETRY_ENV` applied on top (the launcher's values win). `base` is not mutated.
  - `main(argv: Sequence[str] | None = None) -> int`: calls
    `os.execvpe("claude", ["claude", *argv], build_env(os.environ))` (with `argv` defaulting
    to `sys.argv[1:]`); if `claude` is not on `PATH`, writes one line to stderr and returns
    `127`.
  - A `if __name__ == "__main__":` guard that exits with `main()`'s return value.
- `pyproject.toml`: add `"telemetry/run_claude.py"` to `[tool.mypy] files`. Leave
  `[tool.coverage.run] source = ["nba_bot"]` unchanged: **the launcher does not count toward
  the `nba_bot` coverage gate** (it is factory tooling, not bot code, and its `exec` path
  cannot run in tests). It is still covered by unit tests (criteria 1, 2, 10, 11). No ruff
  config change is needed: ruff already checks the whole repository except `docs/`, so the
  launcher is linted and format-checked as is.
- `telemetry/otel-collector.yaml`: stays as built in round 1 (OTLP gRPC receiver on
  `localhost:4317`, `file` exporter to `telemetry/output/claude-code.json`, metrics and logs
  pipelines).
- `.gitignore`: stays as built in round 1 (`telemetry/output/`).
- `docs/ops/telemetry.md`: keep the round 1 content (install, start, confirm, stop, output
  path, gitignored), remove any mention of `.claude/settings.json`, and add:
  - the launch command, run from the repository root: `python telemetry/run_claude.py`
    (with any `claude` arguments after it), and that a session started with plain `claude`
    exports nothing;
  - the rule that raw telemetry records are never pasted into pull requests, tickets,
    `docs/factory/*`, or logs, because they contain `user.email` and account ids; notes
    give only counts and metric, event, or attribute names.
- The pull request description records the attribute names seen on the records in the
  criterion 8 check (names only, no values), per section 7.3, and states whether any of
  them identifies the worker (subagent).

## Out of scope

- Any hosted telemetry backend, account, token, or API key (D11: no hosted backend, no
  token, no cost).
- No `.claude/settings.json` and no user-level settings changes (`~/.claude/settings.json`,
  shell profiles, direnv).
- Tagging data with the worker that produced it: list the attribute names seen (names only,
  no values), per section 7.3. Do not invent a tagging or join scheme, and do not change
  `docs/factory/runs.jsonl` fields.
- Turning on prompt or tool-input logging (`OTEL_LOG_USER_PROMPTS` and similar). Not asked
  for by D11.
- Any telemetry variable beyond the five in D11 (no headers, export intervals, resource
  attributes, tokens, or keys).
- Edits to `.claude/agents/`, `CLAUDE.md`, or any `nba_bot/` code.
- Changes to the coverage `source` or `fail_under`, or to ruff settings.
- Dashboards or analysis of the telemetry data.

## Acceptance criteria

1. Given `telemetry/run_claude.py` loaded as a module, when `TELEMETRY_ENV` is read, then
   it has exactly five keys with exactly these values: `CLAUDE_CODE_ENABLE_TELEMETRY="1"`,
   `OTEL_METRICS_EXPORTER="otlp"`, `OTEL_LOGS_EXPORTER="otlp"`,
   `OTEL_EXPORTER_OTLP_PROTOCOL="grpc"`, `OTEL_EXPORTER_OTLP_ENDPOINT="http://localhost:4317"`.
2. Given a base mapping `{"PATH": "/usr/bin", "OTEL_METRICS_EXPORTER": "none"}`, when
   `build_env(base)` is called, then the result is a `dict` equal to
   `{"PATH": "/usr/bin", **TELEMETRY_ENV}` (the launcher's values win and no other keys are
   added), and `base` still equals its original value afterwards.
3. Given `telemetry/run_claude.py`, when its source and `TELEMETRY_ENV` are inspected, then
   no key or value of `TELEMETRY_ENV` contains `TOKEN`, `KEY`, `SECRET`, `HEADERS`, or
   `Authorization`; the string `OTEL_LOG_USER_PROMPTS` does not appear in the file; and
   every top-level module it imports (parsed with `ast`) is in `sys.stdlib_module_names`.
4. Given `telemetry/otel-collector.yaml` and `TELEMETRY_ENV`, when both are read, then the
   `otlp` receiver defines a `grpc` protocol (matching `OTEL_EXPORTER_OTLP_PROTOCOL`) whose
   endpoint host is `localhost` or `127.0.0.1` and whose port equals the port of
   `OTEL_EXPORTER_OTLP_ENDPOINT` (4317).
5. Given `telemetry/otel-collector.yaml`, when read, then it defines a `file` exporter whose
   `path` is under `telemetry/output/`, and its `service.pipelines` include a `metrics`
   pipeline and a `logs` pipeline that each use the `otlp` receiver and the `file` exporter.
   The file defines no other exporter.
6. Given `.gitignore`, when `git check-ignore telemetry/output/claude-code.json` is run (or
   the same command with the exact output filename from the config), then it exits 0.
7. Given `docs/ops/telemetry.md`, when read, then it contains: the install step for
   `otelcol-contrib`; the exact command to start it from the repository root with
   `telemetry/otel-collector.yaml`; the launch command `python telemetry/run_claude.py`;
   the output file path; how to stop the collector; a statement that the output is
   gitignored and must never be committed; and a statement that raw records must never be
   pasted into pull requests, tickets, `docs/factory/*`, or logs because they contain
   `user.email` and account ids. It does not contain the string `.claude/settings.json`.
8. Given the collector started exactly as `docs/ops/telemetry.md` says, and a clean shell
   in the repository root in which `env | grep -E '^(OTEL_|CLAUDE_CODE_ENABLE_TELEMETRY)'`
   prints nothing, when Jordan runs `python telemetry/run_claude.py -p "say hi"` and waits
   up to 60 seconds after it exits, then the output file contains at least one record whose
   metric or event name starts with `claude_code.`. The pull request note gives only the
   count of such records and the list of attribute names seen (names only, no values).
   (Manual check on Jordan's machine.)
9. Given the collector is stopped (nothing listening on `localhost:4317`), when Jordan runs
   `python telemetry/run_claude.py -p "say hi"` from the repository root, then it prints a
   reply and exits with code 0 (export failures do not block the session). (Manual check,
   noted in the pull request.)
10. Given `PATH` set (via `monkeypatch`) to an empty temporary directory so `claude` cannot
    be found, when `main([])` is called, then it returns `127`, writes exactly one non-empty
    line to stderr, and writes nothing to stdout.
11. Given `os.execvpe` replaced (via `monkeypatch`) by a recorder that does not exec, when
    `main(["-p", "say hi"])` is called, then the recorder is called exactly once with
    `"claude"`, `["claude", "-p", "say hi"]`, and an env equal to `build_env(os.environ)`.
12. Given the pull request's head commit, when inspected, then `.claude/settings.json` does
    not exist (`git ls-files .claude/settings.json` prints nothing and the file is absent
    from the tree); `pyproject.toml` `[tool.mypy] files` includes
    `"telemetry/run_claude.py"` and `[tool.coverage.run] source` is still `["nba_bot"]`; and
    `ruff check .`, `ruff format --check .`, `mypy`, and `pytest` all exit 0.

## Dependencies

01 (adds to its `.gitignore` and `pyproject.toml`). Built last in feature 1 per the design,
after 03.

## Files likely touched

- `.claude/settings.json` (removed from the pull request)
- `telemetry/run_claude.py` (new)
- `pyproject.toml` (`[tool.mypy] files` only)
- `telemetry/otel-collector.yaml` (unchanged from round 1)
- `.gitignore` (unchanged from round 1)
- `docs/ops/telemetry.md`
- `tests/unit/` or `tests/functional/` (launcher and config tests)

## Blast radius

The launcher is how Jordan starts every factory session, so a broken launcher stops the
whole line from starting (plain `claude` still works, without telemetry). A launcher that
drops or overwrites unrelated environment variables (for example `PATH` or `HOME`) could
change how every worker runs; criterion 2 guards this. Adding the launcher to mypy means a
type error in it fails the `ci` job for every later pull request. A collector that listens
on all interfaces, an output path that is not gitignored, or raw records pasted into the
repository would expose Jordan's email and account ids. No bot code is affected.

## Effort

Small.
