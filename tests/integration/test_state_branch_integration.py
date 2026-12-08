"""Validator integration tests for ticket projection-data/06 (criteria 1 to 18, 26).

`pull_state` and `push_state` run against a bare repository `origin.git` on a file path, with
a recording `git` wrapper first on PATH (tests/state_git_harness.py). Each test names the
criterion it checks. Nothing touches a real repository, the network or Discord.
"""

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from state_git_harness import StateRepos, make_repos

import nba_bot.ops.state_branch as state_branch_mod
from nba_bot.ops.state_branch import (
    StateMeta,
    StatePullError,
    StatePushError,
    pull_state,
    push_state,
)
from nba_bot.storage.sqlite_store import SqliteStore

BRANCH = "bot-data"
V1 = b"database version one \x00\x01\x02"
V2 = b"database version two \xff\xfe"
V3 = b"database version three"


@pytest.fixture
def repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StateRepos:
    return make_repos(tmp_path, monkeypatch)


def write_db(repos: StateRepos, data: bytes) -> None:
    repos.db.parent.mkdir(parents=True, exist_ok=True)
    repos.db.write_bytes(data)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pull(repos: StateRepos) -> StateMeta:
    return pull_state(repos.work, BRANCH, repos.db)


def push(repos: StateRepos, message: str = "m") -> bool:
    return push_state(repos.work, BRANCH, repos.db, message)


def seed(repos: StateRepos, data: bytes = V1, message: str = "seed") -> str:
    """Put a bot-data branch on origin from another clone and return its commit sha."""
    return repos.commit_state({"nba_bot.sqlite3": data}, message=message)


# ---------------------------------------------------------------- normal paths


def test_criterion_1_pull_without_branch_returns_empty_meta_and_writes_meta_only(
    repos: StateRepos,
) -> None:
    assert not repos.db.parent.exists()
    result = pull(repos)
    assert result == StateMeta(None, None)
    assert not repos.db.exists()
    assert repos.db.parent.is_dir()
    assert json.loads(repos.meta.read_text()) == {
        "branch": "bot-data",
        "remote_sha": None,
        "db_sha256": None,
    }


def test_criterion_2_first_push_makes_one_parentless_commit_with_one_blob(
    repos: StateRepos,
) -> None:
    pull(repos)
    write_db(repos, V1)
    assert push(repos, "first") is True
    commit = repos.branch_sha(BRANCH)
    assert commit is not None
    info = repos.commit_info(commit)
    assert info["parents"] == ""
    assert info["message"] == "first"
    assert info["author_name"] == "nba-bot"
    assert info["author_email"] == "nba-bot@users.noreply.github.com"
    assert info["committer_name"] == "nba-bot"
    assert info["committer_email"] == "nba-bot@users.noreply.github.com"
    blob_sha = repos.run("hash-object", "--stdin", input_bytes=V1).stdout.decode().strip()
    assert info["tree"] == f"100644 blob {blob_sha}\tnba_bot.sqlite3"
    assert repos.blob(commit, "nba_bot.sqlite3") == V1
    assert json.loads(repos.meta.read_text()) == {
        "branch": "bot-data",
        "remote_sha": commit,
        "db_sha256": sha(V1),
    }


def test_criterion_3_pull_restores_pushed_bytes_into_fresh_clone(repos: StateRepos) -> None:
    pull(repos)
    write_db(repos, V1)
    push(repos, "first")
    pushed = repos.branch_sha(BRANCH)
    assert pushed is not None
    work2 = repos.clone("work2")
    db2 = work2 / "state" / "nba_bot.sqlite3"
    result = pull_state(work2, BRANCH, db2)
    assert db2.read_bytes() == V1
    assert result == StateMeta(pushed, hashlib.sha256(V1).hexdigest())
    assert json.loads((work2 / "state" / "meta.json").read_text()) == {
        "branch": "bot-data",
        "remote_sha": pushed,
        "db_sha256": sha(V1),
    }
    assert sorted(p.name for p in (work2 / "state").iterdir()) == ["meta.json", "nba_bot.sqlite3"]


def test_criterion_4_push_after_pull_with_no_change_returns_false_with_no_git_call(
    repos: StateRepos,
) -> None:
    seed(repos)
    pull(repos)
    before = repos.branch_sha(BRANCH)
    repos.reset_log()
    assert push(repos) is False
    assert repos.calls() == []
    assert repos.branch_sha(BRANCH) == before


def test_criterion_5_second_push_is_noop_and_third_push_uses_rewritten_meta_lease(
    repos: StateRepos,
) -> None:
    pull(repos)
    write_db(repos, V1)
    assert push(repos, "one") is True
    first = repos.branch_sha(BRANCH)
    repos.reset_log()
    assert push(repos, "again") is False
    assert repos.calls() == []
    assert repos.branch_sha(BRANCH) == first
    write_db(repos, V3)
    assert push(repos, "three") is True
    third = repos.branch_sha(BRANCH)
    assert third is not None and third != first
    assert repos.commit_count(BRANCH) == 1
    assert repos.commit_info(third)["parents"] == ""
    assert repos.blob(third, "nba_bot.sqlite3") == V3


def test_criterion_6_two_pull_change_push_rounds_leave_one_parentless_commit(
    repos: StateRepos,
) -> None:
    pull(repos)
    write_db(repos, V1)
    assert push(repos, "one") is True
    pull(repos)
    assert repos.db.read_bytes() == V1
    write_db(repos, V2)
    assert push(repos, "two") is True
    head = repos.branch_sha(BRANCH)
    assert head is not None
    assert repos.commit_count(BRANCH) == 1
    assert repos.commit_info(head)["parents"] == ""
    assert repos.blob(head, "nba_bot.sqlite3") == V2


def test_criterion_7_pull_and_push_leave_head_branches_index_and_main_unchanged(
    repos: StateRepos,
) -> None:
    def snapshot() -> tuple[str, str, str, str, str | None]:
        return (
            repos.git("rev-parse", "HEAD"),
            repos.git("branch", "--show-current"),
            repos.git("branch", "--list"),
            repos.git("status", "--porcelain"),
            repos.branch_sha("main"),
        )

    before = snapshot()
    assert before[1] == "main"
    pull(repos)
    write_db(repos, V1)
    push(repos, "x")
    pull(repos)
    write_db(repos, V2)
    push(repos, "y")
    assert repos.branch_sha(BRANCH) is not None
    assert snapshot() == before


def test_criterion_8_push_succeeds_with_no_user_git_identity(repos: StateRepos) -> None:
    # The setup really has no identity: git refuses to make a commit without GIT_* variables.
    probe = repos.run("commit-tree", "4b825dc642cb6eb9a060e54bf8d69288fbee4904", check=False)
    assert probe.returncode != 0
    assert repos.run("config", "user.name", check=False).returncode == 1
    pull(repos)
    write_db(repos, V1)
    assert push(repos, "first") is True
    commit = repos.branch_sha(BRANCH)
    assert commit is not None
    assert repos.commit_info(commit)["author_name"] == "nba-bot"


# ---------------------------------------------------------------- leases


def test_criterion_9_lease_fails_when_another_clone_pushed_after_the_pull(
    repos: StateRepos,
) -> None:
    seed(repos, V1)
    pull(repos)
    write_db(repos, V2)
    other = repos.commit_state({"nba_bot.sqlite3": b"someone else"}, message="theirs")
    with pytest.raises(StatePushError):
        push(repos)
    assert repos.branch_sha(BRANCH) == other
    assert repos.blob(other, "nba_bot.sqlite3") == b"someone else"


def test_criterion_10_empty_expected_value_lease_refuses_a_branch_created_after_the_pull(
    repos: StateRepos,
) -> None:
    pull(repos)
    write_db(repos, V1)
    other = repos.commit_state({"nba_bot.sqlite3": b"someone else"}, message="theirs")
    repos.reset_log()
    with pytest.raises(StatePushError):
        push(repos, "m")
    assert repos.branch_sha(BRANCH) == other
    pushes = [c for c in repos.calls() if c and c[0] == "push"]
    assert len(pushes) == 1
    assert pushes[0].count("--force-with-lease=refs/heads/bot-data:") == 1
    assert not any(a in {"--force", "-f"} for a in pushes[0])


# ---------------------------------------------------------------- pull fails closed


def test_criterion_11_pull_without_origin_remote_raises_naming_ls_remote_and_removes_meta(
    repos: StateRepos,
) -> None:
    seed(repos)
    pull(repos)
    assert repos.meta.exists()
    repos.db.write_bytes(b"local bytes")
    repos.git("remote", "remove", "origin")
    with pytest.raises(StatePullError) as excinfo:
        pull(repos)
    assert "ls-remote" in str(excinfo.value)
    assert not repos.meta.exists()
    assert repos.db.read_bytes() == b"local bytes"


def test_criterion_12_pull_from_unreachable_origin_url_raises_and_leaves_no_meta(
    repos: StateRepos,
) -> None:
    pull(repos)
    assert repos.meta.exists()
    repos.git("remote", "set-url", "origin", str(repos.root / "does-not-exist.git"))
    with pytest.raises(StatePullError):
        pull(repos)
    assert not repos.meta.exists()
    assert not repos.db.exists()


def test_criterion_13_branch_without_the_database_file_raises_and_keeps_local_file(
    repos: StateRepos,
) -> None:
    repos.commit_state({"other.bin": b"not the database"})
    write_db(repos, b"known bytes")
    repos.meta.write_text(json.dumps({"branch": BRANCH, "remote_sha": None, "db_sha256": None}))
    with pytest.raises(StatePullError):
        pull(repos)
    assert repos.db.read_bytes() == b"known bytes"
    assert not repos.meta.exists()
    assert [p.name for p in repos.db.parent.iterdir()] == ["nba_bot.sqlite3"]


def test_criterion_14_missing_branch_with_local_database_raises_naming_branch_keeps_file(
    repos: StateRepos,
) -> None:
    write_db(repos, b"local only")
    repos.meta.write_text(json.dumps({"branch": BRANCH, "remote_sha": None, "db_sha256": None}))
    with pytest.raises(StatePullError) as excinfo:
        pull(repos)
    assert "bot-data" in str(excinfo.value)
    assert repos.db.read_bytes() == b"local only"
    assert not repos.meta.exists()
    assert repos.branch_sha(BRANCH) is None


@pytest.mark.parametrize("failure", ["origin_removed", "origin_url_missing"])
@pytest.mark.parametrize("db_present_during_failed_pull", [True, False])
def test_criterion_15_no_push_of_a_new_empty_database_after_a_failed_pull(
    repos: StateRepos, failure: str, db_present_during_failed_pull: bool
) -> None:
    pull(repos)
    write_db(repos, V1)
    assert push(repos, "real") is True
    s = repos.branch_sha(BRANCH)
    assert s is not None
    assert repos.meta.exists()
    if not db_present_during_failed_pull:
        repos.db.unlink()  # a runner whose database file is not there when the pull fails

    if failure == "origin_removed":
        repos.git("remote", "remove", "origin")
    else:
        repos.git("remote", "set-url", "origin", str(repos.root / "does-not-exist.git"))
    with pytest.raises(StatePullError):
        pull(repos)

    if failure == "origin_removed":
        repos.git("remote", "add", "origin", str(repos.origin))
    else:
        repos.git("remote", "set-url", "origin", str(repos.origin))
    if repos.db.exists():
        repos.db.unlink()
    SqliteStore(repos.db).close()
    assert repos.db.stat().st_size > 0
    assert repos.db.read_bytes() != V1

    repos.reset_log()
    with pytest.raises(StatePushError):
        push(repos, "m")
    assert repos.calls() == []
    assert repos.branch_sha(BRANCH) == s
    assert repos.blob(s, "nba_bot.sqlite3") == V1


# ---------------------------------------------------------------- push refusals


def test_criterion_16_push_without_a_pull_raises_naming_branch_with_no_git_call(
    repos: StateRepos,
) -> None:
    write_db(repos, V1)
    assert not repos.meta.exists()
    repos.reset_log()
    with pytest.raises(StatePushError) as excinfo:
        push(repos)
    assert "bot-data" in str(excinfo.value)
    assert repos.calls() == []
    assert repos.branch_sha(BRANCH) is None


@pytest.mark.parametrize(
    "meta_text",
    [
        json.dumps({"branch": "other-data", "remote_sha": None, "db_sha256": None}),
        "{this is not json",
        json.dumps({"branch": "bot-data", "remote_sha": None}),
        json.dumps({"branch": "bot-data", "db_sha256": None}),
        json.dumps({"remote_sha": None, "db_sha256": None}),
    ],
    ids=[
        "other_branch",
        "invalid_json",
        "missing_db_sha256",
        "missing_remote_sha",
        "missing_branch",
    ],
)
def test_criterion_17_push_refuses_an_unusable_meta_with_no_git_call(
    repos: StateRepos, meta_text: str
) -> None:
    write_db(repos, V1)
    repos.meta.write_text(meta_text)
    repos.reset_log()
    with pytest.raises(StatePushError):
        push(repos)
    assert repos.calls() == []
    assert repos.branch_sha(BRANCH) is None


def test_criterion_18_push_after_pull_of_existing_branch_and_removed_file_raises_no_database(
    repos: StateRepos,
) -> None:
    seed(repos)
    pull(repos)
    repos.db.unlink()
    before = repos.branch_sha(BRANCH)
    repos.reset_log()
    with pytest.raises(StatePushError) as excinfo:
        push(repos)
    assert "no database" in str(excinfo.value)
    assert repos.calls() == []
    assert repos.branch_sha(BRANCH) == before


def test_criterion_18_push_after_pull_that_found_no_branch_and_wrote_no_file_raises_no_database(
    repos: StateRepos,
) -> None:
    pull(repos)
    assert not repos.db.exists()
    repos.reset_log()
    with pytest.raises(StatePushError) as excinfo:
        push(repos)
    assert "no database" in str(excinfo.value)
    assert repos.calls() == []
    assert repos.branch_sha(BRANCH) is None


# ---------------------------------------------------------------- module shape (26)


MODULE = Path(state_branch_mod.__file__)


def _imported_modules() -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(MODULE.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = ("." * node.level) + (node.module or "")
            names.add(base)
            names.update(f"{base}.{alias.name}" for alias in node.names)
    return names


def test_criterion_26_state_branch_imports_no_sqlite_storage_or_provider() -> None:
    imported = _imported_modules()
    forbidden = ("sqlite3", "nba_bot.storage", "nba_bot.providers", "nba_api", "requests", "yaml")
    offenders = {
        name for name in imported for bad in forbidden if name == bad or name.startswith(bad + ".")
    }
    assert offenders == set()
    assert not any(name.lstrip(".").startswith(("storage", "providers")) for name in imported)


def test_criterion_26_state_branch_only_runs_the_git_program(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch
) -> None:
    programs: list[str] = []
    real_popen_init: Any = subprocess.Popen.__init__

    def recording_init(self: Any, args: Any, *a: Any, **k: Any) -> None:  # noqa: ANN401
        argv = [args] if isinstance(args, str | bytes | Path) else list(args)
        programs.append(str(argv[0]))
        real_popen_init(self, args, *a, **k)

    monkeypatch.setattr(subprocess.Popen, "__init__", recording_init)
    pull(repos)
    write_db(repos, V1)
    push(repos, "first")
    pull(repos)
    write_db(repos, V2)
    push(repos, "second")
    assert programs  # something ran
    assert set(programs) == {"git"}
    source = MODULE.read_text(encoding="utf-8")
    assert "os.system" not in source and "os.popen" not in source
