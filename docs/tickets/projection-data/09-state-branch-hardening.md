# 09: State branch hardening (sha formats, full-ref fetch, `cat-file blob`, filesystem errors)

**Feature:** projection-data
**Status:** merged

> Cut from design revision R33 (section 2.5 "Pull and push rules" and "Filesystem errors";
> 7.5 R28 as amended and R33), which answers the ticket 06 reviewer's warnings. This ticket
> closes these docs/factory/warnings.md rows when it merges: projection-data/06
> `state_branch.py:127-137, 172` (lease accepts any revision), projection-data/06
> `state_branch.py:106, 109` (short-refspec fetch and `git show` of a directory), and
> projection-data/06 `state_branch.py:84-85, 115-119, 182; cli.py:233-243` (raw `OSError`).
> It runs after ticket 08 and **must merge into `feature/projection-data` before the feature
> merges into `main`**, so before the first real backfill run creates `bot-data`.

## Goal

`state pull` and `state push` can only act on the right data and always fail with one
`state error:` line: a lease only ever carries a full sha, a pull restores only the branch
(never a same-named tag) and only a file, and every filesystem failure becomes
`StatePullError` or `StatePushError` with nothing left behind.

## Scope

Design references: sections 2.5 ("Where things are", "`pull_state`, in this order" step 3,
"`push_state`" step 1, "Filesystem errors", "CLI"), 4.9, 4.10, and 7.5 R26 to R28 and R33.
No signature, CLI argument, `meta.json` key or message prefix changes (R33).

Ownership:

- **Builder-owned:** `nba_bot/ops/state_branch.py`; `tests/unit/test_state_branch.py` (new
  tests, plus the two edits to existing tests listed below).
- **Validator-owned:** a new `tests/integration/test_state_hardening_integration.py`, a new
  `tests/functional/test_state_hardening_criteria.py`, and helpers added to
  `tests/state_git_harness.py` if needed (for example a way to publish a commit whose
  `nba_bot.sqlite3` entry is a tree, and to create a tag on `origin`). Existing tests in
  `tests/integration/test_state_branch_integration.py`,
  `tests/functional/test_state_commands_criteria.py` and `tests/unit/test_cli_state.py`
  need no change (checked below); if one turns red, the validator stops and the ticket
  comes back to the TPM.

**State-branch safety rule (carried from ticket 06).** Every test runs `git` only against
throwaway repositories under the test's temporary directory (the `tests/state_git_harness.py`
setup or the unit test's own `Repos` under `tmp_path`): a bare `origin.git` on a file path,
clones of it, and the recording `git` wrapper. No test runs against this repository's real
`origin`, its real `bot-data` branch, or the network, and none sets git identity outside the
environment. Filesystem failures are made by monkeypatching the call that fails (for example
`Path.unlink`, `Path.mkdir`, `tempfile.mkstemp`, `os.fdopen`, `os.replace`, `Path.read_bytes`
or `Path.write_text` in `nba_bot.ops.state_branch`), not by changing permissions on real
directories (tests may run as root, where permissions do not stop writes).

**Existing tests that pin the current behaviour and must change** (builder-owned, both in
`tests/unit/test_state_branch.py`):

- `test_pull_when_branch_has_no_database_file_raises_keeps_old_file_and_leaves_no_temp_file`
  matches `^git show FETCH_HEAD:nba_bot.sqlite3 failed`; it changes to
  `^git cat-file blob FETCH_HEAD:nba_bot.sqlite3 failed`. Its other assertions stay.
- `test_pull_when_fetch_fails_raises_pull_error_for_fetch` fakes the fetch result with the
  command text `git fetch origin bot-data` and matches it. It would still pass (the fake
  supplies its own text), but it would then describe a command the module no longer runs;
  the fake's text and the `match` change to `git fetch origin refs/heads/bot-data`.

Checked and unaffected: every other test in `tests/unit/test_state_branch.py`,
`tests/unit/test_cli_state.py`, `tests/integration/test_state_branch_integration.py` and
`tests/functional/test_state_commands_criteria.py`. All `meta.json` files they write use
`null` or a real 40-character sha and a real 64-character sha256; the integration criterion
13 test matches no message text; `StateRepos.blob` in the harness uses `git show` only to
inspect `origin` and is test code, not the module.

Product changes, all in `nba_bot/ops/state_branch.py`:

1. **Sha formats (R33.1).** `_read_meta` refuses, with the existing
   `StatePushError("no state pull for <branch> in this checkout")` and before any git call,
   a `remote_sha` that is not `None` and not a `str` of exactly 40 characters from
   `0-9a-f`, and a `db_sha256` that is not `None` and not a `str` of exactly 64 characters
   from `0-9a-f`. In `pull_state`, the `git rev-parse FETCH_HEAD` output (stripped) must be
   40 lowercase hex characters, else `StatePullError`, the temporary file is not left
   behind, `db_path` is unchanged and no `meta.json` is written.
2. **Full ref on fetch (R33.2).** `git fetch origin refs/heads/<branch>`.
3. **`git cat-file blob` (R33.3).** `git cat-file blob FETCH_HEAD:<db_path.name>` replaces
   `git show FETCH_HEAD:<db_path.name>`.
4. **Filesystem errors (R33.4).** Every `OSError` inside `pull_state` (the `meta.json`
   unlink, the `mkdir`, the temporary file's creation, write and rename, reading the
   database to hash it, the `meta.json` write) is raised as `StatePullError` chained
   `from` it; inside `push_state` (reading the database to hash it, the `meta.json` rewrite
   after a push) as `StatePushError` chained `from` it. `tempfile.mkstemp` moves inside the
   cleanup `try`, so on any failure after it the descriptor is closed and the temporary
   file removed. If the `meta.json` rewrite after a successful push fails, the
   `StatePushError` message says the commit was pushed but not recorded and names the
   pushed commit's sha; the old `meta.json` is left as it was.

## Out of scope

- Warnings rows projection-data/06 `cli.py:138, 228, 240` (`_one_line` helper),
  `tests/unit/test_state_branch.py:433-435` (`user.useConfigOnly` in the identity test) and
  `tests/state_git_harness.py` (where shared helpers live). They are not part of R33 and stay
  open.
- SHA-256 object-id repositories (R33.1 notes GitHub uses SHA-1; no criterion covers
  SHA-256).
- Any change to `cli.py`, `meta.json`'s keys, the commit layout, the lease form or the
  workflows.

## Acceptance criteria

All criteria run on throwaway repositories under the test's temporary directory (the safety
rule above). "No git call" means the recording wrapper (or the unit `git_calls` fixture)
logged nothing during the call.

Sha formats (R33.1):

1. Given a database file at `db_path` and a `meta.json` with `"branch": "bot-data"`,
   `"db_sha256": null` and each of these `remote_sha` values: `"FETCH_HEAD"`,
   `"refs/heads/bot-data"`, `"HEAD"`, a 7-character prefix of a real commit sha, the real
   40-character sha in upper case, a 39-character and a 41-character hex string, `0`,
   `false`, `true` and `["<real sha>"]`, when `push_state(work, "bot-data", db, "m")`
   runs, then each raises `StatePushError` with the message exactly
   `no state pull for bot-data in this checkout`, no git call is made, and `origin`'s
   `bot-data` is unchanged.
2. Given a `meta.json` with `"remote_sha": null` and each of these `db_sha256` values: a
   63- and a 65-character hex string, the real sha256 in upper case, `"abc"`, `0` and
   `false`, when `push_state` runs, then each raises `StatePushError` with that same
   message and no git call is made.
3. Given `origin` with `bot-data` at commit S, a different commit T pushed to `bot-data` by
   another clone after `work` pulled S, and `work`'s `meta.json` then hand-edited to
   `"remote_sha": "FETCH_HEAD"` (with `FETCH_HEAD` in `work` pointing at T after a fetch,
   the case the reviewer reproduced), when `push_state` runs on a changed database, then it
   raises `StatePushError`, no git call is made, and `origin`'s `bot-data` is still T.
4. Given a successful pull and a changed database (so `meta.json` holds a real 40-character
   `remote_sha` and 64-character `db_sha256`), when `push_state` runs, then it returns
   `True` and `origin`'s `bot-data` is the new commit (the format check accepts what the
   module writes); and given a pull that found no branch (`remote_sha` `null`), the first
   push still creates the branch.
5. Given a unit test where `_git` is wrapped so that `rev-parse FETCH_HEAD` returns
   `FETCH_HEAD\n` (and separately a 7-character sha, and the real sha in upper case) while
   every other call runs for real, and a local database file with known bytes, when
   `pull_state` runs against a `bot-data` branch, then it raises `StatePullError`,
   `db_path` still holds the known bytes, no `meta.json` exists, and the database's
   directory holds no file other than `db_path`.

Full ref and `cat-file blob` (R33.2, R33.3):

6. Given `origin` with a branch `bot-data` whose `nba_bot.sqlite3` holds V1 and a tag
   `bot-data` on a different commit whose `nba_bot.sqlite3` holds V2, when `pull_state`
   runs, then `db_path` holds V1, the returned `remote_sha` equals the branch's sha (not the
   tag's), and the logged fetch call's arguments are exactly
   `["fetch", "origin", "refs/heads/bot-data"]`.
7. Given `origin`'s `bot-data` commit whose `nba_bot.sqlite3` entry is a directory (a tree
   holding one file), and a local database file with known bytes, when `pull_state` runs,
   then it raises `StatePullError` whose message starts with
   `git cat-file blob FETCH_HEAD:nba_bot.sqlite3 failed`, `db_path` still holds the known
   bytes, no `meta.json` exists, and the database's directory holds no other file.
8. Given a normal `bot-data` branch, when `pull_state` runs, then the logged git calls
   include `["cat-file", "blob", "FETCH_HEAD:nba_bot.sqlite3"]` and no call whose first
   argument is `show`.

Filesystem errors in `pull_state` (R33.4; unit tests with the failing call monkeypatched in
`nba_bot.ops.state_branch`, each raising `PermissionError("denied")`):

9. Given each of these failing calls in turn: the `meta.json` unlink, the `mkdir` of the
   database directory, `tempfile.mkstemp`, `os.fdopen`, `os.replace`, the read of the
   database for hashing, and the `meta.json` write, when `pull_state` runs (against a
   `bot-data` branch for the fetch-path calls, and against no branch for the `meta.json`
   write), then it raises `StatePullError` (never a bare `OSError`) whose `__cause__` is
   that `PermissionError`.
10. Given `os.fdopen` raising after `tempfile.mkstemp` succeeded (the test wraps `mkstemp` to
    record the descriptor and path), when `pull_state` raises, then the recorded descriptor
    is closed (`os.fstat(fd)` raises `OSError`), the temporary file does not exist, and
    `db_path` holds its previous bytes; and the same holds when `os.replace` raises.
11. Given each failing call of criterion 9 other than the `meta.json` unlink, when
    `pull_state` raises, then no `meta.json` exists afterwards (a failed pull never leaves
    one); and given the unlink itself failing, `pull_state` raises before any git call.

Filesystem errors in `push_state` (R33.4):

12. Given a valid `meta.json` and the read of the database for hashing raising
    `PermissionError("denied")`, when `push_state` runs, then it raises `StatePushError`
    whose `__cause__` is that error, and no git call is made.
13. Given a pulled state, a changed database and the `meta.json` rewrite after the push
    raising `PermissionError("denied")`, when `push_state` runs, then it raises
    `StatePushError` whose message contains `pushed but not recorded` and the new commit's
    full sha (equal to `origin`'s `bot-data` after the call), whose `__cause__` is that
    error; the `meta.json` on disk is byte-for-byte the one from before the call; and when
    the rewrite is then allowed again, the database changed once more and `push_state` run
    again, it raises `StatePushError` (the old `meta.json`'s lease fails) and `origin`'s
    `bot-data` is still the commit from the first call.

CLI one-line contract (validator functional; `main` in the throwaway clone, as in
`tests/functional/test_state_commands_criteria.py`):

14. Given `Path.mkdir` in `nba_bot.ops.state_branch` raising `PermissionError("no\nway")`,
    when `main(["state", "pull"])` runs, then it returns 1, stderr is exactly one line that
    starts with `state error: ` and contains no line break from the message, and stderr has
    no `Traceback`; and given the database read raising `PermissionError` during
    `main(["state", "push", "--message", "m"])` after a successful pull, it also returns 1
    with exactly one `state error: ` line and no `Traceback`.
15. Given a hand-edited `meta.json` with `"remote_sha": "FETCH_HEAD"`, when
    `main(["state", "push", "--message", "m"])` runs, then it returns 1, stderr is exactly
    `state error: no state pull for bot-data in this checkout` plus one newline, and
    `origin`'s `bot-data` is unchanged.

Unchanged behaviour and gates:

16. Given the existing state tests in `tests/integration/test_state_branch_integration.py`,
    `tests/functional/test_state_commands_criteria.py`, `tests/unit/test_cli_state.py` and
    `tests/unit/test_state_branch.py` (with the two edits named in Scope), when they run on
    this branch, then all pass, and `git diff` of the pull request shows no change to the
    first three files.
17. Given `nba_bot/ops/state_branch.py`, when its public names are read, then
    `pull_state`, `push_state`, `StateMeta`, `StatePullError` and `StatePushError` have the
    same signatures and fields as on `feature/projection-data` before this ticket, and the
    module still imports no `sqlite3`, nothing from `nba_bot.storage` and no provider.
18. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

06 (the module it hardens). Runs after 08 (order only; no shared file). Must merge before
`feature/projection-data` merges into `main`.

## Files likely touched

- `nba_bot/ops/state_branch.py`
- Builder: `tests/unit/test_state_branch.py`
- Validator: `tests/integration/test_state_hardening_integration.py` (new),
  `tests/functional/test_state_hardening_criteria.py` (new), `tests/state_git_harness.py`
  (helpers only, if needed)

## Blast radius

This module guards the only copy of the bot's history. A format check that is too strict
refuses every real push (criterion 4 guards against that); one that is too loose lets a
hand-edited or corrupted `meta.json` overwrite another writer's commit. A fetch or read that
restores the wrong object silently rolls the database back. A cleanup path that deletes the
wrong file could remove the local database; criteria 5, 7 and 10 check that `db_path` keeps
its bytes on every failure.

## Effort

Small (about 50 changed lines of code; the design estimates about 40).
