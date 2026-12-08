"""Keep the SQLite file between runs as the single file of a one-commit git branch.

Every failure fails closed: a pull that failed for any reason leaves no ``meta.json``,
and ``push_state`` refuses without a matching one, so an empty or stale database is
never published over the real one.
"""

import contextlib
import hashlib
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

META_NAME = "meta.json"
_AUTHOR_NAME = "nba-bot"
_AUTHOR_EMAIL = "nba-bot@users.noreply.github.com"
_NO_MATCHING_REF = 2
_COMMIT_SHA = re.compile(r"[0-9a-f]{40}")
_DIGEST = re.compile(r"[0-9a-f]{64}")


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
    _write_atomic(path, json.dumps(meta).encode("utf-8"))


def pull_state(repo_dir: Path, branch: str, db_path: Path) -> StateMeta:
    """Restore the database from ``branch`` and write ``meta.json``; raise on any failure."""
    try:
        return _pull(repo_dir, branch, db_path)
    except OSError as exc:
        raise StatePullError(f"cannot pull {branch} into {db_path}: {exc}") from exc


def _pull(repo_dir: Path, branch: str, db_path: Path) -> StateMeta:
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
    fetched = _git(repo_dir, ["fetch", "origin", f"refs/heads/{branch}"])
    if fetched.returncode != 0:
        raise StatePullError(fetched.describe())
    shown = _git(repo_dir, ["cat-file", "blob", f"FETCH_HEAD:{db_path.name}"])
    if shown.returncode != 0:
        raise StatePullError(shown.describe())
    parsed = _git(repo_dir, ["rev-parse", "FETCH_HEAD"])
    if parsed.returncode != 0:
        raise StatePullError(parsed.describe())
    sha = parsed.stdout.decode(errors="replace").strip()
    if not _COMMIT_SHA.fullmatch(sha):
        raise StatePullError(f"git rev-parse FETCH_HEAD returned {sha!r}, not a full commit sha")
    _replace_file(db_path, shown.stdout)
    return sha


def _replace_file(db_path: Path, content: bytes) -> None:
    """Write ``content`` to a temporary file beside ``db_path``, then rename it over."""
    try:
        _write_atomic(db_path, content)
    except OSError as exc:
        raise StatePullError(f"cannot write {db_path}: {exc}") from exc


def _write_atomic(path: Path, content: bytes) -> None:
    """Replace ``path`` with ``content`` via a temp file and rename; keep ``path`` on error.

    Raises the original ``OSError`` after closing the descriptor and removing the temp file.
    """
    fd: int | None = None
    tmp: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        tmp = Path(tmp_name)
        handle = os.fdopen(fd, "wb")
        fd = None  # the file object owns the descriptor now
        with handle:
            handle.write(content)
        os.replace(tmp, path)
    except OSError:
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
        raise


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
    if not _is_hex(raw["remote_sha"], _COMMIT_SHA) or not _is_hex(raw["db_sha256"], _DIGEST):
        raise refusal
    return StateMeta(raw["remote_sha"], raw["db_sha256"])


def _is_hex(value: object, pattern: re.Pattern[str]) -> bool:
    return value is None or (isinstance(value, str) and pattern.fullmatch(value) is not None)


def push_state(repo_dir: Path, branch: str, db_path: Path, message: str) -> bool:
    """Publish a changed database as the branch's only commit; return False if unchanged."""
    meta_path = db_path.parent / META_NAME
    meta = _read_meta(meta_path, branch)
    if not db_path.is_file():
        raise StatePushError("no database to push")
    try:
        digest = _sha256_of(db_path)
    except OSError as exc:
        raise StatePushError(f"cannot read {db_path}: {exc}") from exc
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
    try:
        _write_meta(meta_path, branch, commit, digest)
    except OSError as exc:
        raise StatePushError(
            f"pushed but not recorded: commit {commit} is on {branch}, "
            f"but {meta_path} was not updated: {exc}"
        ) from exc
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
