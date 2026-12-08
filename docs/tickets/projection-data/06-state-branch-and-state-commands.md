# 06: `ops/state_branch.py` and the `state pull` / `state push` commands

**Feature:** projection-data
**Status:** todo

## Goal

The SQLite file survives between runs as the single file of a one-commit `bot-data` branch:
`state pull` restores it, and `state push` saves it only when it changed and only if nobody
else pushed since the pull.

## Scope

Design references: sections 2.3 (the backfill run's `state pull` and `state push --message
"backfill"`), 2.4 rule 6 (the lease), 2.5 (the whole of it), 3.1, 4.9, 4.10 (the two
commands, exit codes, R9's "`state` with no action"), 6.1 (integration row:
`pull_state`/`push_state` against a temporary local bare repository), D26 (the module moves
here from the pregame feature; its design is unchanged).

Ownership:

- **Builder-owned:** the product files below; new unit tests
  `tests/unit/test_state_branch.py` and `tests/unit/test_cli_state.py`.
- **Validator-owned:** new `tests/integration/test_state_branch_integration.py` (a bare
  repository on a file path as `origin`, as design 6.1 says) and
  `tests/functional/test_state_commands_criteria.py`. No existing validator test needs a
  change.

Tests run `git` as a subprocess against file-path remotes only; the conftest socket block
does not affect them. Every test repository lives under `tmp_path`, and tests set the git
identity only through the environment, never in a global config.

1. **`nba_bot/ops/__init__.py`, `nba_bot/ops/state_branch.py`:** `StateMeta(remote_sha:
   str | None, db_sha256: str | None)` (frozen), `StatePushError(Exception)`,
   `pull_state(repo_dir, branch, db_path) -> StateMeta` and `push_state(repo_dir, branch,
   db_path, message) -> bool`, per design 2.5 and 4.9:
   - `pull_state` runs `git fetch origin <branch>` in `repo_dir` and writes the file out of
     the fetched commit with `git show` to `db_path`, creating `db_path`'s parent directory
     if needed. If the branch does not exist on `origin`, it writes no database file. Either
     way it writes `meta.json` in `db_path`'s directory (`state/meta.json` for the default
     path) holding the pulled commit sha (or null) and the file's sha256 (or null), and
     returns the same values as `StateMeta`.
   - `push_state` returns `False` and runs no `git push` when the file's sha256 equals the
     one in `meta.json`. Otherwise it builds a parentless commit whose tree holds only the
     database file, with git plumbing (`hash-object -w`, `mktree`, `commit-tree`), author and
     committer `nba-bot` / `nba-bot@users.noreply.github.com` set through the
     `GIT_AUTHOR_*` and `GIT_COMMITTER_*` environment variables, and the given message; then
     `git push --force-with-lease=refs/heads/<branch>:<pulled sha> origin
     <commit>:refs/heads/<branch>`; returns `True`. A failed push or lease raises
     `StatePushError`.
   - Neither function changes `repo_dir`'s checked-out branch, `HEAD`, index or working
     tree, nor creates a local branch.
2. **`nba_bot/cli.py`:** a `state` subcommand with actions `pull` and `push --message TEXT`
   (`--message` is required, as design 4.10 writes it without brackets). Both run in the
   current working directory as `repo_dir`, with `branch = config.state_branch` and
   `db_path = config.db_path` (from `deps.config` when `deps` is given). Neither opens the
   store or calls `build_deps` (a store opened before `pull` would create an empty database
   file). `state` with no action prints the help text to stderr and returns 2 (R9). A
   `StatePushError` (or a `pull_state` failure that raises it) prints exactly one stderr
   line and returns 1, with no traceback; success returns 0.

## Out of scope

- The workflows that call these commands (ticket 08 for `backfill.yml`; features 6 and 7
  for the pregame and morning runs).
- These cases, which the design does not settle (README questions Q3 to Q5); no criterion
  covers them and the builder adds no special handling for them:
  - the lease used when the pull found no branch (`remote_sha` `None`) and someone creates
    the branch before the push;
  - `push_state` with no `meta.json` or no database file;
  - `pull_state` when `git fetch` fails for a reason other than a missing branch (no
    remote, no network, no permission): which error and which exit code.
- The artifact backup (feature 7's morning run).

## Acceptance criteria

Integration (validator; a bare repository `origin.git` under `tmp_path`, a clone `work` with
one commit on `main` that holds a `.gitignore` listing `state/` (as the real repository
does), `db = work/state/nba_bot.sqlite3`, `HOME` pointed at an empty directory
and `GIT_CONFIG_NOSYSTEM=1` so no user git identity exists):

1. Given `origin` has no `bot-data` branch, when `pull_state(work, "bot-data", db)` runs,
   then it returns `StateMeta(None, None)`, `db` does not exist, `work/state/` exists, and
   `work/state/meta.json` is JSON holding no sha values (both null).
2. Given criterion 1's state and `db` then written with some bytes, when
   `push_state(work, "bot-data", db, "first")` runs, then it returns `True`; `origin` has a
   `bot-data` branch whose commit has no parent, message `first`, author and committer name
   `nba-bot` and email `nba-bot@users.noreply.github.com`; and its tree has exactly one
   entry, a blob whose bytes equal `db`'s bytes.
3. Given `origin`'s `bot-data` from criterion 2 and a fresh clone `work2`, when
   `pull_state(work2, "bot-data", work2/state/nba_bot.sqlite3)` runs, then the file's bytes
   equal the pushed bytes, and the returned `remote_sha` equals `origin`'s `bot-data` sha
   and `db_sha256` equals `hashlib.sha256(bytes).hexdigest()`; `meta.json` holds both
   values.
4. Given a pull and no change to the file, when `push_state` runs, then it returns `False`
   and `origin`'s `bot-data` sha is unchanged.
5. Given a pull, a change to the file, and then a different commit pushed to `origin`'s
   `bot-data` from another clone, when `push_state` runs, then it raises `StatePushError`
   and `origin`'s `bot-data` still points at the other clone's commit.
6. Given a pull, a change, a successful push, a second pull, a second change and a second
   push, when `origin`'s `bot-data` history is read, then it holds exactly one commit (no
   parent) whose blob equals the second version.
7. Given `work` before and after a pull and a push, when `git rev-parse HEAD`,
   `git branch --show-current`, `git branch --list` and `git status --porcelain` are
   compared, then all four are unchanged, and `origin`'s `main` sha is unchanged.
8. Given the user git identity is absent (criterion setup), when the push of criterion 2
   runs, then it succeeds (the identity comes only from the `GIT_*` environment variables
   the module sets).

CLI (validator functional; the same repositories, `cwd` set to the clone, `BOT_DB_PATH` and
`BOT_STATE_BRANCH` set, or `Deps` injected with a config holding them):

9. Given `origin` with no `bot-data` branch, when `main(["state", "pull"])` runs, then it
   returns 0, no database file exists at `BOT_DB_PATH`, and `SqliteStore` was never
   constructed (monkeypatched in `nba_bot.cli` to fail if called).
10. Given a pulled state and a changed file, when `main(["state", "push", "--message",
    "backfill"])` runs, then it returns 0 and `origin`'s `bot-data` commit message is
    `backfill`; and when it runs again with no change, it returns 0 and `bot-data` is
    unchanged.
11. Given `BOT_STATE_BRANCH=other-data`, when `state pull` and `state push --message m` run,
    then the branch on `origin` is `other-data` and no `bot-data` branch is created.
12. Given the lease failure of criterion 5, when `main(["state", "push", "--message", "m"])`
    runs, then it returns 1, stderr is exactly one line, and stderr contains no `Traceback`.
13. Given `main(["state"])`, when it runs, then it returns 2, prints the help or usage text
    to stderr, and constructs neither `Deps` nor a store; and `main(["state", "push"])`
    (no `--message`) returns 2.
14. Given injected `Deps` whose config has `db_path` under `tmp_path`, when
    `main(["state", "pull"], deps)` runs, then it uses that `db_path` and does not call
    `load_config` (monkeypatched to fail).
15. Given `nba_bot/ops/state_branch.py`, when its imports are scanned, then it imports no
    `sqlite3`, nothing from `nba_bot.storage` and no provider; and its only subprocess
    program is `git`.
16. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

05 (order only: both change `nba_bot/cli.py`).

## Files likely touched

- `nba_bot/ops/__init__.py`, `nba_bot/ops/state_branch.py` (new), `nba_bot/cli.py`
- Builder: `tests/unit/test_state_branch.py`, `tests/unit/test_cli_state.py` (new)
- Validator: `tests/integration/test_state_branch_integration.py`,
  `tests/functional/test_state_commands_criteria.py` (new)

## Blast radius

This is how every scheduled run keeps its history and how at-most-once survives across runs
(2.4 rules 3 and 6). A push without the lease can overwrite another run's claims and let a
post be sent twice; a push that grows the branch history slowly bloats the repository; a pull
that leaves a stale file silently rolls the database back. A command that opens the store
before pulling creates an empty database that a later push would publish over the real one.

## Effort

Medium (about 150 changed lines of code).
