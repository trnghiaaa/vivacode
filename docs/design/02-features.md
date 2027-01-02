# Feature specifications

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 5. Feature specifications

Each Must feature below lists what it does and when it counts as done. Voice-specific features (M9–M14) are designed in detail in [section 6](03-voice-and-integrity.md).

### M1 · Accounts and roles

- Three roles: **lecturer** (owns courses), **tutor** (reviews and approves within a course), **student** (takes their own viva only).
- Everyone signs in with email and password (staff can also use GitHub, S10). Passwords are at least 10 characters, are checked against a list of common passwords, and are hashed with Argon2.
- Students join through a single-use invite link sent by email or copied by the lecturer. The link expires after 14 days. Emails are matched without regard to case, and someone who already has an account (from another course) joins with one click after signing in, with no new password.
- **Lecturer accounts:** there is no public sign-up. The first lecturer is created with a command-line script (`python -m vivacode.create_user --role lecturer`). After that, a lecturer invites other lecturers and tutors from People and invites (L3), and they accept on Accept invite (P2). Self sign-up with a university email address is the Could feature C8.
- **Done when:** each role sees only what it should, checked by an automated test per page and API route.

**Who can do what**

| Action | Lecturer (owner or co-owner) | Tutor | Student |
| --- | --- | --- | --- |
| Create a course (the creator becomes its owner) | Yes | No | No |
| Edit course settings, data mode and move the retention date later | Yes | No | No |
| Delete one student's data | Yes | No | No |
| Delete an assignment or a team (rules in M2) | Yes | No | No |
| Delete the course (rules in M2); delete all course data; move the retention date earlier; transfer ownership | Owner only | No | No |
| Invite and remove students, tutors and lecturers; set accommodations (S5) | Yes | Read-only | No |
| Create assignments and edit their settings | Yes | No | No |
| Add teams and repos, map Git authors, re-import | Yes | Read-only | No |
| View the authorship map, hot spots and analysis flags | Yes | Yes | No |
| Generate, edit, select and approve questions | Yes | Yes | No |
| Open vivas | Yes | No | No |
| Review vivas, override scores, record decisions, mark flags or transcripts | Yes | Yes | No |
| Reset or continue a viva | Yes | Yes | No |
| Approve shared-code claims (S4); reply to appeals (S19) | Yes | Yes | No |
| Export CSV (S7) | Yes | Yes | No |
| View the audit log and AI usage (S9) | Yes | No | No |
| Take their own viva or practice viva, book a slot, claim code, appeal, download their own data | No | No | Yes |

A co-owner is any other lecturer member of the course; they can do everything the owner can except delete the course, delete all course data, move the retention date earlier and transfer ownership. Every check runs in the backend on each route; the frontend only hides what a role cannot use.

### M2 · Course, assignment and team setup

- A course has assignments; an assignment has teams; a team has students and one repository.
- Students can be added one by one or from a CSV file (columns in "CSV files" below).
- Each student can have several Git email aliases, because people commit from different machines.
- **Viva window:** every assignment has a viva open and close date and time, and vivas can only start inside it. [Section 10](06-viva-state-machine.md) covers what happens when it closes.
- **Moving a student:** a student can be moved to another team before questions are generated; their mapped Git emails move with them.
- **Removing a student:** removing a student from a team unmaps their Git email aliases on that team (and recomputes any analysed repository), so Assignment overview (L5) shows "Authors mapped" as incomplete until the lecturer ignores or remaps those emails.
- **Deleting a course, an assignment or a team:** for ones made by mistake. A course or an assignment can be deleted only if no student has ever started a viva in it. A team can be deleted until any student in the assignment starts a viva; after that, only if it has no members and no repository. Otherwise the delete is refused with the reason, so assessment evidence is kept until the retention date.
- **Done when:** a lecturer sets up a course with 3 teams of 4 from a CSV in under 5 minutes.

### M3 · GitHub repository import

- Public repos: paste the URL. Private repos: also paste a fine-grained, read-only GitHub token, stored encrypted.
- The lecturer picks the commit to assess: a branch, a tag, a commit hash, or "last commit before the deadline".
- Import runs as a background job with visible progress: cloning, mapping functions, picking hot spots. Question generation is a separate job, started from Assignment overview (L5).
- Limits: repos up to 50,000 lines of code; larger repos get an error message, not a crash.
- **Starter code:** if the team began from a lecturer's template, the lecturer marks the template commit. Lines from it are excluded from authorship and never asked about.
- **GitHub `noreply` emails** (such as `12345+name@users.noreply.github.com`) are matched to students through the GitHub API before the lecturer maps the rest.
- **Skipped safely:** Git LFS files, submodules and binary files. They are shown in the map but never used as hot spots.
- **Clear failures:** an empty repo, a wrong commit, or a repo with no source code fails the import with a plain message, not a crash.
- **Back-dated commits (`before_deadline`):** "last commit before the deadline" uses each commit's own date, which the student's computer writes and can set back. A commit made after the deadline but dated before it would be assessed as on time. The authorship integrity check (M4) compares commit dates with when GitHub received the push and flags such commits for the lecturer.
- **Exclude patterns:** each assignment has a list of paths to skip, prefilled with `node_modules/`, `dist/`, `build/`, lock files and minified files (`*.min.js`). A `.vivaignore` file in the repo adds more. Generated and copied code never counts as authored.
- **Measure on production:** time a real import on Render's free tier (0.1 CPU, 512 MB) in week 8, once production is set up. The import logs how long each step takes. `git blame` already runs file by file and takes most of the time, nearly all of it CPU, so running it in parallel does not help on 0.1 CPU. If an import is too slow, move the analysis to a larger machine, lower the line limit, or skip blame for files that cannot become questions.
- **GitHub API limits:** matching `noreply` emails and the authorship integrity check (M4) call the GitHub API. Calls without a token are limited to 60 an hour, so the backend uses a team GitHub token (`GITHUB_API_TOKEN`, 5,000 calls an hour) and fetches commits and pull requests in batches.
- **Done when:** a 50,000-line repo is imported and analysed in under 5 minutes.

### M4 · Authorship map

- Runs `git blame -w -M -C` on the chosen commit: `-w` ignores whitespace changes, `-M` and `-C` follow code moved or copied between files.
- Lines are grouped into functions and methods with tree-sitter, using tree-sitter-language-pack (grammars for over 100 languages). Where no grammar fits, lines are grouped into blocks of about 30 lines instead. Each function or block gets an owner share per student, counting all non-template lines in the denominator (lines from ignored or unmapped Git emails stay in the denominator; only `template_commit_sha` lines are excluded).
- A function is **owned** by a student if they wrote at least 60% of its lines, and **shared** if no one reaches 60%.
- Skipped: lockfiles, generated code, vendored libraries, binary files, and files listed in an optional `.vivaignore`.
- Unmapped Git emails are shown to the lecturer and must be mapped or ignored before questions are generated.
- **Languages:** any language in the repo. Java and JavaScript (including JavaScript inside `<script>` tags in HTML) are tested with fixture repos; other languages are labelled "best effort" in the UI. Jupyter notebooks (`.ipynb`) are read cell by cell. HTML and CSS appear in the authorship map; simple layout questions about them are S11. Fully tested Python and TypeScript support is C2.
- **Authorship integrity check:** for each commit, the Git author is compared with the committer and, through the GitHub API, with the GitHub account that pushed it or opened its pull request. Mismatches, such as a commit made with `--author` set to a teammate, are flagged on the authorship map for the lecturer. Squash merges by a team lead are labelled, not flagged. The check also compares each commit's date with when GitHub received the push: a commit dated before the deadline but pushed after it is flagged as a late push. GitHub keeps push history for a limited time (push events for about 90 days), so the check runs soon after the deadline.
- **Done when:** results on 5 small test repos with known authorship match the expected answer exactly.

### M5 · Hot-spot picker

Each owned function gets a score from five signals. Each signal is min-max scaled to 0–1 across that student's candidate functions (when all candidates for a student have the same value, the scaled value is `1.0` if that value is greater than `0` and `0.0` if it is `0`; complexity is omitted when lizard does not support the language), and the available signals are combined with weights from configuration (equal weights of `1.0` to start). Best-effort 30-line blocks (languages with no grammar) and notebook cells can also be hot spots when they meet the size and ownership rules, keeping their `best_effort` marker. The picker chooses all suitable candidates up to 6 per student (with a minimum of 4 when available), spanning at least 2 different files whenever candidates span 2 or more files.

| Signal | Why it matters | Source |
| --- | --- | --- |
| Cyclomatic complexity | Branching code needs real understanding to explain | lizard (about 20 languages; left out where unsupported) |
| Length (lines) | Bigger functions have more to explain; very short ones are skipped | tree-sitter |
| Churn (times changed) | Code reworked many times shows the student's decisions | git log |
| Late large commit | A big commit near the deadline is worth a closer look; "late" means changed in the last 48 hours before the deadline, in a commit of 100 or more lines. Commits dated after the deadline do not set `late_commit` here; post-deadline pushes are covered separately by PBI-30's `late_push` check | git log |
| Ownership share | Higher share means a fairer question to that student | Authorship map |

- Functions under 5 lines, test files and simple getters are skipped.
- **Too little code to ask about:** if a student owns fewer than 4 suitable functions (for example, they wrote mostly HTML and CSS, or very little code), the picker also uses shared functions where they wrote at least 30% of the lines. A **Low contribution** flag is raised in both places: by the picker when a student still has fewer than 4 candidates even after the 30% shared-function fallback, and by the question validator (PBI-17) when fewer than 8 valid questions can be built. The lecturer then chooses: approve a shorter viva, add questions by hand (S8), or meet the student in person.
- **Done when:** a tutor agrees the picked functions are "worth asking about" for at least 4 of 5 students in a sample.

### M6 · Grounded question generation

- Each student's viva uses 8 questions in a fixed mix: 2 **explain**, 3 **why**, 2 **what if**, 1 **trace the output**.
- The AI first generates a **pool of about 12 questions** per student: 3 explain, 4 why, 3 what if, 2 trace the output. The spares of every type let the lecturer drop weak questions and still fill the mix.
- Difficulty levels: easy, medium, hard, spread evenly.
- Output is strict JSON: question text, type, difficulty, file path, start and end line, quoted snippet, and 2–4 expected answer points ([section 9](05-ai-design.md)).
- The student's name and email are never sent to the AI; the prompt says "the author".
- **Done when:** 100% of selected questions pass the validator, and O2 is met.

### M7 · Line-reference validator

Runs automatically after generation, after any lecturer edit and when a question is added by hand (S8). A question passes only if all checks pass:

1. The file exists at the assessed commit.
2. The quoted snippet matches those lines exactly, line by line (ignoring each line's leading and trailing whitespace).
3. At least 60% of those lines belong to the student, or to code they claimed (30% on a shared-function hot spot picked by the M5 fallback, or for the whole student under the M5 low-contribution flag).
4. Every code identifier in the question (function, variable, class names) appears in the snippet or the file.
5. The JSON is complete and the type and difficulty values are valid.

A failed question is regenerated up to 2 times with the error included in the prompt, then dropped and logged. A question written by hand (S8) that fails is not saved.

### M8 · Question approval

- The lecturer sees each student's questions with the code beside them, highlighted.
- The lecturer selects 8 questions from the pool. A counter shows how many of each type are selected against the required mix (2 explain, 3 why, 2 what if, 1 trace) and warns when the mix is not met.
- Actions per question: select, unselect, edit text (re-validated), regenerate, drop. **Auto-select** picks the 8 highest-ranked questions that fit the mix for one student, for the lecturer to check. A question written by hand (S8) can't be regenerated, and regenerating the pool keeps it, unselected.
- Every action is written to the audit log.
- **Locked once seen:** a question cannot be edited after any student has seen it in a viva.
- **Frozen once open:** once a student's viva is open, their selection can't change; unseen questions can still be reworded if the new text passes the validator.
- **Done when:** a viva cannot open until 8 questions that fit the mix are selected and approved, unless the lecturer approves a shorter viva for low contribution (M5).

### M15 · Rubric scoring with evidence

| Criterion | 0 | 1 | 2 | 3 |
| --- | --- | --- | --- | --- |
| Understanding: is the explanation correct? | Wrong or no answer | Partly correct, major gaps | Mostly correct | Correct and complete |
| Reasoning: can they explain why and handle "what if"? | None | Restates the code | Gives a reason | Weighs alternatives or consequences |
| Ownership: do they mention concrete details of their own code? | None | Generic only | Some specific details | Names specific choices, bugs or history |

- Scores are per question and then averaged per criterion.
- Every score must quote the student's transcript as evidence. A score without a valid quote is flagged "needs human check".
- The AI also gives a confidence (low, medium, high); low confidence is flagged.
- **Done when:** for a sample of 20 answers, a tutor's scores and the AI's differ by at most 1 point on at least 80% of them.

### M16 · Lecturer review page

- Left: the transcript, one block per question and follow-up, with an audio play button per answer.
- Right: the code for the current question, highlighted, and that question's scores with evidence quotes.
- Top: overall scores, flags with reasons, and the viva timeline (question, response delay, answer time).
- Decision: **Accept**, **Needs follow-up** (meet in person) or **Concern**, with a note. The lecturer can override any AI score; the original is kept in the audit log.
- **Done when:** O6 is met (3 minutes or less per viva).

### M17 · AI provider layer and M18 · Audit log

- M17 is designed in [section 9](05-ai-design.md).
- M18 records who, what, old value, new value and when, for: every change to a question, score, decision or author mapping; every viva opened, continued, cancelled or reset, and consent declined; shorter vivas; review marks; people removed or moved; retention date changes, data deletes, deleted assignments and teams, and ownership transfers; and every appeal sent or answered (S19), without its text. A student giving consent is not listed, because it is saved on the viva. The log cannot be edited from the app.

### M19 · Concurrency cap and waiting room

- The backend allows at most N vivas in progress at once. The default is 4; the lecturer can change it after checking the AI usage page.
- Why a cap: Groq's free tier allows only 8,000–12,000 tokens a minute per model. Each live viva makes a follow-up call about every 2 minutes, so a handful of vivas at once stays inside the limit.
- A student who starts while the cap is full sees a waiting screen with their place in the queue and an estimated wait. The viva starts automatically when a place opens. Waiting time does not count against the student.
- An interrupted viva keeps its place for 10 minutes.
- Rubric scoring runs as a queued background job after submission, so it never competes with live vivas for the per-minute limit.
- **The cap of 4 is a free-tier setting, not a design limit.** It is one number in Assignment settings, so raising it needs no code change. If the project continues after submission, a paid or higher-limit provider (a paid Groq plan, Vertex AI, or another paid API) allows far more tokens per minute. Then raise the cap, re-run the load test to find the new safe number, and turn slot booking off if it is no longer needed.
- **Done when:** a load test with 20 simulated students never shows a student a rate-limit error.

### M20 · Viva reset

- From Vivas list (L10) or Viva review (L11), the lecturer or tutor can **reset** a viva, with a reason type, Technical problem or Second chance, and a required note (for example, "microphone failed at question 4"). The type is shown on the review page and in the CSV export, so it is clear why a second attempt exists.
- The old attempt stays read-only. The new attempt uses questions the student has not seen: first the unused questions in their pool, then newly generated ones that the lecturer approves.
- Student home shows "Your viva has been reopened" with the new deadline.
- Every reset is written to the audit log, and the review page has a tab per attempt, labelled with its reset type.
- **Continue instead of reset:** a viva paused after 3 interruptions or a technical problem report (S18) can be continued with its remaining time, or reset. After Continue, the clock waits until the student is back. Neither counts against the student.

### Emails the system sends

| Email | Sent to | When | Scope |
| --- | --- | --- | --- |
| Student invite | Student | Lecturer sends or resends an invite | Must |
| Staff invite | Tutor or lecturer | Lecturer invites staff | Must |
| Password reset | The user | User asks on Reset password (P3) | Must |
| Vivas are open | Students | Lecturer opens vivas | Must |
| Viva reopened | Student | Lecturer resets a viva (M20) | Must |
| Viva submitted | Lecturer, if switched on in Account (L13) | Student submits | Must |
| Reminder | Students who have not started | 48 and 24 hours before the window closes | Should (S6) |
| Slot confirmation | Student | Student books or changes a slot | Should (S13) |
| AI usage warning | Every lecturer, at most once a day per AI model | A scheduled task finds a model at 80% or more of a daily limit; an email that fails is tried again on the next runs, 3 times in all | Should (S9) |
| Invite accepted | Lecturer, if switched on in Account (L13) | A student or staff member joins the course | Must |
| Student declined consent | Course lecturers (owner and co-owners) | Student chooses "I do not consent" (ST2) | Must |
| Slot cancelled or moved | Students booked on that slot | Lecturer cancels or moves a booked slot; they can rebook before anyone else | Should (S13) |
| Technical problem reported | Owner and co-owners | A student presses "Report a technical problem" | Should (S18) |
| Decision ready | Student | A lecturer or tutor records the first decision or changes its outcome (not when only the staff note changes); the email doesn't say what was decided | Should (S19) |
| Appeal sent | Course lecturers (owner and co-owners) | A student sends an appeal note; the email leaves the note out | Should (S19) |
| Slot reminder | Booked student | 1 hour before their slot | Should (S13) |
| Confirm your email | New lecturer | Signs up on P5; the link expires after 24 hours | Could (C8) |

Every email links to the privacy notice (P4) and is recorded in the `EmailLog` table. Invite links can also be copied by hand, so a missing email never blocks a viva.

### CSV files

All CSV files are UTF-8 with a header row. Imports show a preview with error rows highlighted, and nothing is saved until every row is valid or the lecturer skips the bad rows.

| File | Columns | Rules |
| --- | --- | --- |
| Students import (L3) | `name`, `student_id`, `email` | Email must be unique in the file; an email already in the course updates the student ID, and the name until the student has joined (set a password) |
| Teams import (L5) | `team`, `email` | One row per student; a new team name creates the team (names match ignoring case, so `team 1` is `Team 1`); a student in another team moves, under the same rules as a single move; one already in the team stays; the email must belong to a student in the course; each student appears once |
| Export (S7) | `student_id`, `name`, `email`, `team`, `attempt`, `reset_type`, `status`, `started_at`, `duration_minutes`, `understanding`, `reasoning`, `ownership`, `review_flags`, `info_flags`, `decision`, `decided_by`, `decided_at`, `appeal` | One row per student per attempt, for every student on L10, including those whose viva is not open yet, sorted by name, then attempt; statuses, reset types and decisions are code values (such as `not_started`), and an attempt that was reset has the status `reset`; scores are averages from 0 to 3 with one decimal; minutes have one decimal; times in Vietnam time; `appeal` is empty, `sent` or `replied`; custom criteria (S14) replace the three score columns |

### Should and Could features

The Must features above have full specs. Each Should feature is designed where the table points, and counts as done when its check below passes.

| ID | Feature | Designed in | Done when |
| --- | --- | --- | --- |
| S1 | Practice mode | [Section 13](09-frontend.md), ST6 | A student finishes a 3-question practice viva, sees the transcripts, and its audio is gone afterwards |
| S2 | Vietnamese vivas | Sections 9 and 13 (language) | A full viva runs in Vietnamese (questions, speech, transcript, scoring), and every interface string has a Vietnamese translation |
| S3 | Class overview | [Section 13](09-frontend.md), L10 | Vivas with review flags sort first, and the status, team and flag filters work together |
| S4 | Claim shared code | Sections 11 and 12; L8 | An approved claim changes the student's share, and new questions can use the claimed lines |
| S5 | Accommodations | [Section 6](03-voice-and-integrity.md) (accessibility exception); L3 | Extra time, a later deadline and text mode each change the viva for that student only, and the review page labels them |
| S6 | Reminder emails | Emails above; [section 18](12-deployment.md) (scheduled tasks) | Reminders reach only students who have not started or booked, 48 and 24 hours before the window closes |
| S7 | CSV export | CSV files above | The file opens in Excel with one row per student per attempt and the columns listed |
| S8 | Lecturer-written questions | [Section 13](09-frontend.md), L9 | A hand-written question passes or fails the validator exactly like an AI one |
| S9 | AI usage monitor | [Section 13](09-frontend.md), L12; [section 9](05-ai-design.md) (budget) | Usage matches the provider dashboards within 10%, and the banner appears at 80% of a model's daily limit |
| S10 | GitHub login | Sections 12 and 13 (P1, L13) | An existing staff account signs in with GitHub; an unknown GitHub account is refused |
| S11 | HTML and CSS questions | M4, M7 | A student who wrote mostly HTML and CSS gets valid layout and styling questions |
| S12 | Lockdown browser | [Section 6](03-voice-and-integrity.md) | A full viva runs in Safe Exam Browser on Windows and macOS, and a normal browser is refused |
| S13 | Slot booking | Sections 6 and 13 (L6, ST1) | Booking, rebooking and the cancel or move emails work, and no slot ever holds more than its capacity |
| S14 | Custom rubric | Sections 9 and 13 (L6) | Scoring uses the custom criteria names and level wording, and the review page and export show them |
| S15 | Student data request | [Section 15](10-quality-security-privacy.md) | The zip holds exactly the student's own recordings and transcripts, nobody else's |
| S16 | Time per question type | [Section 6](03-voice-and-integrity.md) | Per-type times change the deadlines, the countdown and the L6 estimate |
| S17 | Show me the line | [Section 6](03-voice-and-integrity.md); ST4, L11 | Up to 2 questions ask for a click; the clicked line and delay appear on L11, with the miss flag when it applies |
| S18 | Technical problem report | [Section 10](06-viva-state-machine.md); ST4, L10 | A report pauses the viva and emails the lecturer, and Continue resumes with the remaining time |
| S19 | Result and appeal | ST1, L11; [section 12](08-api.md) | The student sees only the decision, can send one appeal, and sees the reply |

Could features are described only briefly: [section 3](01-overview-and-scope.md), plus [section 6](03-voice-and-integrity.md) for C3, C7 and C9, M4 for C2, M1 and P5 for C8, L14 for C6, and [section 17](11-testing-and-evaluation.md) for C1. No Could feature is planned for this version. If the team picks one up later, its owner first adds a short spec and a done-when line here.
