# Known bugs

Bugs we know about but haven't fixed yet. Remove an entry once its fix is merged into `dev`. Placeholders and decisions to revisit, which aren't bugs, go in [fix-later.md](fix-later.md) instead.

### A server error stays on a form after a later check fails

- **Found:** PBI-07, connecting L1-L5 and L7 to the backend, week 6.
- **What happens:** on Add a student (L3), add a student who is already in the course: the form shows "This student is already in …". Then type a name over 100 characters and press Add student again. The field error appears, but the old server message stays above the form, so the form shows two problems, one of them out of date.
- **Why:** `setFormError(null)` runs only when the fields pass the Zod checks, inside `handleSubmit`'s success callback. New course (L1), New assignment (L2) and the other forms built the same way do the same.
- **Fix:** clear the server message whenever the form is submitted, for example in `handleSubmit`'s second (invalid) callback as well, or when any field changes.
- **Where:** `frontend/src/features/courses/add-student-form.tsx` (`onSubmit`), and the same pattern in `new-course-form.tsx`, `new-assignment-form.tsx` and `add-team-form.tsx`.
