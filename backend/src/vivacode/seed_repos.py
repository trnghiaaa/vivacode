"""The two demo Git repos: built on disk from `seed/repos/`, then imported.

Each repo is a folder with a `commits.json` and one folder per commit that holds the
files the commit writes, in full. Nothing is downloaded: the repo is built in a
temporary folder and goes through the same import job as a real one, so the authorship
map, hot spots and flags on the pages come from the real analysis.
"""

import json
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from vivacode.config import Settings
from vivacode.jobs import JobContext
from vivacode.models import Assignment, Job, Repository, Team
from vivacode.repo_builder import Identity, ScriptedCommit, build_git_repo
from vivacode.services.repositories import make_import_job_handler

# A GitHub user name has at most 39 characters, so this address can never be somebody's
# real repo. Nothing opens it: the import below reads the copy on disk.
DEMO_REPO_OWNER = "vivacode-demo-data-not-a-real-github-account"


def seed_folder() -> Path:
    """`backend/seed`, next to the source or, in the production image, in /app."""
    candidates = (Path(__file__).resolve().parents[2] / "seed", Path.cwd() / "seed")
    for folder in candidates:
        if (folder / "repos").is_dir():
            return folder
    raise FileNotFoundError(
        "The demo repos were not found. Run the seed from the backend folder "
        f"(looked in {' and '.join(str(folder) for folder in candidates)})."
    )


@dataclass(frozen=True)
class DemoRepo:
    folder: str

    @property
    def url(self) -> str:
        return f"https://github.com/{DEMO_REPO_OWNER}/{self.folder}"


LIBRARY_LOANS = DemoRepo("library-loans")
STUDY_PLANNER = DemoRepo("study-planner")


def scripted_commits(
    repo: DemoRepo, authors: Mapping[str, Identity], deadline: datetime
) -> list[ScriptedCommit]:
    """The repo's commits, written by `authors` and dated before `deadline`."""
    root = seed_folder() / "repos" / repo.folder
    script = json.loads((root / "commits.json").read_text(encoding="utf-8"))
    commits = []
    for entry in script["commits"]:
        files_root = root / "commits" / entry["folder"]
        date = deadline.astimezone(UTC) - timedelta(hours=entry["hours_before_deadline"])
        commits.append(
            ScriptedCommit(
                author=authors[entry["author"]],
                date=date.isoformat(timespec="seconds"),
                message=entry["message"],
                files={
                    path.relative_to(files_root).as_posix(): path.read_text(encoding="utf-8")
                    for path in sorted(files_root.rglob("*"))
                    if path.is_file()
                },
            )
        )
    return commits


def import_demo_repo(
    session: Session,
    settings: Settings,
    *,
    repo: DemoRepo,
    team: Team,
    assignment: Assignment,
    authors: Mapping[str, Identity],
    at: datetime,
) -> Repository:
    """Build the repo and run the real import job on it, inside the caller's transaction.

    `at` is when the pages say it was imported.

    The job opens and commits its own sessions. They share the caller's connection and
    only release savepoints, so nothing is saved until the caller commits.
    """
    connection = session.connection()
    factory = sessionmaker(
        bind=connection,
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    repository = Repository(
        team_id=team.id, url=repo.url, commit_ref_kind="before_deadline", created_at=at
    )
    session.add(repository)
    session.flush()
    # Saved as running, so the backend's worker never picks it up.
    job = Job(
        type="import",
        target_id=repository.id,
        course_id=assignment.course_id,
        status="running",
        attempts=1,
        started_at=at,
        created_at=at,
    )
    session.add(job)
    session.flush()

    with tempfile.TemporaryDirectory(prefix="vivacode-seed-") as folder:
        source = Path(folder) / repo.folder
        build_git_repo(source, scripted_commits(repo, authors, min(assignment.deadline, at)))
        make_import_job_handler(settings, _clone_source_resolver=lambda _repo: source)(
            JobContext(
                job_id=job.id,
                job_type="import",
                target_id=repository.id,
                course_id=assignment.course_id,
                session_factory=factory,
            )
        )

    session.refresh(repository)
    session.refresh(job)
    job.status = "done"
    job.progress = 100
    job.finished_at = at
    repository.analysed_at = at
    session.flush()
    return repository
