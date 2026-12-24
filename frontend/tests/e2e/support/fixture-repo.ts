import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

/*
 * Imports a fixture repo (backend/tests/fixtures/repos) for a team. The app only
 * clones https://github.com addresses, so this runs the real import job inside
 * the backend container on a fixture built there (see
 * backend/tests/fixtures/import_into_stack.py). It needs the stack from
 * `docker compose up`, like the rest of the end-to-end tests.
 */
const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../..");

export type FixtureRepo = "single_author" | "even_split" | "moved_code" | "squashed_merge" | "late_large_commit";

/** Imports the fixture for the team and returns the repository's id. */
export function importFixtureRepo(teamId: string, fixture: FixtureRepo): string {
  const output = execFileSync(
    "docker",
    [
      ...["compose", "exec", "-T", "backend"],
      ...["python", "-m", "tests.fixtures.import_into_stack", "--team", teamId, "--fixture", fixture],
    ],
    { cwd: REPO_ROOT, encoding: "utf8", timeout: 60_000 },
  );
  return output.trim().split(/\s+/).at(-1)!;
}
