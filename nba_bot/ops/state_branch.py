"""Keep the SQLite file between runs as the single file of a one-commit git branch.

Every failure fails closed: a pull that failed for any reason leaves no ``meta.json``,
and ``push_state`` refuses without a matching one, so an empty or stale database is
never published over the real one.
"""

import hashlib
import json
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

META_NAME = "meta.json"
_AUTHOR_NAME = "nba-bot"
_AUTHOR_EMAIL = "nba-bot@users.noreply.github.com"
_NO_MATCHING_REF = 2


@dataclass(frozen=True)
class StateMeta:
    remote_sha: str | None
    db_sha256: str | None


class StatePullError(Exception):
    """A pull failed; nothing may be pushed afterwards."""


class StatePushError(Exception):
    """A push was refused or failed."""


@dataclass(frozen=True)
class _Result:
    command: str
    returncode: int
    stdout: bytes
    stderr: str

    def last_error_line(self) -> str:
        lines = [line for line in self.stderr.splitlines() if line.strip()]
        return lines[-1].strip() if lines else "no error output"

    def describe(self) -> str:
        return f"{self.command} failed (exit {self.returncode}): {self.last_error_line()}"


def _git(
    repo_dir: Path,
    args: list[str],
    stdin: str | None = None,
    env: dict[str, str] | None = None,
) -> _Result:
    command = " ".join(["git", *args])
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=repo_dir,
            input=stdin.encode() if stdin is not None else None,
            capture_output=True,
            env=env,
            check=False,
        )
    except OSError as exc:
        return _Result(command, -1, b"", str(exc))
    return _Result(command, done.returncode, done.stdout, done.stderr.decode(errors="replace"))


def _sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_meta(path: Path, branch: str, remote_sha: str | None, db_sha256: str | None) -> None:
    meta = {"branch": branch, "remote_sha": remote_sha, "db_sha256": db_sha256}
    path.write_text(json.dumps(meta), encoding="utf-8")


def pull_state(repo_dir: Path, branch: str, db_path: Path) -> StateMeta:
    """Restore the database from ``branch`` and write ``meta.json``; raise on any failure."""
    meta_path = db_path.parent / META_NAME
    meta_path.unlink(missing_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    listing = _git(
        repo_dir, ["ls-remote", "--exit-code", "--heads", "origin", f"refs/heads/{branch}"]
    )
    if listing.returncode == 0:
        remote_sha: str | None = _fetch_database(repo_dir, branch, db_path)
        db_sha256: str | None = _sha256_of(db_path)
    elif listing.returncode == _NO_MATCHING_REF:
        if db_path.exists():
            raise StatePullError(f"local database exists but {branch} does not; move it away first")
        remote_sha = None
        db_sha256 = None
    else:
        raise StatePullError(listing.describe())

    _write_meta(meta_path, branch, remote_sha, db_sha256)
    return StateMeta(remote_sha, db_sha256)


def _fetch_database(repo_dir: Path, branch: str, db_path: Path) -> str:
    fetched = _git(repo_dir, ["fetch", "origin", branch])
    if fetched.returncode != 0:
        raise StatePullError(fetched.describe())
    shown = _git(repo_dir, ["show", f"FETCH_HEAD:{db_path.name}"])
    if shown.returncode != 0:
        raise StatePullError(shown.describe())
    parsed = _git(repo_dir, ["rev-parse", "FETCH_HEAD"])
    if parsed.returncode != 0:
        raise StatePullError(parsed.describe())
    fd, tmp_name = tempfile.mkstemp(dir=db_path.parent, prefix=f".{db_path.name}.")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(shown.stdout)
        os.replace(tmp, db_path)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise StatePullError(f"cannot write {db_path}: {exc}") from exc
    return parsed.stdout.decode().strip()


def _read_meta(meta_path: Path, branch: str) -> StateMeta:
    refusal = StatePushError(f"no state pull for {branch} in this checkout")
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise refusal from exc
    if not isinstance(raw, dict) or raw.get("branch") != branch:
        raise refusal
    if "remote_sha" not in raw or "db_sha256" not in raw:
        raise refusal
    return StateMeta(raw["remote_sha"], raw["db_sha256"])


def push_state(repo_dir: Path, branch: str, db_path: Path, message: str) -> bool:
    """Publish a changed database as the branch's only commit; return False if unchanged."""
    meta_path = db_path.parent / META_NAME
    meta = _read_meta(meta_path, branch)
    if not db_path.is_file():
        raise StatePushError("no database to push")
    digest = _sha256_of(db_path)
    if digest == meta.db_sha256:
        return False

    blob = (
        _git_or_push_error(repo_dir, ["hash-object", "-w", "--no-filters", str(db_path.resolve())])
        .stdout.decode()
        .strip()
    )
    tree = (
        _git_or_push_error(repo_dir, ["mktree"], stdin=f"100644 blob {blob}\t{db_path.name}\n")
        .stdout.decode()
        .strip()
    )
    identity = {
        **os.environ,
        "GIT_AUTHOR_NAME": _AUTHOR_NAME,
        "GIT_AUTHOR_EMAIL": _AUTHOR_EMAIL,
        "GIT_COMMITTER_NAME": _AUTHOR_NAME,
        "GIT_COMMITTER_EMAIL": _AUTHOR_EMAIL,
    }
    commit = (
        _git_or_push_error(repo_dir, ["commit-tree", tree, "-m", message], env=identity)
        .stdout.decode()
        .strip()
    )
    expected = meta.remote_sha or ""
    _git_or_push_error(
        repo_dir,
        [
            "push",
            f"--force-with-lease=refs/heads/{branch}:{expected}",
            "origin",
            f"{commit}:refs/heads/{branch}",
        ],
    )
    _write_meta(meta_path, branch, commit, digest)
    return True


def _git_or_push_error(
    repo_dir: Path,
    args: list[str],
    stdin: str | None = None,
    env: dict[str, str] | None = None,
) -> _Result:
    result = _git(repo_dir, args, stdin=stdin, env=env)
    if result.returncode != 0:
        raise StatePushError(result.describe())
    return result
