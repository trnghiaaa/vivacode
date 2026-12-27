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

The Git work is in `vivacode.repo_builder`, shared with the demo seed.

In tests, use the session fixture `fixture_repos` from `tests/conftest.py`.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from vivacode.repo_builder import Identity, ScriptedCommit, build_git_repo, git

__all__ = ["BuiltRepo", "build_all", "build_repo", "fixture_names", "git"]

REPOS_DIR = Path(__file__).resolve().parent / "repos"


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


def _identity(script: dict[str, Any], who: str | dict[str, str]) -> Identity:
    """`who` is an author key from `authors`, or an inline {name, email}."""
    if isinstance(who, dict):
        return Identity(who["name"], who["email"])
    person = script["authors"][who]
    return Identity(person["name"], person["emails"][0])


def _scripted_commit(script: dict[str, Any], commit: dict[str, Any]) -> ScriptedCommit:
    committer_date = commit.get("committer_date")
    return ScriptedCommit(
        author=_identity(script, commit["author"]),
        committer=_identity(script, commit.get("committer", commit["author"])),
        date=str(commit["date"]),
        committer_date=str(committer_date) if committer_date is not None else None,
        message=commit["message"],
        files=commit.get("files") or {},
        delete=commit.get("delete") or [],
        rename=commit.get("rename") or {},
        tag=commit.get("tag"),
    )


def build_repo(name: str, dest_root: Path) -> BuiltRepo:
    """Build fixture `name` into `dest_root/name` (replacing any old copy)."""
    folder = REPOS_DIR / name
    script = load_yaml(folder / "script.yaml")
    expected_path = folder / "expected.yaml"
    expected = load_yaml(expected_path) if expected_path.is_file() else {}

    repo = dest_root / name
    if repo.exists():
        shutil.rmtree(repo)
    hashes = build_git_repo(repo, [_scripted_commit(script, c) for c in script["commits"]])
    commits = {commit["id"]: sha for commit, sha in zip(script["commits"], hashes, strict=True)}
    return BuiltRepo(name=name, path=repo, script=script, expected=expected, commits=commits)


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
