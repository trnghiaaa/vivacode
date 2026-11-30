"""Build the fixture Git repos from their scripts (design section 16, guide 7.1).

Git cannot store a repository inside a repository cleanly, so each fixture is a
folder in `repos/` with:

- `script.yaml`: the commits to make (author, committer, date, files);
- `expected.yaml`: the authorship, owners, hot spots and flags the analysis
  must find (format in `repos/README.md`).

Builds are repeatable: dates, names and file contents are fixed and the user's
Git config is ignored, so every laptop and CI get the same commit hashes.

From the backend folder::

    uv run python tests/fixtures/build_repos.py --out /tmp/fixtures
    uv run python tests/fixtures/build_repos.py --out /tmp/fixtures even_split

In tests, use the session fixture `fixture_repos` from `tests/conftest.py`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

REPOS_DIR = Path(__file__).resolve().parent / "repos"
DEFAULT_BRANCH = "main"


@dataclass
class BuiltRepo:
    name: str
    path: Path
    script: dict[str, Any]
    expected: dict[str, Any]
    # Commit id from script.yaml -> full commit hash.
    commits: dict[str, str] = field(default_factory=dict)

    @property
    def head(self) -> str:
        return self.commits[self.script["commits"][-1]["id"]]


def fixture_names() -> list[str]:
    return sorted(p.parent.name for p in REPOS_DIR.glob("*/script.yaml"))


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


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


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        ["git", *_GIT_OPTIONS, *args],
        cwd=repo,
        env=env or _git_env(),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout


def _identity(script: dict[str, Any], who: str | dict[str, str]) -> tuple[str, str]:
    """`who` is an author key from `authors`, or an inline {name, email}."""
    if isinstance(who, dict):
        return who["name"], who["email"]
    person = script["authors"][who]
    return person["name"], person["emails"][0]


def _apply_files(repo: Path, commit: dict[str, Any]) -> None:
    for old, new in (commit.get("rename") or {}).items():
        (repo / new).parent.mkdir(parents=True, exist_ok=True)
        (repo / old).rename(repo / new)
    for rel in commit.get("delete") or []:
        (repo / rel).unlink()
    for rel, content in (commit.get("files") or {}).items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)


def build_repo(name: str, dest_root: Path) -> BuiltRepo:
    """Build fixture `name` into `dest_root/name` (replacing any old copy)."""
    folder = REPOS_DIR / name
    script = load_yaml(folder / "script.yaml")
    expected_path = folder / "expected.yaml"
    expected = load_yaml(expected_path) if expected_path.is_file() else {}

    repo = dest_root / name
    if repo.exists():
        shutil.rmtree(repo)
    repo.mkdir(parents=True)
    git(repo, "init", "--quiet")

    built = BuiltRepo(name=name, path=repo, script=script, expected=expected)
    for commit in script["commits"]:
        _apply_files(repo, commit)
        git(repo, "add", "--all")

        author_name, author_email = _identity(script, commit["author"])
        committer_name, committer_email = _identity(
            script, commit.get("committer", commit["author"])
        )
        author_date = str(commit["date"])
        env = _git_env()
        env.update(
            GIT_AUTHOR_NAME=author_name,
            GIT_AUTHOR_EMAIL=author_email,
            GIT_AUTHOR_DATE=author_date,
            GIT_COMMITTER_NAME=committer_name,
            GIT_COMMITTER_EMAIL=committer_email,
            GIT_COMMITTER_DATE=str(commit.get("committer_date", author_date)),
        )
        git(repo, "commit", "--quiet", "--no-verify", "-m", commit["message"].strip(), env=env)
        built.commits[commit["id"]] = git(repo, "rev-parse", "HEAD").strip()
        if commit.get("tag"):
            git(repo, "tag", commit["tag"], env=env)
    return built


def build_all(dest_root: Path, names: list[str] | None = None) -> dict[str, BuiltRepo]:
    return {name: build_repo(name, dest_root) for name in (names or fixture_names())}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "names", nargs="*", help=f"fixtures to build (default: all of {fixture_names()})"
    )
    parser.add_argument(
        "--out", type=Path, help="folder to build into (default: a new temp folder)"
    )
    args = parser.parse_args(argv)

    dest = args.out or Path(tempfile.mkdtemp(prefix="vivacode-fixtures-"))
    dest.mkdir(parents=True, exist_ok=True)
    for name, built in build_all(dest, args.names or None).items():
        print(f"{name}: {built.path} ({len(built.commits)} commits, HEAD {built.head[:12]})")


if __name__ == "__main__":
    sys.exit(main())
