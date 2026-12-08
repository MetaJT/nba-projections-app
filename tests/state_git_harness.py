"""Throwaway git repositories for the state-branch validator tests.

Everything lives under the pytest `tmp_path`: a bare `origin.git`, a clone `work` with one
commit on `main` (whose `.gitignore` lists `state/`), and a recording `git` wrapper first on
`PATH` that logs each invocation and then runs the real `git`. `HOME` points at an empty
directory, `GIT_CONFIG_NOSYSTEM=1`, and `user.useConfigOnly` is switched on through the
environment, so git never invents an identity: a commit only works when the identity comes
from `GIT_AUTHOR_*` / `GIT_COMMITTER_*`. Nothing here touches a real repository or network.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

SETUP_IDENTITY = {
    "GIT_AUTHOR_NAME": "setup",
    "GIT_AUTHOR_EMAIL": "setup@example.invalid",
    "GIT_COMMITTER_NAME": "setup",
    "GIT_COMMITTER_EMAIL": "setup@example.invalid",
}


@dataclass
class StateRepos:
    root: Path
    origin: Path
    work: Path
    real_git: str
    log: Path
    base_env: dict[str, str]

    @property
    def db(self) -> Path:
        return self.work / "state" / "nba_bot.sqlite3"

    @property
    def meta(self) -> Path:
        return self.work / "state" / "meta.json"

    def run(
        self,
        *args: str,
        cwd: Path | None = None,
        input_bytes: bytes | None = None,
        identity: bool = False,
        check: bool = True,
    ) -> subprocess.CompletedProcess[bytes]:
        """Run the real git (never the recording wrapper) for test setup and inspection."""
        env = dict(self.base_env)
        if identity:
            env.update(SETUP_IDENTITY)
        proc = subprocess.run(
            [self.real_git, *args],
            cwd=cwd or self.work,
            env=env,
            input=input_bytes,
            capture_output=True,
            check=False,
        )
        if check and proc.returncode != 0:
            raise AssertionError(f"git {args} failed: {proc.stderr.decode()}")
        return proc

    def git(self, *args: str, cwd: Path | None = None) -> str:
        return self.run(*args, cwd=cwd).stdout.decode().strip()

    def calls(self) -> list[list[str]]:
        """Every git invocation the code under test made, in order."""
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def reset_log(self) -> None:
        self.log.write_text("")

    def branch_sha(self, branch: str, repo: Path | None = None) -> str | None:
        out = self.git(
            "for-each-ref",
            "--format=%(objectname)",
            f"refs/heads/{branch}",
            cwd=repo or self.origin,
        )
        return out or None

    def heads(self) -> set[str]:
        out = self.git("for-each-ref", "--format=%(refname:short)", "refs/heads/", cwd=self.origin)
        return set(out.split())

    def clone(self, name: str) -> Path:
        target = self.root / name
        self.run("clone", "-q", str(self.origin), str(target), cwd=self.root)
        return target

    def commit_state(
        self,
        files: dict[str, bytes],
        message: str = "other",
        branch: str = "bot-data",
        clone_name: str = "other",
    ) -> str:
        """Publish a parentless commit holding `files` to origin's `branch` from another clone."""
        clone = self.root / clone_name
        if not clone.exists():
            clone = self.clone(clone_name)
        lines = []
        for name, data in files.items():
            blob = self.run("hash-object", "-w", "--stdin", cwd=clone, input_bytes=data)
            lines.append(f"100644 blob {blob.stdout.decode().strip()}\t{name}\n")
        tree = self.run("mktree", cwd=clone, input_bytes="".join(lines).encode())
        commit = self.run(
            "commit-tree",
            tree.stdout.decode().strip(),
            "-m",
            message,
            cwd=clone,
            identity=True,
        )
        sha = commit.stdout.decode().strip()
        self.run("push", "-q", "--force", "origin", f"{sha}:refs/heads/{branch}", cwd=clone)
        return sha

    def _publish_tree_commit(
        self,
        entries: dict[str, bytes | dict[str, bytes]],
        ref: str,
        message: str,
        clone_name: str,
    ) -> str:
        """Publish a parentless commit to origin's `ref`; a dict value becomes a subtree."""
        clone = self.root / clone_name
        if not clone.exists():
            clone = self.clone(clone_name)

        def blob_line(name: str, data: bytes) -> str:
            blob = self.run("hash-object", "-w", "--stdin", cwd=clone, input_bytes=data)
            return f"100644 blob {blob.stdout.decode().strip()}\t{name}\n"

        lines = []
        for name, value in entries.items():
            if isinstance(value, dict):
                sub = "".join(blob_line(n, d) for n, d in value.items())
                subtree = self.run("mktree", cwd=clone, input_bytes=sub.encode())
                lines.append(f"040000 tree {subtree.stdout.decode().strip()}\t{name}\n")
            else:
                lines.append(blob_line(name, value))
        tree = self.run("mktree", cwd=clone, input_bytes="".join(lines).encode())
        commit = self.run(
            "commit-tree", tree.stdout.decode().strip(), "-m", message, cwd=clone, identity=True
        )
        sha = commit.stdout.decode().strip()
        self.run("push", "-q", "--force", "origin", f"{sha}:{ref}", cwd=clone)
        return sha

    def commit_state_with_directory_db(
        self,
        inner: dict[str, bytes],
        message: str = "directory",
        branch: str = "bot-data",
        clone_name: str = "other",
    ) -> str:
        """Publish a `branch` commit whose `nba_bot.sqlite3` entry is a tree holding `inner`."""
        return self._publish_tree_commit(
            {"nba_bot.sqlite3": inner}, f"refs/heads/{branch}", message, clone_name
        )

    def tag_state(
        self,
        files: dict[str, bytes],
        tag: str,
        message: str = "tagged",
        clone_name: str = "other",
    ) -> str:
        """Create a lightweight tag `tag` on origin, on a new parentless commit holding `files`."""
        return self._publish_tree_commit(dict(files), f"refs/tags/{tag}", message, clone_name)

    def commit_info(self, sha: str) -> dict[str, str]:
        """Parents, identities, message and tree entries of a commit on origin."""
        fmt = "%P%x00%an%x00%ae%x00%cn%x00%ce%x00%B"
        raw = self.run("log", "-1", f"--format={fmt}", sha, cwd=self.origin).stdout.decode()
        parents, an, ae, cn, ce, message = raw.split("\x00")
        return {
            "parents": parents,
            "author_name": an,
            "author_email": ae,
            "committer_name": cn,
            "committer_email": ce,
            "message": message.strip("\n"),
            "tree": self.git("ls-tree", sha, cwd=self.origin),
        }

    def blob(self, sha: str, name: str) -> bytes:
        return self.run("show", f"{sha}:{name}", cwd=self.origin).stdout

    def commit_count(self, branch: str) -> int:
        return int(self.git("rev-list", "--count", f"refs/heads/{branch}", cwd=self.origin))

    def read_meta(self) -> object:
        return json.loads(self.meta.read_text())


def make_repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StateRepos:
    """Build the repositories; each test file wraps this in its own `repos` fixture."""
    real_git = shutil.which("git")
    assert real_git is not None
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "git_calls.log"
    log.write_text("")
    wrapper = bin_dir / "git"
    wrapper.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        'with open(os.environ["GIT_CALL_LOG"], "a", encoding="utf-8") as fh:\n'
        "    fh.write(json.dumps(sys.argv[1:]) + chr(10))\n"
        f"os.execv({real_git!r}, [{real_git!r}] + sys.argv[1:])\n"
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_") and key not in {"EMAIL", "HOME", "XDG_CONFIG_HOME"}
    }
    env.update(
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / ".config"),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_COUNT="1",
        GIT_CONFIG_KEY_0="user.useConfigOnly",
        GIT_CONFIG_VALUE_0="true",
        GIT_TERMINAL_PROMPT="0",
    )
    # The process under test gets the same environment, with the wrapper first on PATH.
    for key in list(os.environ):
        if key.startswith("GIT_") or key == "EMAIL":
            monkeypatch.delenv(key)
    for key, value in env.items():
        if key.startswith("GIT_") or key in {"HOME", "XDG_CONFIG_HOME"}:
            monkeypatch.setenv(key, value)
    monkeypatch.setenv("GIT_CALL_LOG", str(log))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    state = StateRepos(tmp_path, origin, work, real_git, log, env)
    state.run("init", "-q", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    state.run("clone", "-q", str(origin), str(work), cwd=tmp_path)
    state.run("checkout", "-q", "-b", "main", cwd=work)
    (work / ".gitignore").write_text("state/\n")
    state.run("add", ".gitignore", cwd=work)
    state.run("commit", "-q", "-m", "initial", cwd=work, identity=True)
    state.run("push", "-q", "origin", "main", cwd=work)
    return state
