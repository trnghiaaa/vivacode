# Known bugs

Bugs we know about but haven't fixed yet. Remove an entry once its fix is merged into `dev`. Placeholders and decisions to revisit, which aren't bugs, go in [fix-later.md](fix-later.md) instead.

### A server error stays on a form after a later check fails

- **Found:** PBI-07, connecting L1-L5 and L7 to the backend, week 6.
- **What happens:** on Add a student (L3), add a student who is already in the course: the form shows "This student is already in …". Then type a name over 100 characters and press Add student again. The field error appears, but the old server message stays above the form, so the form shows two problems, one of them out of date.
- **Why:** `setFormError(null)` runs only when the fields pass the Zod checks, inside `handleSubmit`'s success callback. New course (L1), New assignment (L2) and the other forms built the same way do the same.
- **Fix:** clear the server message whenever the form is submitted, for example in `handleSubmit`'s second (invalid) callback as well, or when any field changes.
- **Where:** `frontend/src/features/courses/add-student-form.tsx` (`onSubmit`), and the same pattern in `new-course-form.tsx`, `new-assignment-form.tsx` and `add-team-form.tsx`.

### A team with no Git authors can never generate questions

- **Found:** PBI-15, connecting L7 author mapping and L8, week 6.
- **What happens:** a repository is analysed but no Git author is found, for example when every commit up to the chosen commit is a starter template commit. L5 then keeps "Authors mapped" as not started for that team, so the team never counts as ready to generate, and L7 has nothing to map that would change this.
- **Why:** `_team_pipeline_status` sets `authors_mapped` to `not_started` whenever `total_aliases == 0`, even after the repository is analysed. Template commits are left out of the authors in `read_commit_author_counts` and `blame_file`, so this case is reachable.
- **Fix:** decide what the step means with no authors. Either mark it done (nothing left to map) or show a clear failed state on L5 and L7 that says no student commits were found, so the lecturer knows to pick another commit or check the repository.
- **Where:** `backend/src/vivacode/services/assignments.py` (`_team_pipeline_status`), and `frontend/src/features/assignments/assignment-overview.tsx` if the step gets a new state.
