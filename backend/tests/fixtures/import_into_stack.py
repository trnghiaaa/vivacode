"""Import a fixture repo into the running local stack, for the end-to-end tests.

The app only clones `https://github.com/...` and that rule stays as it is, so a
browser test can't import a fixture repo through L7. This runs the real import
job (clone, authorship, hot spots) on a fixture built on disk, through the same
test-only clone source the backend tests use, and saves the result for a team
that already exists. Everything after the import goes through the app.

From the repo root, with the stack up::

    docker compose exec -T backend python -m tests.fixtures.import_into_stack \
        --team <team id> --fixture single_author

Prints the repository id. Local and CI only: it refuses to run anywhere else.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select
from tests.fixtures.build_repos import build_repo, fixture_names

from vivacode.config import get_settings
from vivacode.db import configure_database, get_session_factory
from vivacode.jobs.handlers import JobContext
from vivacode.models import Assignment, Job, Repository, Team
from vivacode.services.repositories import make_import_job_handler

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def import_fixture(team_id: uuid.UUID, fixture: str) -> uuid.UUID:
    settings = get_settings()
    if urlsplit(settings.frontend_url).hostname not in LOCAL_HOSTS:
        raise SystemExit("Fixture repos are only imported into a local or CI stack.")
    configure_database(settings.database_url)
    factory = get_session_factory()

    with tempfile.TemporaryDirectory(prefix="vivacode-e2e-") as folder:
        built = build_repo(fixture, Path(folder))
        with factory() as session:
            team = session.get(Team, team_id)
            assignment = session.get(Assignment, team.assignment_id) if team else None
            if assignment is None:
                raise SystemExit(f"No team {team_id}.")
            if session.scalar(select(Repository.id).where(Repository.team_id == team_id)):
                raise SystemExit(f"Team {team_id} already has a repository.")
            repository = Repository(
                team_id=team_id,
                url=f"https://github.com/vivacode-fixtures/{fixture}",
                commit_ref_kind="hash",
                commit_ref=built.head,
            )
            session.add(repository)
            session.flush()
            # Saved as running, so the backend's own worker never picks it up and
            # tries to clone the address above.
            job = Job(
                type="import",
                target_id=repository.id,
                course_id=assignment.course_id,
                status="running",
                attempts=1,
                started_at=datetime.now(UTC),
            )
            session.add(job)
            session.commit()
            repository_id, job_id, course_id = repository.id, job.id, assignment.course_id

        status, error = "failed", "The fixture import failed."
        try:
            run_import = make_import_job_handler(
                settings, _clone_source_resolver=lambda _repo: built.path
            )
            run_import(
                JobContext(
                    job_id=job_id,
                    job_type="import",
                    target_id=repository_id,
                    course_id=course_id,
                    session_factory=factory,
                )
            )
            status, error = "done", None
        finally:
            with factory() as session:
                finished = session.get(Job, job_id)
                if finished is not None:
                    finished.status = status
                    finished.error = error
                    finished.finished_at = datetime.now(UTC)
                    if status == "done":
                        finished.progress = 100
                    session.commit()
    return repository_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--team", type=uuid.UUID, required=True)
    parser.add_argument("--fixture", choices=fixture_names(), required=True)
    args = parser.parse_args(argv)
    print(import_fixture(args.team, args.fixture))
    return 0


if __name__ == "__main__":
    sys.exit(main())
