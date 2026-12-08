"""Unit tests for pull_state and push_state, against throwaway repositories in tmp_path."""

import hashlib
import json
import os
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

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
    with pytest.raises(
        StatePullError, match=r"^git cat-file blob FETCH_HEAD:nba_bot.sqlite3 failed"
    ):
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
            return state_branch._Result("git fetch origin refs/heads/bot-data", 1, b"", "boom\n")
        return real(repo_dir, args)

    monkeypatch.setattr(state_branch, "_git", fail_fetch)
    with pytest.raises(
        StatePullError, match=r"^git fetch origin refs/heads/bot-data failed \(exit 1\): boom$"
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


# ---- R33 hardening (ticket projection-data/09) ----
#
# Sample data labels: SHA_A and SHA_B below are hand-made 40-character values and
# DIGEST_A a hand-made 64-character value, used only where no real commit is needed.

SHA_A = "a" * 40
DIGEST_A = "b" * 64


def real_sha_state(repos: Repos) -> str:
    """Publish and pull a real commit, then change the database; return the real sha."""
    sha = repos.publish(DB_BYTES)
    pull_state(repos.work, BRANCH, repos.db)
    repos.db.write_bytes(b"changed")
    return sha


def write_meta_file(repos: Repos, remote_sha: object, db_sha256: object) -> None:
    repos.meta.write_text(
        json.dumps({"branch": BRANCH, "remote_sha": remote_sha, "db_sha256": db_sha256})
    )


BAD_REMOTE_SHAS: dict[str, Callable[[str], object]] = {
    "FETCH_HEAD": lambda sha: "FETCH_HEAD",
    "full-ref": lambda sha: "refs/heads/bot-data",
    "HEAD": lambda sha: "HEAD",
    "7-char-prefix": lambda sha: sha[:7],
    "upper-case": lambda sha: sha.upper(),
    "39-chars": lambda sha: sha[:39],
    "41-chars": lambda sha: sha + "a",
    "zero": lambda sha: 0,
    "false": lambda sha: False,
    "true": lambda sha: True,
    "list": lambda sha: [sha],
}


@pytest.mark.parametrize("make", BAD_REMOTE_SHAS.values(), ids=BAD_REMOTE_SHAS.keys())
def test_push_with_a_malformed_remote_sha_raises_makes_no_git_call_and_keeps_remote(
    repos: Repos, git_calls: list[list[str]], make: Callable[[str], object]
) -> None:
    sha = real_sha_state(repos)
    write_meta_file(repos, make(sha), None)
    calls_before = len(git_calls)
    with pytest.raises(StatePushError, match=r"^no state pull for bot-data in this checkout$"):
        push_state(repos.work, BRANCH, repos.db, "m")
    assert len(git_calls) == calls_before
    assert repos.remote_sha() == sha


BAD_DIGESTS: dict[str, object] = {
    "63-chars": "b" * 63,
    "65-chars": "b" * 65,
    "upper-case": "B" * 64,
    "abc": "abc",
    "zero": 0,
    "false": False,
}


@pytest.mark.parametrize("bad", BAD_DIGESTS.values(), ids=BAD_DIGESTS.keys())
def test_push_with_a_malformed_db_sha256_raises_and_makes_no_git_call(
    repos: Repos, git_calls: list[list[str]], bad: object
) -> None:
    repos.db.parent.mkdir()
    repos.db.write_bytes(DB_BYTES)
    write_meta_file(repos, None, bad)
    with pytest.raises(StatePushError, match=r"^no state pull for bot-data in this checkout$"):
        push_state(repos.work, BRANCH, repos.db, "m")
    assert git_calls == []


def test_push_with_fetch_head_edited_into_meta_cannot_overwrite_a_newer_commit(
    repos: Repos, git_calls: list[list[str]]
) -> None:
    real_sha_state(repos)
    theirs = repos.publish(b"theirs")
    git(repos.work, "fetch", "origin", f"refs/heads/{BRANCH}")  # FETCH_HEAD now points at theirs
    write_meta_file(repos, "FETCH_HEAD", hashlib.sha256(DB_BYTES).hexdigest())
    calls_before = len(git_calls)
    with pytest.raises(StatePushError):
        push_state(repos.work, BRANCH, repos.db, "m")
    assert len(git_calls) == calls_before
    assert repos.remote_sha() == theirs


def test_push_accepts_the_real_40_and_64_character_values_the_pull_wrote(repos: Repos) -> None:
    sha = real_sha_state(repos)
    meta = read_meta(repos.meta)
    assert isinstance(meta, dict) and meta["remote_sha"] == sha
    assert push_state(repos.work, BRANCH, repos.db, "m") is True
    assert repos.remote_sha() not in (None, sha)


def test_first_push_after_a_no_branch_pull_still_creates_the_branch(repos: Repos) -> None:
    pulled_with_db(repos)
    assert read_meta(repos.meta) == {"branch": BRANCH, "remote_sha": None, "db_sha256": None}
    assert push_state(repos.work, BRANCH, repos.db, "m") is True
    assert repos.remote_sha() is not None


FAKE_REV_PARSE: dict[str, Callable[[str], str]] = {
    "name": lambda sha: "FETCH_HEAD\n",
    "7-chars": lambda sha: sha[:7] + "\n",
    "upper-case": lambda sha: sha.upper() + "\n",
}


@pytest.mark.parametrize("fake", FAKE_REV_PARSE.values(), ids=FAKE_REV_PARSE.keys())
def test_pull_with_a_malformed_rev_parse_result_raises_and_leaves_only_the_old_database(
    repos: Repos, monkeypatch: pytest.MonkeyPatch, fake: Callable[[str], str]
) -> None:
    repos.publish(DB_BYTES)
    repos.db.parent.mkdir()
    repos.db.write_bytes(b"known")
    real = state_branch._git

    def wrapped(
        repo_dir: Path,
        args: list[str],
        stdin: str | None = None,
        env: dict[str, str] | None = None,
    ) -> state_branch._Result:
        done = real(repo_dir, args, stdin, env)
        if args == ["rev-parse", "FETCH_HEAD"]:
            text = fake(done.stdout.decode().strip())
            return state_branch._Result(done.command, 0, text.encode(), "")
        return done

    monkeypatch.setattr(state_branch, "_git", wrapped)
    with pytest.raises(StatePullError):
        pull_state(repos.work, BRANCH, repos.db)
    assert repos.db.read_bytes() == b"known"
    assert not repos.meta.exists()
    assert [p.name for p in repos.db.parent.iterdir()] == ["nba_bot.sqlite3"]


def test_pull_restores_the_branch_and_never_a_same_named_tag(
    repos: Repos, git_calls: list[list[str]]
) -> None:
    branch_sha = repos.publish(b"V1")
    other = repos.work.parent / "tagger"
    subprocess.run(["git", "init", "-q", "-b", "x", str(other)], check=True)
    (other / "nba_bot.sqlite3").write_bytes(b"V2")
    git(other, "add", "nba_bot.sqlite3")
    git(other, "commit", "-q", "-m", "tagged")
    git(other, "push", "-q", str(repos.origin), f"HEAD:refs/tags/{BRANCH}")
    meta = pull_state(repos.work, BRANCH, repos.db)
    assert repos.db.read_bytes() == b"V1"
    assert meta.remote_sha == branch_sha
    assert [c for c in git_calls if c[0] == "fetch"] == [["fetch", "origin", "refs/heads/bot-data"]]


def test_pull_when_the_database_entry_is_a_directory_raises_and_keeps_the_old_file(
    repos: Repos,
) -> None:
    other = repos.work.parent / "treemaker"
    subprocess.run(["git", "init", "-q", "-b", "x", str(other)], check=True)
    (other / "nba_bot.sqlite3").mkdir()
    (other / "nba_bot.sqlite3" / "inner").write_bytes(b"inner")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "tree")
    git(other, "push", "-q", str(repos.origin), f"HEAD:refs/heads/{BRANCH}")
    repos.db.parent.mkdir()
    repos.db.write_bytes(b"known")
    with pytest.raises(
        StatePullError, match=r"^git cat-file blob FETCH_HEAD:nba_bot.sqlite3 failed"
    ):
        pull_state(repos.work, BRANCH, repos.db)
    assert repos.db.read_bytes() == b"known"
    assert not repos.meta.exists()
    assert [p.name for p in repos.db.parent.iterdir()] == ["nba_bot.sqlite3"]


def test_pull_reads_the_database_with_cat_file_blob_and_never_git_show(
    repos: Repos, git_calls: list[list[str]]
) -> None:
    repos.publish(DB_BYTES)
    pull_state(repos.work, BRANCH, repos.db)
    assert ["cat-file", "blob", "FETCH_HEAD:nba_bot.sqlite3"] in git_calls
    assert all(call[0] != "show" for call in git_calls)


# Filesystem failures, one per call R33 names. Each installer makes that call raise
# PermissionError("denied") and returns the error so the test can check the cause.


def _fail_meta_unlink(monkeypatch: pytest.MonkeyPatch, error: OSError) -> None:
    real = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "meta.json":
            raise error
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)


def _fail_call(target: object, name: str) -> Callable[[pytest.MonkeyPatch, OSError], None]:
    def install(monkeypatch: pytest.MonkeyPatch, error: OSError) -> None:
        def boom(*a: object, **k: object) -> None:
            raise error

        monkeypatch.setattr(target, name, boom)

    return install


FS_FAILURES: dict[str, Callable[[pytest.MonkeyPatch, OSError], None]] = {
    "meta-unlink": _fail_meta_unlink,
    "mkdir": _fail_call(Path, "mkdir"),
    "mkstemp": _fail_call(tempfile, "mkstemp"),
    "fdopen": _fail_call(os, "fdopen"),
    "replace": _fail_call(os, "replace"),
    "hash-read": _fail_call(Path, "read_bytes"),
}


@pytest.mark.parametrize("name", list(FS_FAILURES))
def test_pull_turns_each_filesystem_failure_into_a_chained_pull_error_with_no_meta(
    repos: Repos,
    git_calls: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    repos.publish(DB_BYTES)
    repos.db.parent.mkdir()
    repos.db.write_bytes(b"known")
    repos.meta.write_text("old")
    error = PermissionError("denied")
    FS_FAILURES[name](monkeypatch, error)
    with pytest.raises(StatePullError) as raised:
        pull_state(repos.work, BRANCH, repos.db)
    assert raised.value.__cause__ is error
    assert not repos.meta.exists() or name == "meta-unlink"
    if name == "meta-unlink":
        assert git_calls == []


def test_pull_turns_a_failed_meta_write_into_a_chained_pull_error_and_leaves_no_meta(
    repos: Repos, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = PermissionError("denied")
    _fail_call(os, "replace")(monkeypatch, error)
    with pytest.raises(StatePullError) as raised:
        pull_state(repos.work, BRANCH, repos.db)
    assert raised.value.__cause__ is error
    assert not repos.meta.exists()


@pytest.mark.parametrize("failing", ["fdopen", "replace"])
def test_pull_closes_the_descriptor_and_removes_the_temp_file_when_writing_fails(
    repos: Repos, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    repos.publish(DB_BYTES)
    repos.db.parent.mkdir()
    repos.db.write_bytes(b"known")
    seen: list[tuple[int, str]] = []
    real_mkstemp = tempfile.mkstemp

    def recording(*a: object, **k: object) -> tuple[int, str]:
        fd, name = real_mkstemp(*a, **k)  # type: ignore[call-overload]
        seen.append((fd, name))
        return fd, name

    monkeypatch.setattr(tempfile, "mkstemp", recording)
    _fail_call(os, failing)(monkeypatch, PermissionError("denied"))
    with pytest.raises(StatePullError):
        pull_state(repos.work, BRANCH, repos.db)
    assert len(seen) == 1
    fd, name = seen[0]
    with pytest.raises(OSError):
        os.fstat(fd)
    assert not Path(name).exists()
    assert repos.db.read_bytes() == b"known"


def test_push_turns_a_failed_database_read_into_a_chained_push_error_with_no_git_call(
    repos: Repos, git_calls: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    pulled_with_db(repos)
    error = PermissionError("denied")
    _fail_call(Path, "read_bytes")(monkeypatch, error)
    with pytest.raises(StatePushError) as raised:
        push_state(repos.work, BRANCH, repos.db, "m")
    assert raised.value.__cause__ is error
    assert [c for c in git_calls if c[0] == "push"] == []


def test_push_whose_meta_rewrite_fails_reports_the_pushed_sha_and_keeps_the_old_meta(
    repos: Repos, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_sha_state(repos)
    meta_before = repos.meta.read_bytes()
    error = PermissionError("denied")
    with monkeypatch.context() as patch:
        _fail_call(os, "replace")(patch, error)
        with pytest.raises(StatePushError, match=r"pushed but not recorded") as raised:
            push_state(repos.work, BRANCH, repos.db, "m")
    first = repos.remote_sha()
    assert first is not None and first in str(raised.value)
    assert raised.value.__cause__ is error
    assert repos.meta.read_bytes() == meta_before
    repos.db.write_bytes(b"changed again")
    with pytest.raises(StatePushError):
        push_state(repos.work, BRANCH, repos.db, "m")
    assert repos.remote_sha() == first


class _HalfWriter:
    """Wrap a binary file so a write stores half the bytes, then raises."""

    def __init__(self, inner: BinaryIO, error: OSError) -> None:
        self.inner = inner
        self.error = error

    def __enter__(self) -> "_HalfWriter":
        return self

    def __exit__(self, *exc: object) -> None:
        self.inner.close()

    def write(self, data: bytes) -> int:
        self.inner.write(data[: len(data) // 2])
        self.inner.flush()
        raise self.error


def _break_meta_write_midway(
    monkeypatch: pytest.MonkeyPatch, error: OSError, seen: list[tuple[int, str]]
) -> None:
    real_fdopen = os.fdopen
    real_mkstemp = tempfile.mkstemp

    def recording(*a: object, **k: object) -> tuple[int, str]:
        fd, name = real_mkstemp(*a, **k)  # type: ignore[call-overload]
        if ".meta.json." in name:
            seen.append((fd, name))
        return fd, name

    def fdopen(fd: int, mode: str = "r") -> BinaryIO | _HalfWriter:
        handle = real_fdopen(fd, mode)
        if seen and seen[-1][0] == fd:
            return _HalfWriter(handle, error)  # type: ignore[arg-type]
        return handle  # type: ignore[return-value]

    monkeypatch.setattr(tempfile, "mkstemp", recording)
    monkeypatch.setattr(os, "fdopen", fdopen)


def test_push_meta_rewrite_failing_mid_write_keeps_old_meta_bytes_and_cleans_up(
    repos: Repos, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_sha_state(repos)
    meta_before = repos.meta.read_bytes()
    error = PermissionError("denied")
    seen: list[tuple[int, str]] = []
    _break_meta_write_midway(monkeypatch, error, seen)
    with pytest.raises(StatePushError, match=r"pushed but not recorded") as raised:
        push_state(repos.work, BRANCH, repos.db, "m")
    sha = repos.remote_sha()
    assert sha is not None and sha in str(raised.value)
    assert raised.value.__cause__ is error
    assert repos.meta.read_bytes() == meta_before
    assert len(seen) == 1
    fd, name = seen[0]
    with pytest.raises(OSError):
        os.fstat(fd)
    assert not Path(name).exists()
    assert sorted(p.name for p in repos.meta.parent.iterdir()) == ["meta.json", "nba_bot.sqlite3"]


def test_pull_meta_write_failing_mid_write_leaves_no_meta_and_no_temp_file(
    repos: Repos, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = PermissionError("denied")
    seen: list[tuple[int, str]] = []
    _break_meta_write_midway(monkeypatch, error, seen)
    with pytest.raises(StatePullError) as raised:
        pull_state(repos.work, BRANCH, repos.db)
    assert raised.value.__cause__ is error
    assert len(seen) == 1
    with pytest.raises(OSError):
        os.fstat(seen[0][0])
    assert not repos.meta.exists()
    assert list(repos.meta.parent.iterdir()) == []
