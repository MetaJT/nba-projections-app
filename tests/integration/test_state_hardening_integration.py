"""Validator integration tests for ticket projection-data/09 (criteria 1 to 13, 17).

`pull_state` and `push_state` run against a bare `origin.git` on a file path, with a recording
`git` wrapper first on PATH (tests/state_git_harness.py). Each test names the criterion it
checks. Filesystem failures are made by monkeypatching, never by permissions. Hand-made
`meta.json` files (a bad `remote_sha` or `db_sha256`) are written by `write_meta` and are the
point of the test, not captured data. Nothing touches a real repository, the network or Discord.
"""

# ruff: noqa: ANN401
# (monkeypatch stand-ins forward arbitrary arguments and results of the calls they wrap)
from __future__ import annotations

import ast
import dataclasses
import hashlib
import inspect
import io
import json
import os
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from state_git_harness import StateRepos, make_repos

import nba_bot.ops.state_branch as sb
from nba_bot.ops.state_branch import (
    StateMeta,
    StatePullError,
    StatePushError,
    pull_state,
    push_state,
)

BRANCH = "bot-data"
V1 = b"hardening database one \x00\x01"
V2 = b"hardening database two \xff\xfe"
V3 = b"hardening database three"
V4 = b"hardening database four"
REFUSAL = "no state pull for bot-data in this checkout"


@pytest.fixture
def repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StateRepos:
    return make_repos(tmp_path, monkeypatch)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_db(repos: StateRepos, data: bytes) -> None:
    repos.db.parent.mkdir(parents=True, exist_ok=True)
    repos.db.write_bytes(data)


def pull(repos: StateRepos) -> StateMeta:
    return pull_state(repos.work, BRANCH, repos.db)


def push(repos: StateRepos, message: str = "m") -> bool:
    return push_state(repos.work, BRANCH, repos.db, message)


def seed(repos: StateRepos, data: bytes = V1) -> str:
    return repos.commit_state({"nba_bot.sqlite3": data}, message="seed")


def write_meta(repos: StateRepos, remote_sha: Any, db_sha256: Any) -> None:
    """Hand-made meta.json (not written by the module) with the exact values given."""
    repos.meta.parent.mkdir(parents=True, exist_ok=True)
    repos.meta.write_text(
        json.dumps({"branch": BRANCH, "remote_sha": remote_sha, "db_sha256": db_sha256})
    )


def dir_entries(repos: StateRepos) -> list[str]:
    return sorted(p.name for p in repos.db.parent.iterdir())


# ---------------------------------------------------------------- criterion 1


def _bad_remote_shas(real: str) -> dict[str, Any]:
    return {
        "FETCH_HEAD": "FETCH_HEAD",
        "full ref": "refs/heads/bot-data",
        "HEAD": "HEAD",
        "7-character prefix": real[:7],
        "upper case": real.upper(),
        "39 characters": real[:39],
        "41 characters": real + "0",
        "int 0": 0,
        "false": False,
        "true": True,
        "list": [real],
    }


@pytest.mark.parametrize("label", list(_bad_remote_shas("a" * 40)))
def test_criterion_1_bad_remote_sha_is_refused_with_no_git_call_and_origin_unchanged(
    repos: StateRepos, label: str
) -> None:
    real = seed(repos)
    write_db(repos, V2)
    write_meta(repos, _bad_remote_shas(real)[label], None)
    repos.reset_log()
    with pytest.raises(StatePushError) as info:
        push(repos)
    assert str(info.value) == REFUSAL
    assert repos.calls() == []
    assert repos.branch_sha(BRANCH) == real


# ---------------------------------------------------------------- criterion 2


def _bad_digests() -> dict[str, Any]:
    real = sha256(V2)
    return {
        "63 characters": real[:63],
        "65 characters": real + "0",
        "upper case": real.upper(),
        "abc": "abc",
        "int 0": 0,
        "false": False,
    }


@pytest.mark.parametrize("label", list(_bad_digests()))
def test_criterion_2_bad_db_sha256_is_refused_with_no_git_call(
    repos: StateRepos, label: str
) -> None:
    write_db(repos, V2)
    write_meta(repos, None, _bad_digests()[label])
    repos.reset_log()
    with pytest.raises(StatePushError) as info:
        push(repos)
    assert str(info.value) == REFUSAL
    assert repos.calls() == []
    assert repos.branch_sha(BRANCH) is None


# ---------------------------------------------------------------- criterion 3


def test_criterion_3_fetch_head_lease_after_another_writer_pushed_is_refused(
    repos: StateRepos,
) -> None:
    seed(repos, V1)
    pull(repos)
    newer = repos.commit_state({"nba_bot.sqlite3": V3}, message="other writer", clone_name="o2")
    repos.run("fetch", "origin", BRANCH)
    assert repos.git("rev-parse", "FETCH_HEAD") == newer
    write_meta(repos, "FETCH_HEAD", sha256(V1))
    write_db(repos, V2)
    repos.reset_log()
    with pytest.raises(StatePushError):
        push(repos)
    assert repos.calls() == []
    assert repos.branch_sha(BRANCH) == newer


# ---------------------------------------------------------------- criterion 4


def test_criterion_4_pulled_meta_is_accepted_and_a_changed_database_is_pushed(
    repos: StateRepos,
) -> None:
    first = seed(repos, V1)
    meta = pull(repos)
    assert meta.remote_sha == first
    on_disk = json.loads(repos.meta.read_text())
    assert len(on_disk["remote_sha"]) == 40
    assert len(on_disk["db_sha256"]) == 64
    write_db(repos, V2)
    assert push(repos) is True
    new = repos.branch_sha(BRANCH)
    assert new is not None and new != first
    assert repos.blob(new, "nba_bot.sqlite3") == V2


def test_criterion_4_first_push_after_a_pull_that_found_no_branch_creates_it(
    repos: StateRepos,
) -> None:
    assert pull(repos) == StateMeta(None, None)
    write_db(repos, V1)
    assert push(repos) is True
    new = repos.branch_sha(BRANCH)
    assert new is not None
    assert repos.blob(new, "nba_bot.sqlite3") == V1


# ---------------------------------------------------------------- criterion 5


@pytest.mark.parametrize("label", ["FETCH_HEAD", "7 characters", "upper case"])
def test_criterion_5_bad_rev_parse_output_fails_the_pull_and_leaves_nothing_behind(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch, label: str
) -> None:
    real = seed(repos, V1)
    bad = {
        "FETCH_HEAD": "FETCH_HEAD\n",
        "7 characters": real[:7] + "\n",
        "upper case": real.upper() + "\n",
    }[label]
    write_db(repos, b"local known bytes")
    real_git = sb._git

    def wrapped(repo_dir: Path, args: list[str], *rest: Any, **kw: Any) -> Any:
        result = real_git(repo_dir, args, *rest, **kw)
        if args == ["rev-parse", "FETCH_HEAD"]:
            return dataclasses.replace(result, stdout=bad.encode())
        return result

    monkeypatch.setattr(sb, "_git", wrapped)
    with pytest.raises(StatePullError):
        pull(repos)
    assert repos.db.read_bytes() == b"local known bytes"
    assert not repos.meta.exists()
    assert dir_entries(repos) == [repos.db.name]


# ---------------------------------------------------------------- criterion 6


def test_criterion_6_pull_restores_the_branch_not_a_same_named_tag(repos: StateRepos) -> None:
    branch_sha = seed(repos, V1)
    tag_sha = repos.tag_state({"nba_bot.sqlite3": V2}, BRANCH)
    assert tag_sha != branch_sha
    repos.reset_log()
    meta = pull(repos)
    assert repos.db.read_bytes() == V1
    assert meta.remote_sha == branch_sha
    assert json.loads(repos.meta.read_text())["remote_sha"] == branch_sha
    fetches = [c for c in repos.calls() if c[:1] == ["fetch"]]
    assert fetches == [["fetch", "origin", "refs/heads/bot-data"]]


# ---------------------------------------------------------------- criterion 7


def test_criterion_7_a_directory_where_the_database_file_belongs_fails_the_pull(
    repos: StateRepos,
) -> None:
    repos.commit_state_with_directory_db({"inner.bin": b"x"})
    write_db(repos, b"local known bytes")
    with pytest.raises(StatePullError) as info:
        pull(repos)
    assert str(info.value).startswith("git cat-file blob FETCH_HEAD:nba_bot.sqlite3 failed")
    assert repos.db.read_bytes() == b"local known bytes"
    assert not repos.meta.exists()
    assert dir_entries(repos) == [repos.db.name]


# ---------------------------------------------------------------- criterion 8


def test_criterion_8_pull_reads_the_blob_with_cat_file_and_never_calls_show(
    repos: StateRepos,
) -> None:
    seed(repos, V1)
    repos.reset_log()
    pull(repos)
    calls = repos.calls()
    assert ["cat-file", "blob", "FETCH_HEAD:nba_bot.sqlite3"] in calls
    assert [c for c in calls if c[:1] == ["show"]] == []


# ------------------------------------------------------- criteria 9, 10, 11 (pull)

PULL_FAILURES = [
    "meta unlink",
    "mkdir",
    "mkstemp",
    "fdopen",
    "replace",
    "read for hashing",
    "meta write",
]


def inject(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch, which: str
) -> tuple[PermissionError, list[str]]:
    """Make one filesystem call of `pull_state` raise PermissionError('denied').

    Returns the error and a list that gains one item each time the failure fired, so a test
    can prove the failure happened. The meta.json write is failed at `io.open`, which every
    way of writing the file (in place or through a temporary file) goes through.
    """
    if which == "meta write":
        return break_meta_rewrite(monkeypatch, "open")
    err = PermissionError("denied")
    fired: list[str] = []
    db, meta = repos.db, repos.meta

    def guard(original: Callable[..., Any], hit: Callable[..., bool]) -> Callable[..., Any]:
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if hit(*args, **kwargs):
                fired.append(which)
                raise err
            return original(*args, **kwargs)

        return wrapper

    if which == "meta unlink":
        monkeypatch.setattr(Path, "unlink", guard(Path.unlink, lambda self, *a, **k: self == meta))
    elif which == "mkdir":
        monkeypatch.setattr(
            Path, "mkdir", guard(Path.mkdir, lambda self, *a, **k: self == db.parent)
        )
    elif which == "mkstemp":
        monkeypatch.setattr(tempfile, "mkstemp", guard(tempfile.mkstemp, lambda *a, **k: True))
    elif which == "fdopen":
        monkeypatch.setattr(os, "fdopen", guard(os.fdopen, lambda *a, **k: True))
    elif which == "replace":
        monkeypatch.setattr(
            os, "replace", guard(os.replace, lambda src, dst, *a, **k: Path(dst) == db)
        )
    elif which == "read for hashing":
        monkeypatch.setattr(
            Path, "read_bytes", guard(Path.read_bytes, lambda self, *a, **k: self == db)
        )
    else:  # pragma: no cover
        raise AssertionError(which)
    return err, fired


@pytest.mark.parametrize("which", PULL_FAILURES)
def test_criterion_9_each_filesystem_failure_in_pull_is_a_pull_error_caused_by_it(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    if which != "meta write":
        seed(repos, V1)
    err, fired = inject(repos, monkeypatch, which)
    with pytest.raises(StatePullError) as info:
        pull(repos)
    assert fired
    assert info.value.__cause__ is err


@pytest.mark.parametrize("which", [w for w in PULL_FAILURES if w != "meta unlink"])
def test_criterion_11_a_failed_pull_leaves_no_meta_json(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    if which != "meta write":
        seed(repos, V1)
    # A meta.json from an earlier pull is there before the call and must be gone after it.
    write_meta(repos, None, None)
    _, fired = inject(repos, monkeypatch, which)
    with pytest.raises(StatePullError):
        pull(repos)
    assert fired
    assert not repos.meta.exists()


def test_criterion_11_a_failing_meta_unlink_raises_before_any_git_call(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(repos, V1)
    write_meta(repos, None, None)
    _, fired = inject(repos, monkeypatch, "meta unlink")
    repos.reset_log()
    with pytest.raises(StatePullError):
        pull(repos)
    assert fired
    assert repos.calls() == []


@pytest.mark.parametrize("which", ["fdopen", "replace"])
def test_criterion_10_failure_after_mkstemp_closes_the_descriptor_and_removes_the_temp_file(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    seed(repos, V1)
    write_db(repos, b"previous bytes")
    recorded: list[tuple[int, str]] = []
    real_mkstemp = tempfile.mkstemp

    def recording(*args: Any, **kwargs: Any) -> tuple[int, str]:
        fd, name = real_mkstemp(*args, **kwargs)
        recorded.append((fd, name))
        return fd, name

    monkeypatch.setattr(tempfile, "mkstemp", recording)
    _, fired = inject(repos, monkeypatch, which)
    with pytest.raises(StatePullError):
        pull(repos)
    assert fired
    assert len(recorded) == 1
    fd, name = recorded[0]
    with pytest.raises(OSError):
        os.fstat(fd)
    assert not Path(name).exists()
    assert repos.db.read_bytes() == b"previous bytes"
    assert dir_entries(repos) == [repos.db.name]


# --------------------------- concern 2: the outer OSError handler in pull_state


def test_criterion_9_outer_handler_does_not_mask_a_non_filesystem_bug(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(repos, V1)

    def boom(path: Path) -> str:
        raise RuntimeError("not a filesystem problem")

    monkeypatch.setattr(sb, "_sha256_of", boom)
    with pytest.raises(RuntimeError, match="not a filesystem problem"):
        pull(repos)


def test_criterion_9_an_oserror_subclass_from_the_git_subprocess_keeps_the_git_message(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_git(*args: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError("git is not installed")

    monkeypatch.setattr(subprocess, "run", no_git)
    with pytest.raises(StatePullError) as info:
        pull(repos)
    assert str(info.value).startswith("git ls-remote ")
    assert "git is not installed" in str(info.value)
    assert info.value.__cause__ is None


def test_criterion_9_specific_git_failures_still_report_their_own_command(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(repos, V1)
    real_git = sb._git

    def failing_fetch(repo_dir: Path, args: list[str], *rest: Any, **kw: Any) -> Any:
        if args[:1] == ["fetch"]:
            return sb._Result("git fetch origin refs/heads/bot-data", 128, b"", "fatal: gone\n")
        return real_git(repo_dir, args, *rest, **kw)

    monkeypatch.setattr(sb, "_git", failing_fetch)
    with pytest.raises(StatePullError) as info:
        pull(repos)
    assert str(info.value) == "git fetch origin refs/heads/bot-data failed (exit 128): fatal: gone"
    assert not repos.meta.exists()


# --------------------------------------------------------------- criterion 12


def test_criterion_12_unreadable_database_in_push_is_a_push_error_with_no_git_call(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(repos, V1)
    pull(repos)
    write_db(repos, V2)
    err = PermissionError("denied")
    db = repos.db
    original = Path.read_bytes

    def read_bytes(self: Path) -> bytes:
        if self == db:
            raise err
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    repos.reset_log()
    with pytest.raises(StatePushError) as info:
        push(repos)
    assert info.value.__cause__ is err
    assert repos.calls() == []


# --------------------------------------------------------------- criterion 13


class _HalfWriter:
    """File proxy: the first write puts half the data on disk, then raises."""

    def __init__(self, inner: Any, err: Exception) -> None:
        self._inner = inner
        self._err = err

    def __enter__(self) -> _HalfWriter:
        return self

    def __exit__(self, *exc: object) -> None:
        self._inner.close()

    def write(self, data: Any) -> int:
        self._inner.write(data[: len(data) // 2])
        self._inner.flush()
        raise self._err

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def break_meta_rewrite(
    monkeypatch: pytest.MonkeyPatch, when: str
) -> tuple[PermissionError, list[str]]:
    """Fail any write-mode open of a meta.json file, whichever way the module opens it.

    `when` is "open" (the open itself raises, as for a real permission error, before
    anything is truncated) or "mid-write" (the file is opened, half the bytes are written,
    then the write raises, as for a full disk). Path.write_text and os.fdopen both go
    through io.open, so this reaches a rewrite done in place or through a temporary file.
    `fired` records each failure so a test can prove the failure happened.
    """
    err = PermissionError("denied")
    fired: list[str] = []
    real_open = io.open

    def name_of(file: Any) -> str:
        if isinstance(file, int):
            try:
                return str(os.path.basename(os.readlink(f"/proc/self/fd/{file}")))
            except OSError:
                return ""
        return str(os.path.basename(os.fspath(file)))

    def fake_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        writing = any(flag in mode for flag in "wax+")
        if not (writing and "meta.json" in name_of(file)):
            return real_open(file, mode, *args, **kwargs)
        fired.append(when)
        if when == "open":
            raise err
        return _HalfWriter(real_open(file, mode, *args, **kwargs), err)

    monkeypatch.setattr(io, "open", fake_open)
    return err, fired


def pulled_and_changed(repos: StateRepos) -> tuple[str, bytes]:
    first = seed(repos, V1)
    pull(repos)
    write_db(repos, V2)
    return first, repos.meta.read_bytes()


def test_criterion_13_failed_meta_rewrite_after_push_reports_the_pushed_commit_and_keeps_old_meta(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, old_meta = pulled_and_changed(repos)
    err, fired = break_meta_rewrite(monkeypatch, "open")
    with pytest.raises(StatePushError) as info:
        push(repos)
    assert fired == ["open"]
    new = repos.branch_sha(BRANCH)
    assert new is not None and new != first
    assert "pushed but not recorded" in str(info.value)
    assert new in str(info.value)
    assert info.value.__cause__ is err
    assert repos.meta.read_bytes() == old_meta


def test_criterion_13_old_meta_is_byte_for_byte_intact_when_the_rewrite_fails_during_the_write(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, old_meta = pulled_and_changed(repos)
    err, fired = break_meta_rewrite(monkeypatch, "mid-write")
    with pytest.raises(StatePushError) as info:
        push(repos)
    assert fired, "the injected mid-write failure never ran"
    assert info.value.__cause__ is err
    assert repos.meta.read_bytes() == old_meta


@pytest.mark.parametrize("when", ["open", "mid-write"])
def test_criterion_13_after_a_failed_rewrite_the_next_push_is_refused_and_origin_keeps_the_commit(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    pulled_and_changed(repos)
    with monkeypatch.context() as patch:
        break_meta_rewrite(patch, when)
        with pytest.raises(StatePushError):
            push(repos)
    pushed = repos.branch_sha(BRANCH)
    assert pushed is not None
    write_db(repos, V3)
    with pytest.raises(StatePushError):
        push(repos)
    assert repos.branch_sha(BRANCH) == pushed
    assert repos.blob(pushed, "nba_bot.sqlite3") == V2


# --------------------------------------------------------------- criterion 17


def test_criterion_17_public_names_keep_their_signatures_and_fields() -> None:
    pull_sig = inspect.signature(pull_state)
    assert {n: p.annotation for n, p in pull_sig.parameters.items()} == {
        "repo_dir": Path,
        "branch": str,
        "db_path": Path,
    }
    assert pull_sig.return_annotation is StateMeta
    push_sig = inspect.signature(push_state)
    assert {n: p.annotation for n, p in push_sig.parameters.items()} == {
        "repo_dir": Path,
        "branch": str,
        "db_path": Path,
        "message": str,
    }
    assert push_sig.return_annotation is bool
    assert [(f.name, f.type) for f in dataclasses.fields(StateMeta)] == [
        ("remote_sha", str | None),
        ("db_sha256", str | None),
    ]
    assert StateMeta.__dataclass_params__.frozen is True  # type: ignore[attr-defined]
    assert issubclass(StatePullError, Exception)
    assert issubclass(StatePushError, Exception)


def test_criterion_17_module_imports_no_sqlite_storage_or_provider() -> None:
    tree = ast.parse(Path(sb.__file__).read_text())
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    assert "sqlite3" not in imported
    assert [m for m in imported if m.startswith("nba_bot.storage")] == []
    assert [m for m in imported if "provider" in m] == []


def test_criterion_9_database_replace_failure_keeps_the_cannot_write_message_and_the_old_bytes(
    repos: StateRepos, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(repos, V1)
    write_db(repos, b"previous bytes")
    err, fired = inject(repos, monkeypatch, "replace")
    with pytest.raises(StatePullError) as info:
        pull(repos)
    assert fired
    assert str(info.value) == f"cannot write {repos.db}: denied"
    assert info.value.__cause__ is err
    assert repos.db.read_bytes() == b"previous bytes"
