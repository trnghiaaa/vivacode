"""Build a small Git repository from a list of scripted commits.

Used by the demo seed (`seed_repos.py`) and by the fixture repos in
`tests/fixtures/build_repos.py`; no request ever reaches it. Builds are repeatable:
the names, dates and contents come from the script and the user's own Git config is
ignored, so the same commits give the same hashes on every machine.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_BRANCH = "main"
# Building never waits for anything, so a git that takes this long is stuck. The seed
# runs before the server starts and must not hold it up.
GIT_TIMEOUT_SECONDS = 60

_GIT_OPTIONS = [
    "-c",
    "core.autocrlf=false",
    "-c",
    "core.eol=lf",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "tag.gpgsign=false",
    "-c",
    f"init.defaultBranch={DEFAULT_BRANCH}",
    "-c",
    "core.hooksPath=.git/no-hooks",
]


@dataclass(frozen=True)
class Identity:
    name: str
    email: str


@dataclass(frozen=True)
class ScriptedCommit:
    """One commit: the files it writes (whole contents), deletes and renames."""

    author: Identity
    date: str
    message: str
    files: Mapping[str, str] = field(default_factory=dict)
    delete: Sequence[str] = ()
    rename: Mapping[str, str] = field(default_factory=dict)
    committer: Identity | None = None
    committer_date: str | None = None
    tag: str | None = None


def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        LC_ALL="C",
        TZ="UTC",
    )
    return env


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        ["git", *_GIT_OPTIONS, *args],
        cwd=repo,
        env=env or _git_env(),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=GIT_TIMEOUT_SECONDS,
    )
    return result.stdout


def _apply_files(repo: Path, commit: ScriptedCommit) -> None:
    for old, new in commit.rename.items():
        (repo / new).parent.mkdir(parents=True, exist_ok=True)
        (repo / old).rename(repo / new)
    for rel in commit.delete:
        (repo / rel).unlink()
    for rel, content in commit.files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)


def build_git_repo(repo: Path, commits: Sequence[ScriptedCommit]) -> list[str]:
    """Create the repository in the new folder `repo`; returns each commit's hash."""
    repo.mkdir(parents=True)
    git(repo, "init", "--quiet")
    hashes: list[str] = []
    for commit in commits:
        _apply_files(repo, commit)
        git(repo, "add", "--all")
        committer = commit.committer or commit.author
        env = _git_env()
        env.update(
            GIT_AUTHOR_NAME=commit.author.name,
            GIT_AUTHOR_EMAIL=commit.author.email,
            GIT_AUTHOR_DATE=commit.date,
            GIT_COMMITTER_NAME=committer.name,
            GIT_COMMITTER_EMAIL=committer.email,
            GIT_COMMITTER_DATE=commit.committer_date or commit.date,
        )
        git(repo, "commit", "--quiet", "--no-verify", "-m", commit.message.strip(), env=env)
        hashes.append(git(repo, "rev-parse", "HEAD").strip())
        if commit.tag:
            git(repo, "tag", commit.tag, env=env)
    return hashes
