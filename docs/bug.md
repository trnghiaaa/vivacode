# Known bugs

Bugs we know about but haven't fixed yet. Remove an entry once its fix is merged into `dev`. Placeholders and decisions to revisit, which aren't bugs, go in [fix-later.md](fix-later.md) instead.

### A decision during scoring blames another reviewer

- **Found:** the core gate end-to-end test, PBI-26, week 7.
- **What happens:** right after a student submits, or when the scoring job failed, Viva review (L11) already shows the decision form. Saving is refused, and the page says "Someone else saved a decision while you were reviewing", which is not true, and reloading doesn't help.
- **Why:** the viva is still in the `scoring` state, which L11 shows as submitted. `POST /vivas/{id}/decision` answers `conflict` both for that and for an outdated version, and the page shows one text for every conflict.
- **Fix:** show the server's own message for a conflict, and keep the decision form disabled with "Scoring in progress" until the viva is scored. What staff can do when scoring fails for good is decided: see "A viva can't be reviewed when its scoring fails for good" in [fix-later.md](fix-later.md), and fix both together.
- **Where:** `frontend/src/features/review/viva-review.tsx` (`DecisionBar`), `backend/src/vivacode/services/reviews.py` (`DECIDABLE_STATES` and the status sent to L11).

### A quote that runs from an answer into its follow-up is not underlined on L11

- **Found:** reading the scoring code while checking the L11 highlights (PBI-24), week 7. Not seen in a real viva yet.
- **What happens:** when the AI quotes the end of an answer and the start of the follow-up's answer as one phrase, the quote shows on the score card but nothing is underlined in the transcript.
- **Why:** scoring joins a question's answers into one text before it checks the quotes (`_scoring_questions()`), while the review page looks for each quote in one answer at a time.
- **Fix:** look for the quotes in the question's joined answers, then split each range back over the answers it covers.
- **Where:** `frontend/src/lib/evidence.ts` (`evidenceRanges()`), `frontend/src/features/review/review-columns.tsx` (`TranscriptColumn`), `frontend/src/components/transcript-block.tsx`.

### Good questions are dropped because the AI miscounts line numbers

- **Found:** generating the demo questions with Groq (`openai/gpt-oss-120b`), PBI-43, week 9.
- **What happens:** the AI quotes the right code but gives line numbers that are off by one to three lines. The validator then rejects the question ("The quoted snippet does not match the cited lines"). For demo student 1, 9 of 12 questions failed the first check, almost all for this reason; 3 were still dropped after two retries, and the pool took 14 calls. With the line numbers corrected before the check, the other four pools took 1 to 4 calls each. Pools end up short, and the retries use up Groq's free limit. The first prompt test run with Groq (PBI-27) shows it too: for one student, only 7 of 12 questions passed the first check, and the 5 others all failed on the cited lines.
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
