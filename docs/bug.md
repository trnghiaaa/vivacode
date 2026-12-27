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

### A decision during scoring blames another reviewer

- **Found:** the core gate end-to-end test, PBI-26, week 7.
- **What happens:** right after a student submits, or when the scoring job failed, Viva review (L11) already shows the decision form. Saving is refused, and the page says "Someone else saved a decision while you were reviewing", which is not true, and reloading doesn't help.
- **Why:** the viva is still in the `scoring` state, which L11 shows as submitted. `POST /vivas/{id}/decision` answers `conflict` both for that and for an outdated version, and the page shows one text for every conflict.
- **Fix:** show the server's own message for a conflict, and keep the decision form disabled with "Scoring in progress" until the viva is scored. Decide what a lecturer can do when scoring fails for good, because the viva can't be decided until it is scored.
- **Where:** `frontend/src/features/review/viva-review.tsx` (`DecisionBar`), `backend/src/vivacode/services/reviews.py` (`DECIDABLE_STATES` and the status sent to L11).

### A quote that runs from an answer into its follow-up is not underlined on L11

- **Found:** reading the scoring code while checking the L11 highlights (PBI-24), week 7. Not seen in a real viva yet.
- **What happens:** when the AI quotes the end of an answer and the start of the follow-up's answer as one phrase, the quote shows on the score card but nothing is underlined in the transcript.
- **Why:** scoring joins a question's answers into one text before it checks the quotes (`_scoring_questions()`), while the review page looks for each quote in one answer at a time.
- **Fix:** look for the quotes in the question's joined answers, then split each range back over the answers it covers.
- **Where:** `frontend/src/lib/evidence.ts` (`evidenceRanges()`), `frontend/src/features/review/review-columns.tsx` (`TranscriptColumn`), `frontend/src/components/transcript-block.tsx`.

### After deleting all course data, Generate questions no longer works

- **Found:** checking L4 against the backend, PBI-37, week 8.
- **What happens:** a lecturer deletes all course data on L4, imports the repositories again and presses Generate questions on L5. If questions had been generated before, the request is accepted and nothing happens. If vivas had been opened before, it is refused with "Questions cannot be generated after vivas are opened.", and L6 still says the timing is locked, with "0 students have started a viva". Building one student's pool at a time on L9 (Generate pool) works in both cases.
- **Why:** the delete keeps the assignment's old `generate` job, `vivas_opened_at` and `settings_locked_at`. `enqueue_question_generation()` answers with the last job instead of starting a new one, and refuses once `vivas_opened_at` is set.
- **Fix:** decide with "Rows the privacy deletes keep" in [fix-later.md](fix-later.md) whether a course delete gives the assignments a fresh start. If so, clear `vivas_opened_at` and `settings_locked_at` in the course delete, and either delete the course's `generate` jobs or start a new job when the last one is done and no questions are left.
- **Where:** `backend/src/vivacode/services/privacy.py` (`_course_data()`), `backend/src/vivacode/services/questions.py` (`enqueue_question_generation()`).

### Rows of big numbers with a grey note fail axe

- **Found:** running axe on ST1 with a viva that can be taken, PBI-34, week 8.
- **What happens:** axe reports `definition-list` (serious) on every `StatRow` with a `note` under a number, such as the card of a viva that is ready on Student home (ST1). The end-to-end test misses it because it signs in as demo student 1, whose viva is already submitted and has no such rows.
- **Why:** `StatRow` puts the note, and anything in `extra`, in the group next to the `<dd>`, and a group in a `<dl>` may hold only `<dt>` and `<dd>`.
- **Fix:** move the note and `extra` inside the `<dd>`, or give each its own `<dd>`, and check a ready viva on ST1 with axe in the end-to-end test (demo student 2 has one).
- **Where:** `frontend/src/components/stat-row.tsx`, `frontend/tests/e2e/student-home.spec.ts`.

### Two links inside a sentence are not underlined

- **Found:** running axe on L4 for a course with no co-owner, PBI-36, week 9.
- **What happens:** axe reports `link-in-text-block` (serious) on "People" in "To hand the course over, first invite another lecturer as a co-owner on People." The link looks almost the same as the text around it. L5 has the same kind of link in the line that says how many students still need a pool; that one was found by reading the code, not with axe.
- **Why:** links have no underline by default. `Notice` adds one to the links inside it, but these two sentences are not in a `Notice`.
- **Fix:** add `[&_a]:underline` to both sentences, as `Notice` does, and check both pages with axe.
- **Where:** `frontend/src/features/courses/settings-view.tsx` (`noCoOwners`), `frontend/src/features/assignments/assignment-overview.tsx` (`needPools`).

### The production image can't find the AI prompts

- **Found:** installing the backend the way the production image does, PBI-43, week 9. Reproduced on Windows with `uv sync --frozen --no-dev --no-editable`, not in Docker or on the live site.
- **What happens:** `load_prompt()` raises `PromptError: No prompt found`, so question generation, follow-ups and scoring would all fail in production. Local Docker and the tests are fine.
- **Why:** the prompt folder is found from the source file's own path (`parents[3] / "prompts"`). The production stage installs the package with `--no-editable`, so that file is in the virtual environment and the path points to a folder that doesn't exist. The prompts themselves are in the image, in `/app/prompts`.
- **Fix:** also look in the working folder (`/app`), as `seed_folder()` in `seed_repos.py` does, or ship the prompts inside the package. Then load a prompt in the built production image to check it.
- **Where:** `backend/src/vivacode/ai/prompts.py`, `backend/Dockerfile` (prod stage).

### Good questions are dropped because the AI miscounts line numbers

- **Found:** generating the demo questions with Groq (`openai/gpt-oss-120b`), PBI-43, week 9.
- **What happens:** the AI quotes the right code but gives line numbers that are off by one to three lines. The validator then rejects the question ("The quoted snippet does not match the cited lines"). For demo student 1, 9 of 12 questions failed the first check, almost all for this reason; 3 were still dropped after two retries, and the pool took 14 calls. With the line numbers corrected before the check, the other four pools took 1 to 4 calls each. Pools end up short, and the retries use up Groq's free limit.
- **Why:** `validate_question()` compares the snippet only with the lines the AI cited. A retry sends the same code back with the same error, and the AI often miscounts again.
- **Fix:** when the snippet doesn't match, look for it in the cited file. If it is there exactly once, use those lines and go on with the other checks, so ownership is still checked on the real lines. Keep rejecting it when it is missing or found more than once.
- **Where:** `backend/src/vivacode/questions/validator.py` (`validate_question`), with cases in `backend/tests/unit/test_question_validator.py`.

### Resetting a viva again can lose a later closing date staff chose

- **Found:** reviewing the reset route (PBI-35), week 9, with a small test. The pages can't cause it yet, because the reset form has no deadline picker.
- **What happens:** staff reset a viva with a chosen `closes_at`, say 10 days away, and later reset the new attempt without choosing a date. If that attempt still needs questions, the next one closes with the assignment, or 48 hours after it opens if that is later, instead of keeping the 10 days. Section 12 says the default is never earlier than the current closing date.
- **Why:** when questions are needed, `reset_viva()` works out the date from the assignment and the accommodation only, and sets `deadline_override` to nothing. When the new attempt opens straight away, it does use the old attempt's date.
- **Fix:** keep the old attempt's `deadline_override` when it is later than the default. If it passes before the attempt opens, start the 48 hours at opening, so the attempt can't get stuck. Add a test for both, before or with the deadline picker ("Reset form has no deadline picker yet" in [fix-later.md](fix-later.md)).
- **Where:** `backend/src/vivacode/services/reviews.py` (`reset_viva()`), `backend/src/vivacode/services/question_approval.py` (`_resolve_open_deadline()`).
