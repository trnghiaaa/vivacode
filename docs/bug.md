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
- **Fix:** decide with "Rows the privacy deletes keep" in [fix-later.md](fix-later.md) whether a course delete gives the assignments a fresh start. If so, clear only `vivas_opened_at` in the course delete (`settings_locked_at` must stay, because the delete rules in M2 rely on it), and either delete the course's `generate` jobs or start a new job when the last one is done and no questions are left. The timing then stays locked, so also change the L6 message for when no started vivas are left: it must not say "0 students have started a viva".
- **Where:** `backend/src/vivacode/services/privacy.py` (`_course_data()`), `backend/src/vivacode/services/questions.py` (`enqueue_question_generation()`), `frontend/src/features/assignments/assignment-settings.tsx` and `timing.locked` in `frontend/messages/en.json` (the L6 message).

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

### A table wider than the window can't be scrolled with the keyboard

- **Found:** axe at 390 px wide, checking AI usage (L12), PBI-46, week 10. People (L3) has it too.
- **What happens:** in a very narrow window or at high zoom, a wide table scrolls sideways inside its own box, but the box can't take the keyboard focus, so someone without a mouse may not reach the last columns (axe rule `scrollable-region-focusable`). At 768 px, the narrowest width the lecturer pages are designed for, L12 has no problem.
- **Why:** the shared table wraps every table in an `overflow-x-auto` box with no `tabIndex`.
- **Fix:** make the box focusable (`tabIndex={0}`, with `role="region"` and the table's name) only while its content is wider than the box, so other tables don't get an extra tab stop.
- **Where:** `frontend/src/components/ui/table.tsx` (`Table`).

### Scoring can use up the AI limit while students take their vivas

- **Found:** the load test (PBI-55), week 9: 20 students at real speed, 8,000 tokens a minute. A second run gave the same result.
- **What happens:** when one student submits, scoring can use up the minute's tokens. Another student's next question then fails with `ai_unavailable`: they see "A short pause" and have to press Try again. The scoring job can fail the same way, which leaves that viva without scores. The load test fails because of this. In production a refused call goes to the fallback model first, so it should happen less often.
- **Why:** follow-ups and scoring use the same Groq model first, so they share its limit. The job worker scores a submitted viva at once, in one call of about 2,500 tokens in the load test, and nothing checks whether live vivas need the tokens. A refused call is tried once more, after at most 1 second for a follow-up and 5 for scoring, which is often too soon.
- **Fix:** make scoring wait until live vivas leave room in the limit, as design section 9 says ("scoring waits in a background queue until there is room"), and don't fail the job on a rate limit. Then run the load test at speed 1: a faster run doesn't show the problem. A fix is under way (PBI-23).
- **Where:** `backend/src/vivacode/services/scoring.py` (`run_scoring_job`), `backend/src/vivacode/ai/router.py` (`ROUTING_TABLE`, `_retry_delay`), `backend/src/vivacode/jobs/worker.py`.

### A commit flag loses its file when a Git author is mapped wrongly and corrected

- **Found:** checking the L8 flags against the `even_split` fixture, PBI-30, week 9.
- **What happens:** on L7, map a Git email so that a commit mismatch goes away (its author and committer become the same student), then map it back. The flag returns, but without its file: L8 has no "Show file" link for it. L11 no longer ties it to a question, or shows it to a teammate who was asked about that file. The same goes for a commit that is first flagged after an author change. Importing the repository again brings the file back.
- **Why:** `CommitCheck` doesn't store the commit's file. `recompute_repository_integrity_flags()` reads it from the flags that exist before the change, so once a flag is gone its file is lost.
- **Fix:** store the file on `CommitCheck` at import (a migration) and use it when the flags are worked out again. Add a test that maps an author wrongly and back.
- **Where:** `backend/src/vivacode/services/authorship.py` (`recompute_repository_integrity_flags()`), `backend/src/vivacode/models/repos.py` (`CommitCheck`).

### A NUL character in a text field causes a server error

- **Found:** checking the survey comment after the appeal work (PBI-66), week 10.
- **What happens:** a request with a NUL character (`\u0000`) in one of these fields gets a 500 error instead of a message about the field: the survey comment (ST5), the name on Account and on accepting an invite, a course's name, code or term, an assignment's title, a team's name, a student's name or ID when added by hand, and the note of a shorter viva. Nothing is saved or damaged. It is unlikely from the keyboard, but anyone who can send the request can cause it, students included.
- **Why:** PostgreSQL text can't hold a NUL, and these fields don't check for one. Questions, staff notes, appeals, CSV files and repository settings already do. The `file` query on `GET /repositories/{id}/authorship` has no check either, but was not tested on an analysed repository.
- **Fix:** use `no_nul` on the shared types `Name100`, `Name200` and `ShortText`, on `SurveyRequest.comment` and on `AccommodationRequest.note`, and refuse a NUL where the display name is checked. Test each field.
- **Where:** `backend/src/vivacode/schemas/common.py`, `vivas.py` and `questions.py`; the two display name checks in `backend/src/vivacode/services/auth.py`.
