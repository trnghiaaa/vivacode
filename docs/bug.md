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

### The question pool's list has headings inside it

- **Found:** axe (`aria-required-children`, critical) in the question review end-to-end test, PBI-18, week 7.
- **What happens:** on Question review (L9), a screen reader announces the pool as a list, but its direct children are the type headings ("Explain", "Why") as well as questions, so the list and its item count can be read wrongly.
- **Fix:** one list per type, each named by its heading, instead of one list around everything.
- **Where:** `frontend/src/features/questions/question-review.tsx` (the `role="list"` block). Then remove its entry from `KNOWN_ISSUES` in `frontend/tests/e2e/support/axe.ts`; the test finds the list by its name, "Question pool", so update that too.

### Next to approve has a different spoken name

- **Found:** axe (`label-content-name-mismatch`, serious) in the question review end-to-end test, PBI-18, week 7.
- **What happens:** the button on L9 shows "Next to approve →" but its accessible name is "Next student who needs approval", so someone using voice control who says what they see can't press it.
- **Fix:** start the accessible name with the visible words, for example "Next to approve: next student who needs approval".
- **Where:** `frontend/messages/en.json` (`questions.nav.nextLabel`). Then remove its entry from `KNOWN_ISSUES` in `frontend/tests/e2e/support/axe.ts`.

### Long code can't be scrolled with the keyboard

- **Found:** axe (`scrollable-region-focusable`, serious) in the question review end-to-end test, PBI-18, week 7.
- **What happens:** when the code beside a question is longer or wider than its panel, only a mouse or touch can scroll it, because nothing in the panel takes keyboard focus. The same component shows code on L8, L11 and the student's viva (ST4).
- **Fix:** give the scrolling box `tabIndex={0}` and an accessible name.
- **Where:** `frontend/src/components/code-viewer.tsx` (the `overflow-auto` box). Then remove its entry from `KNOWN_ISSUES` in `frontend/tests/e2e/support/axe.ts`.
