# 06: `ops/state_branch.py` and the `state pull` / `state push` commands

**Feature:** projection-data
**Status:** merged

## Goal

The SQLite file survives between runs as the single file of a one-commit `bot-data` branch:
`state pull` restores it, `state push` saves it only when it changed and only if nobody else
pushed since the pull, and a pull that failed for any reason can never be followed by a push,
so an empty or stale database is never published over the real one.

## Scope

Design references: sections 2.3 (the backfill run's `state pull` and `state push --message
"backfill"`), 2.4 rule 6 (the lease), 2.5 (the whole of it, including "Pull and push rules"),
3.1, 4.9, 4.10 (the two commands, exit codes, `state error:`, R9's "`state` with no
action"), 6.1 (integration row: `pull_state`/`push_state` against a temporary local bare
repository), D26, and revisions R26, R27 and R28 (7.5).

Ownership:

- **Builder-owned:** the product files below; new unit tests
  `tests/unit/test_state_branch.py` and `tests/unit/test_cli_state.py`.
- **Validator-owned:** new `tests/integration/test_state_branch_integration.py` (a bare
  repository on a file path as `origin`, as design 6.1 says) and
  `tests/functional/test_state_commands_criteria.py`. No existing validator test needs a
  change. (Checked after the pull request #43 gap in ticket 05, on the branch at e33cf41: no
  test pins the set of subcommands; the usage-error tests use only `["bogus"]` and
  `["probe", "--bogus"]`; and the module-scan tests that also cover `nba_bot/ops/` hold
  if the module follows this ticket: no `sqlite3` import outside `nba_bot/storage/`
  (`test_criterion_13_no_sqlite3_outside_storage`), no `datetime.now(`, `date.today(` or
  `time.time(` outside `SystemClock` (`test_criterion_9_only_system_clock_reads_system_time`),
  no `nba_api` or `yaml` import. If any existing test still turns red, the validator stops
  and the ticket comes back to the TPM.)

Tests run `git` as a subprocess against file-path remotes only; the conftest socket block
does not affect them. Every test repository lives under `tmp_path`, and tests set the git
identity only through the environment, never in a global config.

1. **`nba_bot/ops/__init__.py`, `nba_bot/ops/state_branch.py`:** frozen
   `StateMeta(remote_sha: str | None, db_sha256: str | None)`, `StatePullError(Exception)`,
   `StatePushError(Exception)`, `pull_state(repo_dir, branch, db_path) -> StateMeta` and
   `push_state(repo_dir, branch, db_path, message) -> bool`, per design 2.5 "Pull and push
   rules" and 4.9:
   - **`meta.json`** sits in `db_path`'s directory (`state/meta.json` for the default
     path) and holds exactly `{"branch": ..., "remote_sha": <sha or null>, "db_sha256":
     <hex or null>}`.
   - **`pull_state`, in this order** (R27): (1) delete `meta.json` if it exists, before any
     git call; (2) `git ls-remote --exit-code --heads origin refs/heads/<branch>` in
     `repo_dir`: exit 0 means the branch exists, exit 2 means it does not, any other exit
     raises `StatePullError` naming the git command and the last line of its stderr; (3)
     branch exists: `git fetch origin <branch>`, `git show FETCH_HEAD:<db_path.name>` into a
     temporary file in `db_path`'s directory, renamed over `db_path`; any non-zero exit
     raises `StatePullError` and removes the temporary file; `remote_sha` is
     `git rev-parse FETCH_HEAD`; (4) branch does not exist: if a file exists at `db_path`,
     raise `StatePullError` ("local database exists but <branch> does not; move it away
     first") and leave the file in place; otherwise write no database file; (5) write
     `meta.json`, then return `StateMeta`. `db_path`'s parent directory is created if
     needed.
   - **`push_state`** (R26, R28): (1) `meta.json` missing, not valid JSON, missing a key, or
     with a `branch` other than the `branch` argument: raise `StatePushError` ("no state
     pull for <branch> in this checkout"), with no git call; (2) no file at `db_path`: raise
     `StatePushError` ("no database to push"), with no git call; (3) file sha256 equal to
     `meta.json`'s `db_sha256`: return `False`, with no git call; (4) otherwise build a
     parentless commit whose tree holds only the database file (git plumbing:
     `hash-object -w`, `mktree`, `commit-tree`; author and committer `nba-bot` /
     `nba-bot@users.noreply.github.com` through the `GIT_AUTHOR_*` and `GIT_COMMITTER_*`
     environment variables; the given message) and run `git push
     --force-with-lease=refs/heads/<branch>:<remote_sha> origin
     <commit>:refs/heads/<branch>`; with `remote_sha` null the lease is
     `--force-with-lease=refs/heads/<branch>:` (empty expected value: the branch must not
     exist). A plain push is never used. A failed push or lease raises `StatePushError`;
     (5) after a successful push, rewrite `meta.json` with the new commit and sha256, and
     return `True`.
   - Neither function changes `repo_dir`'s checked-out branch, `HEAD`, index or working
     tree, nor creates a local branch.
2. **`nba_bot/cli.py`:** a `state` subcommand with actions `pull` and `push --message TEXT`
   (`--message` required). Both run in the current working directory as `repo_dir`, with
   `branch = config.state_branch` and `db_path = config.db_path` (from `deps.config` when
   `deps` is given). Neither opens the store or calls `build_deps`. `state` with no action
   prints the help text to stderr and returns 2 (R9). `StatePullError` and `StatePushError`
   each print exactly one stderr line `state error: <message>` (every `\r\n`, `\n` and
   `\r` replaced by a space), no traceback, and return 1; success returns 0.

## Out of scope

- The workflows that call these commands (ticket 08 for `backfill.yml`; features 6 and 7
  for the pregame and morning runs).
- The artifact backup (feature 7's morning run).
- Deleting or moving a local database file: the module never deletes one (R27 rule 4).

## Acceptance criteria

Integration (validator; a bare repository `origin.git` under `tmp_path`, a clone `work` with
one commit on `main` that holds a `.gitignore` listing `state/` (as the real repository
does), `db = work/state/nba_bot.sqlite3`, `meta = work/state/meta.json`, `HOME` pointed at an
empty directory and `GIT_CONFIG_NOSYSTEM=1` so no user git identity exists; "a git call" is
observed by putting a recording `git` wrapper first on `PATH` that logs each invocation and
then runs the real `git`):

Pull and push, normal paths:

1. Given `origin` has no `bot-data` branch and no file at `db`, when
   `pull_state(work, "bot-data", db)` runs, then it returns `StateMeta(None, None)`, `db`
   does not exist, `work/state/` exists, and `meta` is JSON equal to exactly
   `{"branch": "bot-data", "remote_sha": null, "db_sha256": null}`.
2. Given criterion 1's state and `db` then written with some bytes, when
   `push_state(work, "bot-data", db, "first")` runs, then it returns `True`; `origin` has a
   `bot-data` branch whose commit has no parent, message `first`, author and committer name
   `nba-bot` and email `nba-bot@users.noreply.github.com`; its tree has exactly one entry, a
   blob named `nba_bot.sqlite3` whose bytes equal `db`'s bytes; and `meta` now equals
   `{"branch": "bot-data", "remote_sha": <that commit's sha>, "db_sha256": <sha256 of db>}`.
3. Given `origin`'s `bot-data` from criterion 2 and a fresh clone `work2`, when
   `pull_state(work2, "bot-data", work2/state/nba_bot.sqlite3)` runs, then the file's bytes
   equal the pushed bytes; the returned `remote_sha` equals `origin`'s `bot-data` sha and
   `db_sha256` equals `hashlib.sha256(bytes).hexdigest()`; `work2/state/meta.json` equals
   `{"branch": "bot-data", "remote_sha": ..., "db_sha256": ...}` with those two values; and
   no other file is left in `work2/state/` (no temporary file).
4. Given a pull and no change to the file, when `push_state` runs, then it returns `False`,
   the recording wrapper logged no git call during it, and `origin`'s `bot-data` sha is
   unchanged.
5. Given criterion 2 just ran (one successful push, no new pull), when `push_state` runs
   again with the file unchanged, then it returns `False` and no git call is logged; and
   when the file is then changed and `push_state` runs a third time, it returns `True` and
   `origin`'s `bot-data` holds the third version as a single parentless commit (the
   rewritten `meta.json` gives the correct lease).
6. Given a pull, a change, a successful push, a second pull, a second change and a second
   push, when `origin`'s `bot-data` history is read, then it holds exactly one commit (no
   parent) whose blob equals the second version.
7. Given `work` before and after a pull and a push, when `git rev-parse HEAD`,
   `git branch --show-current`, `git branch --list` and `git status --porcelain` are
   compared, then all four are unchanged, and `origin`'s `main` sha is unchanged.
8. Given the user git identity is absent (criterion setup), when the push of criterion 2
   runs, then it succeeds (the identity comes only from the `GIT_*` environment variables
   the module sets).

Leases (R26):

9. Given a pull, a change to the file, and then a different commit pushed to `origin`'s
   `bot-data` from another clone, when `push_state` runs, then it raises `StatePushError`
   and `origin`'s `bot-data` still points at the other clone's commit.
10. Given `origin` with no `bot-data` branch, a pull in `work` (finding no branch), a
    database written at `db`, and then another clone creating `bot-data` on `origin`, when
    `push_state(work, "bot-data", db, "m")` runs, then it raises `StatePushError`,
    `origin`'s `bot-data` still points at the other clone's commit, and the recording
    wrapper shows a `git push` whose arguments include exactly
    `--force-with-lease=refs/heads/bot-data:` (empty expected value).

Pull failures fail closed (R27):

11. Given `work`'s `origin` remote removed (`git remote remove origin`) and a `meta` left
    by an earlier successful pull, when `pull_state` runs, then it raises `StatePullError`
    whose message contains `ls-remote`, `meta` no longer exists, and the file at `db` (if
    any) is unchanged.
12. Given `origin`'s URL pointed at a path that does not exist, when `pull_state` runs, then
    it raises `StatePullError` (git's exit is not 2, so it is not read as "no branch yet"),
    and no `meta` exists afterwards.
13. Given `origin` has a `bot-data` branch whose tree holds no file named `nba_bot.sqlite3`
    (only `other.bin`), and an existing file at `db` with known bytes, when `pull_state`
    runs, then it raises `StatePullError`, `db` still holds the known bytes, no `meta`
    exists, and `work/state/` holds no file other than `db`.
14. Given `origin` has no `bot-data` branch and a file already exists at `db`, when
    `pull_state` runs, then it raises `StatePullError` whose message contains `bot-data`,
    the file at `db` is unchanged (not deleted), and no `meta` exists.
15. **No push after a failed pull (the point of R27).** Given a successful pull and push in
    `work` (so `db` and `meta` exist and `origin` has `bot-data` at sha S), then a pull that
    fails as in criterion 11 or 12, then the remote restored to the real `origin`, then the
    file at `db` deleted and a new empty database created in its place with
    `SqliteStore(db).close()` (what a job run after the failed pull would do), when `push_state(work, "bot-data", db, "m")` runs, then it raises
    `StatePushError`, no git call is logged during it, and `origin`'s `bot-data` is still S
    with its original blob.

Push refusals (R28):

16. Given no `meta` (no pull ran) and a file at `db`, when `push_state` runs, then it raises
    `StatePushError` whose message contains `bot-data`, and no git call is logged.
17. Given a `meta` whose `branch` is `other-data`, and given (separately) a `meta` that is
    not valid JSON and one missing the `db_sha256` key, when
    `push_state(work, "bot-data", db, "m")` runs, then each raises `StatePushError` and no
    git call is logged.
18. Given a successful pull of an existing branch and then the file at `db` removed, when
    `push_state` runs, then it raises `StatePushError` whose message contains
    `no database`, no git call is logged, and `origin`'s `bot-data` is unchanged; and the
    same after a pull that found no branch and wrote no file.

CLI (validator functional; the same repositories, `cwd` set to the clone, `BOT_DB_PATH` and
`BOT_STATE_BRANCH` set, or `Deps` injected with a config holding them):

19. Given `origin` with no `bot-data` branch, when `main(["state", "pull"])` runs, then it
    returns 0, no database file exists at `BOT_DB_PATH`, and `SqliteStore` was never
    constructed (monkeypatched in `nba_bot.cli` to fail if called).
20. Given a pulled state and a changed file, when `main(["state", "push", "--message",
    "backfill"])` runs, then it returns 0 and `origin`'s `bot-data` commit message is
    `backfill`; and when it runs again with no change, it returns 0 and `bot-data` is
    unchanged.
21. Given `BOT_STATE_BRANCH=other-data`, when `state pull` and `state push --message m` run,
    then the branch on `origin` is `other-data` and no `bot-data` branch is created.
22. Given the clone's `origin` remote removed, when `main(["state", "pull"])` runs, then it
    returns 1, stderr is exactly one line starting `state error: `, and stderr contains no
    `Traceback`; and when `main(["state", "push", "--message", "m"])` runs next (with the
    remote restored and a database file at `BOT_DB_PATH`), it also returns 1 with one
    `state error: ` line, and `origin`'s `bot-data` is unchanged.
23. Given the lease failure of criterion 9, when `main(["state", "push", "--message", "m"])`
    runs, then it returns 1, stderr is exactly one line starting `state error: `, and stderr
    contains no `Traceback`; and given `pull_state` monkeypatched in `nba_bot.cli` to raise
    `StatePullError("a\nb")`, `main(["state", "pull"])` prints exactly
    `state error: a b` plus one newline.
24. Given `main(["state"])`, when it runs, then it returns 2, prints the help or usage text
    to stderr, and constructs neither `Deps` nor a store; and `main(["state", "push"])`
    (no `--message`) returns 2.
25. Given injected `Deps` whose config has `db_path` under `tmp_path`, when
    `main(["state", "pull"], deps)` runs, then it uses that `db_path` and does not call
    `load_config` (monkeypatched to fail).
26. Given `nba_bot/ops/state_branch.py`, when its imports are scanned, then it imports no
    `sqlite3`, nothing from `nba_bot.storage` and no provider; and its only subprocess
    program is `git`.
27. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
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
before pulling creates an empty database that a later push would publish over the real one;
criteria 11 to 18 and 22 check that every failed or missing pull blocks the push.

## Effort

Medium (about 220 changed lines of code; still under the 400-line limit, so not split).
