"""Unit tests for pull_state and push_state, against throwaway repositories in tmp_path."""

import hashlib
import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from nba_bot.ops import state_branch
from nba_bot.ops.state_branch import (
    StateMeta,
    StatePullError,
    StatePushError,
    pull_state,
    push_state,
)

BRANCH = "bot-data"
DB_BYTES = b"first database bytes"


@pytest.fixture(autouse=True)
def git_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No user git identity or config: only the environment, never a global config."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in (
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
    ):
        monkeypatch.delenv(name, raising=False)


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = {
        "GIT_AUTHOR_NAME": "setup",
        "GIT_AUTHOR_EMAIL": "setup@example.invalid",
        "GIT_COMMITTER_NAME": "setup",
        "GIT_COMMITTER_EMAIL": "setup@example.invalid",
    }
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
        env={**os.environ, **env},
    )


class Repos:
    def __init__(self, root: Path) -> None:
        self.origin = root / "origin.git"
        self.work = root / "work"
        subprocess.run(["git", "init", "-q", "--bare", str(self.origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.work)], check=True)
        (self.work / "README").write_text("x")
        git(self.work, "add", "README")
        git(self.work, "commit", "-q", "-m", "init")
        git(self.work, "remote", "add", "origin", str(self.origin))
        self.db = self.work / "state" / "nba_bot.sqlite3"
        self.meta = self.work / "state" / "meta.json"

    def remote_sha(self) -> str | None:
        done = git(self.origin, "rev-parse", "--verify", "-q", f"refs/heads/{BRANCH}", check=False)
        return done.stdout.strip() or None

    def publish(self, content: bytes, name: str = "nba_bot.sqlite3") -> str:
        """Create or replace bot-data on origin from another clone (as another run would)."""
        other = self.work.parent / f"other{len(list(self.work.parent.iterdir()))}"
        subprocess.run(["git", "init", "-q", "-b", "x", str(other)], check=True)
        (other / name).write_bytes(content)
        git(other, "add", name)
        git(other, "commit", "-q", "-m", "other")
        git(other, "push", "-q", "--force", str(self.origin), f"HEAD:refs/heads/{BRANCH}")
        return git(other, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def repos(tmp_path: Path) -> Repos:
    return Repos(tmp_path / "r")


@pytest.fixture
def git_calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record the arguments of every git call the module makes, then run it for real."""
    calls: list[list[str]] = []
    real = state_branch._git

    def recording(
        repo_dir: Path,
        args: list[str],
        stdin: str | None = None,
        env: dict[str, str] | None = None,
    ) -> state_branch._Result:
        calls.append(list(args))
        return real(repo_dir, args, stdin, env)

    monkeypatch.setattr(state_branch, "_git", recording)
    return calls


def read_meta(path: Path) -> object:
    return json.loads(path.read_text())


def pulled_with_db(repos: Repos, content: bytes = DB_BYTES) -> StateMeta:
    """Pull with no branch, write a database."""
    meta = pull_state(repos.work, BRANCH, repos.db)
    repos.db.write_bytes(content)
    return meta


# ---- pull_state ----


def test_pull_without_branch_returns_empty_meta_writes_null_meta_and_no_database(
    repos: Repos,
) -> None:
    assert pull_state(repos.work, BRANCH, repos.db) == StateMeta(None, None)
    assert not repos.db.exists()
    assert read_meta(repos.meta) == {"branch": BRANCH, "remote_sha": None, "db_sha256": None}


def test_pull_with_branch_writes_exact_bytes_meta_and_leaves_no_temporary_file(
    repos: Repos,
) -> None:
    sha = repos.publish(DB_BYTES)
    digest = hashlib.sha256(DB_BYTES).hexdigest()
    assert pull_state(repos.work, BRANCH, repos.db) == StateMeta(sha, digest)
    assert repos.db.read_bytes() == DB_BYTES
    assert read_meta(repos.meta) == {"branch": BRANCH, "remote_sha": sha, "db_sha256": digest}
    assert sorted(p.name for p in repos.db.parent.iterdir()) == ["meta.json", "nba_bot.sqlite3"]


def test_pull_replaces_an_existing_local_database_with_the_branch_bytes(repos: Repos) -> None:
    repos.publish(DB_BYTES)
    repos.db.parent.mkdir()
    repos.db.write_bytes(b"stale local")
    pull_state(repos.work, BRANCH, repos.db)
    assert repos.db.read_bytes() == DB_BYTES


def test_pull_creates_the_database_directory(repos: Repos) -> None:
    deep = repos.work / "a" / "b" / "db.sqlite3"
    pull_state(repos.work, BRANCH, deep)
    assert (deep.parent / "meta.json").is_file()


def test_pull_deletes_an_old_meta_before_any_git_call(
    repos: Repos, monkeypatch: pytest.MonkeyPatch
) -> None:
    repos.db.parent.mkdir()
    repos.meta.write_text("old")
    seen: list[bool] = []
    real = state_branch._git

    def spy(
        repo_dir: Path,
        args: list[str],
        stdin: str | None = None,
        env: dict[str, str] | None = None,
    ) -> state_branch._Result:
        seen.append(repos.meta.exists())
        return real(repo_dir, args, stdin, env)

    monkeypatch.setattr(state_branch, "_git", spy)
    pull_state(repos.work, BRANCH, repos.db)
    assert seen[0] is False
    assert len(seen) == 1


def test_pull_with_no_origin_raises_naming_ls_remote_and_leaves_no_meta_and_db_unchanged(
    repos: Repos,
) -> None:
    pull_state(repos.work, BRANCH, repos.db)
    repos.db.write_bytes(b"keep me")
    git(repos.work, "remote", "remove", "origin")
    with pytest.raises(StatePullError, match=r"^git ls-remote .* failed \(exit 128\): .+"):
        pull_state(repos.work, BRANCH, repos.db)
    assert not repos.meta.exists()
    assert repos.db.read_bytes() == b"keep me"


def test_pull_with_unreachable_origin_raises_instead_of_reading_no_branch(
    repos: Repos, tmp_path: Path
) -> None:
    git(repos.work, "remote", "set-url", "origin", str(tmp_path / "does-not-exist"))
    with pytest.raises(StatePullError, match=r"^git ls-remote .* failed \(exit 128\)"):
        pull_state(repos.work, BRANCH, repos.db)
    assert not repos.meta.exists()


def test_pull_when_git_cannot_run_raises_pull_error_with_the_os_message(
    repos: Repos, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(*a: object, **k: object) -> None:
        raise FileNotFoundError("git not found")

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(
        StatePullError,
        match=r"^git ls-remote --exit-code --heads origin refs/heads/bot-data failed "
        r"\(exit -1\): git not found$",
    ):
        pull_state(repos.work, BRANCH, repos.db)


def test_pull_when_branch_has_no_database_file_raises_keeps_old_file_and_leaves_no_temp_file(
    repos: Repos,
) -> None:
    repos.publish(b"other", name="other.bin")
    repos.db.parent.mkdir()
    repos.db.write_bytes(b"known")
    with pytest.raises(StatePullError, match=r"^git show FETCH_HEAD:nba_bot.sqlite3 failed"):
        pull_state(repos.work, BRANCH, repos.db)
    assert repos.db.read_bytes() == b"known"
    assert not repos.meta.exists()
    assert [p.name for p in repos.db.parent.iterdir()] == ["nba_bot.sqlite3"]


def test_pull_when_fetch_fails_raises_pull_error_for_fetch(
    repos: Repos, monkeypatch: pytest.MonkeyPatch
) -> None:
    repos.publish(DB_BYTES)
    real = state_branch._git

    def fail_fetch(repo_dir: Path, args: list[str], *a: object, **k: object) -> object:
        if args[0] == "fetch":
            return state_branch._Result("git fetch origin bot-data", 1, b"", "boom\n")
        return real(repo_dir, args)

    monkeypatch.setattr(state_branch, "_git", fail_fetch)
    with pytest.raises(
        StatePullError, match=r"^git fetch origin bot-data failed \(exit 1\): boom$"
    ):
        pull_state(repos.work, BRANCH, repos.db)
    assert not repos.meta.exists()
    assert not repos.db.exists()


def test_pull_without_branch_but_with_a_local_database_raises_and_keeps_the_file(
    repos: Repos,
) -> None:
    repos.db.parent.mkdir()
    repos.db.write_bytes(b"local")
    with pytest.raises(
        StatePullError,
        match=r"^local database exists but bot-data does not; move it away first$",
    ):
        pull_state(repos.work, BRANCH, repos.db)
    assert repos.db.read_bytes() == b"local"
    assert not repos.meta.exists()


# ---- push_state ----


def test_push_without_meta_raises_and_makes_no_git_call(
    repos: Repos, git_calls: list[list[str]]
) -> None:
    repos.db.parent.mkdir()
    repos.db.write_bytes(DB_BYTES)
    with pytest.raises(StatePushError, match=r"^no state pull for bot-data in this checkout$"):
        push_state(repos.work, BRANCH, repos.db, "m")
    assert git_calls == []


@pytest.mark.parametrize(
    "meta_text",
    [
        json.dumps({"branch": "other-data", "remote_sha": None, "db_sha256": None}),
        "{not json",
        json.dumps({"branch": BRANCH, "remote_sha": None}),
        json.dumps({"branch": BRANCH, "db_sha256": None}),
        json.dumps([BRANCH]),
    ],
    ids=["other-branch", "invalid-json", "no-db_sha256", "no-remote_sha", "not-an-object"],
)
def test_push_with_unusable_meta_raises_and_makes_no_git_call(
    repos: Repos, git_calls: list[list[str]], meta_text: str
) -> None:
    repos.db.parent.mkdir()
    repos.db.write_bytes(DB_BYTES)
    repos.meta.write_text(meta_text)
    with pytest.raises(StatePushError, match=r"^no state pull for bot-data in this checkout$"):
        push_state(repos.work, BRANCH, repos.db, "m")
    assert git_calls == []


@pytest.mark.parametrize("with_branch", [True, False], ids=["branch-existed", "no-branch"])
def test_push_with_no_database_file_raises_and_makes_no_git_call(
    repos: Repos, git_calls: list[list[str]], with_branch: bool
) -> None:
    if with_branch:
        repos.publish(DB_BYTES)
    pull_state(repos.work, BRANCH, repos.db)
    repos.db.unlink(missing_ok=True)
    calls_before = len(git_calls)
    before = repos.remote_sha()
    with pytest.raises(StatePushError, match=r"^no database to push$"):
        push_state(repos.work, BRANCH, repos.db, "m")
    assert len(git_calls) == calls_before
    assert repos.remote_sha() == before


def test_push_of_an_unchanged_database_returns_false_makes_no_git_call_and_keeps_remote(
    repos: Repos, git_calls: list[list[str]]
) -> None:
    sha = repos.publish(DB_BYTES)
    pull_state(repos.work, BRANCH, repos.db)
    calls_before = len(git_calls)
    assert push_state(repos.work, BRANCH, repos.db, "m") is False
    assert len(git_calls) == calls_before
    assert repos.remote_sha() == sha


def test_first_push_makes_one_parentless_nba_bot_commit_with_one_blob_and_updates_meta(
    repos: Repos,
) -> None:
    pulled_with_db(repos)
    assert push_state(repos.work, BRANCH, repos.db, "first") is True
    sha = repos.remote_sha()
    assert sha is not None
    show = git(repos.origin, "show", "-s", "--format=%P|%an|%ae|%cn|%ce|%s", sha).stdout
    email = "nba-bot@users.noreply.github.com"
    assert show == f"|nba-bot|{email}|nba-bot|{email}|first\n"
    tree = git(repos.origin, "ls-tree", sha).stdout.split()
    assert tree[:3] == ["100644", "blob", tree[2]] and tree[3:] == ["nba_bot.sqlite3"]
    assert len(tree) == 4
    blob = subprocess.run(
        ["git", "show", f"{sha}:nba_bot.sqlite3"], cwd=repos.origin, capture_output=True, check=True
    ).stdout
    assert blob == DB_BYTES
    assert read_meta(repos.meta) == {
        "branch": BRANCH,
        "remote_sha": sha,
        "db_sha256": hashlib.sha256(DB_BYTES).hexdigest(),
    }


def test_push_with_no_branch_found_uses_the_empty_lease_and_never_a_plain_push(
    repos: Repos, git_calls: list[list[str]]
) -> None:
    pulled_with_db(repos)
    push_state(repos.work, BRANCH, repos.db, "m")
    pushes = [c for c in git_calls if c[0] == "push"]
    assert len(pushes) == 1
    assert pushes[0][:3] == ["push", "--force-with-lease=refs/heads/bot-data:", "origin"]
    assert pushes[0][3] == f"{repos.remote_sha()}:refs/heads/bot-data"
    assert len(pushes[0]) == 4


def test_push_with_a_pulled_sha_leases_on_that_sha(
    repos: Repos, git_calls: list[list[str]]
) -> None:
    sha = repos.publish(DB_BYTES)
    pull_state(repos.work, BRANCH, repos.db)
    repos.db.write_bytes(b"changed")
    push_state(repos.work, BRANCH, repos.db, "m")
    pushes = [c for c in git_calls if c[0] == "push"]
    assert [c[1] for c in pushes] == [f"--force-with-lease=refs/heads/bot-data:{sha}"]


def test_push_when_another_run_pushed_since_the_pull_raises_and_keeps_their_commit_and_meta(
    repos: Repos,
) -> None:
    repos.publish(DB_BYTES)
    pull_state(repos.work, BRANCH, repos.db)
    meta_before = repos.meta.read_text()
    repos.db.write_bytes(b"mine")
    theirs = repos.publish(b"theirs")
    with pytest.raises(StatePushError, match=r"^git push --force-with-lease=.* failed"):
        push_state(repos.work, BRANCH, repos.db, "m")
    assert repos.remote_sha() == theirs
    assert repos.meta.read_text() == meta_before


def test_push_when_a_branch_appeared_after_a_no_branch_pull_raises_and_keeps_it(
    repos: Repos,
) -> None:
    pulled_with_db(repos)
    theirs = repos.publish(b"theirs")
    with pytest.raises(StatePushError):
        push_state(repos.work, BRANCH, repos.db, "m")
    assert repos.remote_sha() == theirs


def test_second_push_after_a_push_is_a_no_op_and_a_changed_third_keeps_one_commit(
    repos: Repos, git_calls: list[list[str]]
) -> None:
    pulled_with_db(repos)
    assert push_state(repos.work, BRANCH, repos.db, "one") is True
    calls = len(git_calls)
    assert push_state(repos.work, BRANCH, repos.db, "again") is False
    assert len(git_calls) == calls
    repos.db.write_bytes(b"third")
    assert push_state(repos.work, BRANCH, repos.db, "three") is True
    assert git(repos.origin, "rev-list", "--count", BRANCH).stdout == "1\n"
    assert git(repos.origin, "show", f"{BRANCH}:nba_bot.sqlite3").stdout == "third"


def test_pull_and_push_leave_head_branches_status_and_main_unchanged(repos: Repos) -> None:
    def snapshot() -> list[str]:
        return [
            git(repos.work, *args).stdout
            for args in (
                ("rev-parse", "HEAD"),
                ("branch", "--show-current"),
                ("branch", "--list"),
                ("status", "--porcelain"),
                ("rev-parse", "main"),
            )
        ]

    (repos.work / ".gitignore").write_text("state/\n")
    git(repos.work, "add", ".gitignore")
    git(repos.work, "commit", "-q", "-m", "ignore")
    before = snapshot()
    pulled_with_db(repos)
    push_state(repos.work, BRANCH, repos.db, "m")
    pull_state(repos.work, BRANCH, repos.db)
    assert snapshot() == before


def test_push_succeeds_without_any_git_identity_in_a_home_or_config(repos: Repos) -> None:
    pulled_with_db(repos)
    assert push_state(repos.work, BRANCH, repos.db, "m") is True


def test_push_message_with_a_leading_dash_is_the_commit_message(repos: Repos) -> None:
    pulled_with_db(repos)
    push_state(repos.work, BRANCH, repos.db, "-x message")
    assert git(repos.origin, "show", "-s", "--format=%s", BRANCH).stdout == "-x message\n"


def test_push_when_a_git_plumbing_step_fails_raises_push_error_and_pushes_nothing(
    repos: Repos, monkeypatch: pytest.MonkeyPatch
) -> None:
    pulled_with_db(repos)
    real: Callable[..., object] = state_branch._git

    def fail_mktree(repo_dir: Path, args: list[str], *a: object, **k: object) -> object:
        if args[0] == "mktree":
            return state_branch._Result("git mktree", 128, b"", "bad\nlast line\n")
        return real(repo_dir, args, *a, **k)

    monkeypatch.setattr(state_branch, "_git", fail_mktree)
    with pytest.raises(StatePushError, match=r"^git mktree failed \(exit 128\): last line$"):
        push_state(repos.work, BRANCH, repos.db, "m")
    assert repos.remote_sha() is None
