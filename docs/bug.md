# Known bugs

Bugs we know about but haven't fixed yet. Remove an entry once its fix is merged into `dev`. Placeholders and decisions to revisit, which aren't bugs, go in [fix-later.md](fix-later.md) instead.

### A team with no Git authors can never generate questions

- **Found:** PBI-15, connecting L7 author mapping and L8, week 6.
- **What happens:** a repository is analysed but no Git author is found, for example when every commit up to the chosen commit is a starter template commit. L5 then keeps "Authors mapped" as not started for that team, so the team never counts as ready to generate, and L7 has nothing to map that would change this.
- **Why:** `_team_pipeline_status` sets `authors_mapped` to `not_started` whenever `total_aliases == 0`, even after the repository is analysed. Template commits are left out of the authors in `read_commit_author_counts` and `blame_file`, so this case is reachable.
- **Fix:** decide what the step means with no authors. Either mark it done (nothing left to map) or show a clear failed state on L5 and L7 that says no student commits were found, so the lecturer knows to pick another commit or check the repository.
- **Where:** `backend/src/vivacode/services/assignments.py` (`_team_pipeline_status`), and `frontend/src/features/assignments/assignment-overview.tsx` if the step gets a new state.

### Resend and staff invites say "sent" when the email failed

- **Found:** checking L3 against the backend, week 7.
- **What happens:** on People (L3), Resend on a student or staff row, or Invite on the staff form, always says the invite was sent. If the email fails (SMTP down, Resend refuses it), the invite is still saved and the page still says sent. Send invite and Send all now say when no email went out, because `POST /courses/{id}/invites` answers with how many were sent.
- **Why:** `POST /invites/{id}/resend` and `POST /courses/{id}/staff-invites` answer 204 whatever `_deliver_emails()` returned, so the page cannot tell.
- **Fix:** return the delivered count (or a `sent` flag) from both routes, as `POST /courses/{id}/invites` does, update the API section and the generated types, and show the "could not be sent" message on L3 when it is 0.
- **Where:** `backend/src/vivacode/services/invites.py` (`resend_invite`, `create_staff_invite`), `backend/src/vivacode/api/` invite and course routes; `frontend/src/features/courses/people-view.tsx` (`resend`) and `staff-invite-form.tsx`.

### Remove on the review desk has a different spoken name

- **Found:** axe (`label-content-name-mismatch`, serious) in the core gate end-to-end test, PBI-26, week 7.
- **What happens:** on Viva review (L11), each column's button shows "Remove" but its accessible name is "Put Transcript back on the shelf", so someone using voice control who says "Remove" can't press it.
- **Fix:** start the accessible name with the visible word, for example "Remove Transcript from the desk".
- **Where:** `frontend/messages/en.json` (`vivaReview.remove`). Then remove its entries from `KNOWN_ISSUES` in `frontend/tests/e2e/support/axe.ts`.

### The viva summary's list has score bars inside it

- **Found:** axe (`definition-list`, serious) in the core gate end-to-end test, PBI-26, week 8. It only shows once a viva has scores.
- **What happens:** on Viva review (L11), the summary row is a `<dl>`, but each group also holds the score bar, and the flags group can hold "On Questions …", next to its `<dt>` and `<dd>`. A screen reader can read the terms and values wrongly.
- **Fix:** move the score bar and the "On Questions …" text inside the group's `<dd>`.
- **Where:** `frontend/src/features/review/viva-review.tsx` (the `<dl>` with `summary` as its name). Then remove its entry from `KNOWN_ISSUES` in `frontend/tests/e2e/support/axe.ts`.

### A decision during scoring blames another reviewer

- **Found:** the core gate end-to-end test, PBI-26, week 7.
- **What happens:** right after a student submits, or when the scoring job failed, Viva review (L11) already shows the decision form. Saving is refused, and the page says "Someone else saved a decision while you were reviewing", which is not true, and reloading doesn't help.
- **Why:** the viva is still in the `scoring` state, which L11 shows as submitted. `POST /vivas/{id}/decision` answers `conflict` both for that and for an outdated version, and the page shows one text for every conflict.
- **Fix:** show the server's own message for a conflict, and keep the decision form disabled with "Scoring in progress" until the viva is scored. Decide what a lecturer can do when scoring fails for good, because the viva can't be decided until it is scored.
- **Where:** `frontend/src/features/review/viva-review.tsx` (`DecisionBar`), `backend/src/vivacode/services/reviews.py` (`DECIDABLE_STATES` and the status sent to L11).
