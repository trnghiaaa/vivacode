# Frontend design

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 13. Frontend design

The frontend has 23 pages in three groups: 4 public pages, 13 lecturer and tutor pages, and 6 student pages. Two more exist only if their Could features are built: P5 Lecturer sign-up (C8) and L14 Contribution report (C6). Each role lands on its own home page after sign-in and never sees the other role's pages.

### Site map

```mermaid
flowchart TB
  P1 -- "lecturers and tutors" --> L1
  P1 -- "students" --> ST1

  subgraph Public["Public"]
    P1["P1 · Sign in"]
    P2["P2 · Accept invite"]
    P3["P3 · Reset password"]
    P4["P4 · Privacy notice"]
  end

  subgraph Staff["Lecturer and tutor"]
    L1["L1 · Courses"] --> L2["L2 · Course overview"]
    L2 --> L3["L3 · People and invites"]
    L2 --> L4["L4 · Course settings"]
    L2 --> L5["L5 · Assignment overview"]
    L5 --> L6["L6 · Assignment settings"]
    L5 --> L7["L7 · Team and repo setup"]
    L7 --> L8["L8 · Authorship map"]
    L5 --> L9["L9 · Question review"]
    L5 --> L10["L10 · Vivas list"]
    L10 --> L11["L11 · Viva review"]
    L12["L12 · AI usage (sidebar, any page)"]
    L13["L13 · Account (sidebar, any page)"]
  end

  subgraph Student["Student"]
    ST1["ST1 · Student home"] --> ST2["ST2 · Viva consent"]
    ST2 --> ST3["ST3 · Mic check"]
    ST3 --> ST4["ST4 · Viva session"]
    ST4 --> ST5["ST5 · Viva submitted"]
    ST1 --> ST6["ST6 · Practice viva<br/>Reuses the viva screen"]
  end

  classDef accent stroke-width:2px;
  class L11,ST4 accent;
```

*Each role starts at its own home page. The two highlighted pages, Viva session (ST4) and Viva review (L11), take most of the build effort.*

Lecturer pages are a tree: each page opens the pages under it, and breadcrumbs lead back up. Student pages are a straight line during a viva, with no way back once it starts. The two highlighted pages, Viva session and Viva review, are where most of the build effort goes.

### Navigation and layout

**Lecturer and tutor layout**

- **Top bar:** VivaCode logo (links to Courses), course switcher dropdown, help link (opens the lecturer guide), user menu (Account, Sign out).
- **Left sidebar:** Courses, AI usage, Account. Inside a course, the sidebar also lists that course's assignments.
- **Breadcrumbs** under the top bar on every page below Courses, for example: Courses / ISYS2101 / Assignment 2 / Team 2.
- **Tabs** on the Course and Assignment pages switch between their sub-pages without losing the breadcrumb.
- Tutors see the same layout, but without Course settings, delete actions or the AI usage page. The full list of who can do what is in M1.

**Student layout**

- **Top bar only:** logo, course name, user menu. No sidebar.
- **During a viva** (Consent to Submitted), the top bar shows only the viva progress ("Question 3 of 8") and a help link that opens the student guide in a new tab. There are no other links away from the viva. Closing or reloading the tab shows the browser's "leave page?" warning, and an interruption is logged.

**Routing rules**

- After sign-in, lecturers and tutors go to Courses; students go to Student home.
- A route guard (Next.js proxy, `src/proxy.ts`, called middleware before Next.js 16) checks the session cookie and role before any page loads. No session sends the user to Sign in, keeping the page they wanted in a `next` parameter. The wrong role sees a "no access" page.
- Every page has a loading state (skeleton), an empty state with a next step, and an error state with a retry button.

### Page list

| ID | Page | Route | Who | Scope |
| --- | --- | --- | --- | --- |
| P1 | Sign in | `/login` | Everyone | Must |
| P2 | Accept invite | `/invite/[token]` | New students, tutors and lecturers | Must |
| P3 | Reset password | `/reset-password` | Everyone | Must |
| P4 | Privacy notice | `/privacy` | Everyone | Must |
| L1 | Courses | `/courses` | Lecturer, tutor | Must |
| L2 | Course overview | `/courses/[courseId]` | Lecturer, tutor | Must |
| L3 | People and invites | `/courses/[courseId]/people` | Lecturer (tutor read-only) | Must |
| L4 | Course settings | `/courses/[courseId]/settings` | Lecturer | Must |
| L5 | Assignment overview | `/assignments/[assignmentId]` | Lecturer, tutor | Must |
| L6 | Assignment settings | `/assignments/[assignmentId]/settings` | Lecturer | Must |
| L7 | Team and repo setup | `/teams/[teamId]` | Lecturer (tutor read-only) | Must |
| L8 | Authorship map | `/teams/[teamId]/authorship` | Lecturer, tutor | Must |
| L9 | Question review | `/assignments/[assignmentId]/questions` | Lecturer, tutor | Must |
| L10 | Vivas list | `/assignments/[assignmentId]/vivas` | Lecturer, tutor | Must (flag sorting is S3) |
| L11 | Viva review | `/vivas/[vivaId]/review` | Lecturer, tutor | Must |
| L12 | AI usage | `/usage` | Lecturer | Should (S9) |
| L13 | Account | `/account` | Lecturer, tutor | Must |
| ST1 | Student home | `/home` | Student | Must |
| ST2 | Viva consent | `/viva/[vivaId]/consent` | Student | Must |
| ST3 | Mic check | `/viva/[vivaId]/mic-check` | Student | Must |
| ST4 | Viva session | `/viva/[vivaId]` | Student | Must |
| ST5 | Viva submitted | `/viva/[vivaId]/done` | Student | Must |
| ST6 | Practice viva | `/practice` | Student | Should (S1) |
| P5 | Lecturer sign-up | `/signup` | New lecturers | Could (C8) |
| L14 | Contribution report | `/assignments/[assignmentId]/contribution` | Lecturer, tutor | Could (C6) |

### Public pages

#### P1 · Sign in

- **Shows:** email and password fields, "Forgot password?" link, error message area.
- **Actions:** sign in; go to Reset password.
- **Rules:** after 5 failed attempts the form waits 60 seconds. On success, redirects by role (or to the `next` page).
- **Lecturer sign-up (C8):** a **Create a lecturer account** link. Only university email addresses are accepted, and the account works once the emailed link is clicked.

#### P2 · Accept invite

- **Shows:** course name, inviting lecturer, the invited email (read-only), name field, password and confirm fields, short privacy note with a link to the full consent text.
- **Actions:** create account and join the course.
- **States:** expired or used link shows a message and asks the student to contact the lecturer. If the invited email already has an account, the page asks only for that account's password, then signs them in and joins the course in one step.

#### P3 · Reset password

- **Step 1:** enter email; always shows "If an account exists, we sent a link" (so emails can't be probed).
- **Step 2:** from the email link, set a new password; then go to Sign in.

#### P4 · Privacy notice

- **Shows:** the full privacy text: what VivaCode collects, why, which services process it (Groq for the AI, Supabase for the data, and the hosting, email and error-report services), how long it is kept, and how to ask for a copy or deletion.
- **Linked from:** every invite email, the Accept invite page, the consent page and the footer of every page.

#### P5 · Lecturer sign-up (C8)

- **Shows:** name, university email, password and confirm fields, and a note that a new lecturer sees only the courses they create or are invited to.
- **Rules:** only emails on the allowed university domains (`SIGNUP_EMAIL_DOMAINS`) are accepted; the account works once the emailed link is clicked; the link expires after 24 hours.

### Lecturer and tutor pages

#### L1 · Courses

- **Shows:** a card per course: name, code, term, data mode badge (Demo or Real students), number of assignments, number of vivas waiting for review.
- **Actions:** open a course; **New course** (dialog: name, code, term, data mode with a plain explanation of what each mode is for).
- **Empty state:** "Create your first course" with the New course button.

#### L2 · Course overview

- **Tabs:** Assignments (default), People, Settings.
- **Shows:** list of assignments with deadline, viva window, and a progress bar per assignment (repos imported, questions approved, vivas done, vivas reviewed).
- **Actions:** open an assignment; **New assignment** (dialog: title, deadline, viva open and close dates; timings default from [section 6](03-voice-and-integrity.md)).

#### L3 · People and invites

- **Shows:** table of students (name, student ID, email, team, invite status: not sent, sent, joined), and tutors.
- **Actions:** import students from CSV (with a preview and error rows highlighted before saving), add one person, send or resend invites, copy an invite link, remove a person, add a tutor.
- **Accommodations (S5):** per student, set extra time, a later viva deadline and text-answer mode, with a note.
- **Staff:** invite another lecturer (co-owner) or a tutor by email. A pending staff invite can be resent or its link copied. When an invite email fails, the page says so.

#### L4 · Course settings

- **Shows and edits:** name, code, term, data mode, retention date (when audio, transcripts and stored analysis are deleted). A new retention date must be after today (Vietnam time); only the owner can move it earlier, while co-owners can only move it later.
- **Danger zone:** delete one student's data; delete all course data now; delete the course (owner only, M2). All three need typing the course code to confirm. The student list also has students removed from the course, marked "removed", while any of their data is left.
- **Transfer ownership:** the owner can make a co-owner the new owner, so the course survives the owner leaving.
- **Audit log (M18):** a read-only list of every change to questions, scores, decisions, author mappings, vivas, people, review marks and course data, filterable by person and type. The person filter also lists people who left the course and students with an entry. An entry with no person shows "Automatic" or "Deleted account".

#### L5 · Assignment overview

- **Tabs:** Teams (default), Questions, Vivas, Settings.
- **Shows:** a table of teams with a status pipeline per team: Repo added → Analysed → Authors mapped → Questions generated → Questions approved → Vivas done → Reviewed. Each step shows done, in progress (with a spinner), failed (with the error) or not started. "Questions generated" stays not started while a team has only questions written by hand (S8). "Authors mapped" is failed when the analysed repo has no student commits. "Vivas done" is done once every member has submitted, so an expired or declined viva keeps it in progress; "Reviewed" is done once all of those are reviewed. A failed import or generation has a retry button; once its 3 retries are used, the page points to Re-import (L7) or Generate pool (L9) instead.
- **Actions:** add team; import teams from CSV; open a team; **Generate questions** for all teams that are ready; **Open vivas** (only when every question set is approved, or for selected students).

#### L6 · Assignment settings

- **Edits:** title, deadline, viva open and close dates, thinking time (10 s by default, 0–30 s), answer limit (90 s by default, 45–120 s), follow-ups per question and per viva, question mix (counts per type), language (English, Vietnamese for S2).
- **Rule:** timing changes are locked once any student has started a viva, so everyone gets the same rules. They stay locked after all course data is deleted.
- **Live estimate:** as timings change, the page shows the standard and longest viva length, and the slot length, grace period and suggested concurrency cap they lead to ([section 6](03-voice-and-integrity.md)). Values outside the allowed ranges cannot be saved.
- **Time per question type (S16):** optional thinking and answer times for each question type.
- **Lockdown (S12):** "Require Safe Exam Browser" switch, quit password, and a **Download SEB configuration** button for testing.
- **Capacity (M19, S13):** concurrency cap (default 4), and optional slot booking with slot length (calculated from the longest viva, 30 minutes with default timings; the lecturer can make it longer) and number of slots per day. All times are entered and shown in Vietnam time.
- **Exclude patterns (M3):** the default list of paths to skip for every team; L7 can add more for one team.
- **Rubric (S14):** criteria names and the wording of each level from 0 to 3; the standard rubric (M15) is used until it is changed.
- **Reminders (S6):** on or off, and how many hours before the window closes (48 and 24 by default).
- **Slots (S13):** the generated slot list, where each slot can be moved or cancelled.
- **Viva window rule:** the window can be extended at any time, but shortened only before any student has started.
- **Delete assignment (M2):** asks for confirmation; once a student has started a viva it is refused and the page shows why.

#### L7 · Team and repo setup

- **Part 1, Members:** the team's students, with add and remove.
- **Part 2, Repository:** GitHub URL, optional read-only token (masked after saving; it can be kept, replaced or removed), commit picker (branch, tag, hash, or last commit before deadline), and an optional template commit for starter code (M3). **Import** button.
- **Part 3, Import progress:** live job steps (cloning, mapping, picking hot spots) with a progress bar, updated every 2 seconds; errors with a plain explanation and a retry button, or a pointer to Re-import once the 3 retries are used. While a re-import runs or after it fails, the last successful import stays in use and is labelled as such.
- **Part 4, Author mapping:** every Git name and email found, with commit and line counts, and a dropdown to map it to a team member or mark it "ignore" (for example, a bot). Unmapped authors block question generation and are highlighted. If no student commits were found, it says to pick another commit or check the repository.
- **Actions:** re-import at a different commit (warns that existing questions will be replaced; not possible once any team member has started a viva).
- **Exclude patterns (M3):** the paths the analysis skips, prefilled with the defaults, plus any `.vivaignore` found in the repo.
- **Move a student (M2):** move a member to another team, with their Git emails, until questions are generated.
- **Delete team (M2):** asks for confirmation; if the rules in M2 don't allow it, the page shows why.

#### L8 · Authorship map

- **Left:** file tree of the repo with each file's ownership shown as a small coloured bar per student.
- **Centre:** the selected file's code with line numbers, each line marked with its author's colour and initial (two letters when two members share one); functions outlined with their owner and share.
- **Right:** per student summary: total lines, owned functions, shared functions, and their hot spots (score and signals: complexity, churn, late commit).
- **Actions:** filter by student; jump to a hot spot; approve a claimed-code request (S4).
- **Flags:** commit mismatches and late pushes (M4), instruction-like comments ([section 9](05-ai-design.md)) and low contribution (M5), each linked to the code it concerns.

#### L9 · Question review

- **Left:** student list for the assignment, each with a status (pool ready, selected, approved) and the number of questions selected.
- **Centre:** the selected student's pool of about 12 questions as cards: text, type and difficulty badges, expected points, validator result, and a select checkbox. A counter at the top shows selected questions per type against the mix (for example, Why 2 of 3).
- **Right:** the code for the selected question, with the cited lines highlighted.
- **Actions per question:** select or unselect, edit (then re-validated), regenerate, drop.
- **Actions per student:** auto-select 8 that fit the mix; approve the selection; regenerate the whole pool; add a question by hand (S8); approve a shorter viva when the low-contribution flag is shown (M5). Questions added by hand show "Written by hand" and have no regenerate action. Show-me-the-line questions (S17) carry a badge.
- **After a reset (M20):** seen questions can't be selected and the pool can't be regenerated. When too few unseen questions are left for a full viva, a notice says which types are short.
- **Rule:** a student's viva can open only when 8 selected questions that fit the mix are approved, or the lecturer has approved a shorter viva (M5).

#### L10 · Vivas list

- **Shows:** a table of students: viva status (not started, waiting, in progress, interrupted, paused, submitted, reviewed, expired, declined, cancelled), date, duration, average scores, number of flags, decision, with "Appeal waiting" under it while an appeal has no reply (S19).
- **Actions:** filter by status, team and flags (review, info or none), all combined; sort by flagged first (the default, S3), date or student; open a review; download the whole class as CSV, whatever the filters (S7).
- **Reset (M20):** reset a viva from its row, with a reason type (Technical problem or Second chance), a required note and an optional closing date for the new attempt. A row with more than one attempt has an **Earlier attempts** link to L11. A live counter shows vivas in progress and students waiting.
- **Paused vivas:** a viva paused after 3 interruptions or a technical problem report (S18) shows its reason and a **Continue** button. Continue keeps the remaining time; Reset starts a new attempt.

#### L11 · Viva review

- **Header:** student, team, date, duration, mode (voice or text accommodation), overall scores per criterion, decision status.
- **Timeline bar:** one segment per question and follow-up, showing response delay, long pauses and answer time; flags appear as markers on the bar. Clicking a segment jumps to that question.
- **Left column, transcript:** per question: the question, the student's transcript with a play button for its audio, and follow-ups beneath.
- **Right column, evidence:** the code for the current question, highlighted; its three scores with the quoted evidence highlighted in the transcript; AI confidence.
- **Flags panel:** each flag with its reason and a link to the moment it happened.
- **Actions:** play audio (with 1× and 1.5× speed); override a score (requires a note); mark a transcript "not accurate"; mark a flag "not useful"; record the decision (Accept, Needs follow-up, Concern) with a note; go to previous or next viva in the list's flagged-first order, whatever filter or sort L10 had; Continue or Reset a paused viva.
- **Attempts and authorship:** a tab per attempt when a viva was reset, labelled with its reset type, and the open attempt's reset note; any commit-mismatch and late-push flags (M4) for the code in this viva.
- **Show me the line (S17):** the line the student clicked beside the line asked about, with the click delay.
- **Appeal (S19):** the student's appeal note, if any, with a reply box. An appeal gets one reply, which can't be changed; after that, or once the attempt was reset, the section is read-only. The header links to it.

#### L12 · AI usage (S9)

- **Shows:** today's totals (requests, tokens, audio, errors); a table per model with its requests, and its tokens or audio, against its daily limits, or use only when no limit is set; requests per day for the last 14 days, one bar chart per provider used, with the same numbers as a table; and the latest errors, as a kind (rate limit, timeout…) and a task. It never names a course or a student. Reset times are in Vietnam time.
- **Warning:** a banner under the top bar of every lecturer page when a model has used 80% or more of a daily limit, with the reset time for one model, or a list for several. Tutors never see it. It is checked when a page opens, at most once a minute, and simply does not show if the check fails.

#### L13 · Account

- **Edits:** display name, password, email notification preferences (invite accepted, viva submitted); link or unlink a GitHub account (S10).

#### L14 · Contribution report (C6)

- **Shows:** for each team, each member's share of lines and functions across the whole project, with template code left out, and a link to the authorship map.
- **Note:** a share of code is context for the lecturer, not a grade.

### Student pages

#### ST1 · Student home

- **Shows:** one card per assignment with a viva: title, course, viva window (opens and closes, with a countdown), status (not open yet, ready, waiting for a place, interrupted, paused, submitted, decided, expired, declined), and expected length, calculated from the assignment's timings (about 17 minutes, up to about 27 minutes with the defaults).
- **Actions:** **Start viva** (when ready) or **Resume viva** (when interrupted); **Try a practice viva** (ST6).
- **Also shows:** a short "How the viva works" panel: spoken answers, the assignment's thinking time (10 seconds by default) after each question is read, then the answer limit (90 seconds by default), the viva runs fullscreen in one tab, no going back, use a quiet room and headphones with a mic if possible.
- **Students never see scores or flags, only the lecturer's decision (S19).**
- **Slots (S13):** when slot booking is on, the card shows **Book a slot** and then the booked time; Start viva unlocks at that time; a missed slot can be rebooked while slots remain; if the lecturer cancels or moves a booked slot, the student is emailed and can rebook first.
- **Reopened vivas (M20):** a banner "Your viva has been reopened" with the new deadline.
- **My data (S15):** a link to download a copy of their own recordings and transcripts.
- **Result and appeal (S19):** once the lecturer decides, the card shows Accepted, Needs follow-up or Concern, and an **Appeal** button for one short note (10 to 1,000 characters, not editable once sent). The reply appears on the card, without the name of who decided or replied. After a reset the card shows only the new attempt.
- **Safe Exam Browser (S12):** when the assignment requires it, the card shows **Open in Safe Exam Browser** with an install link instead of Start viva.

#### ST2 · Viva consent

- **Shows:** a plain-language page: what is recorded (voice, transcript, timings, whether the page stays open), which AI services process it (Groq, and Google Vertex AI if enabled), who reviews it (the lecturer and tutors), and when it is deleted (the course retention date). Also: what to do if they do not consent (ask the lecturer for an in-person viva).
- **Actions:** consent checkbox and **Continue** (disabled until ticked); **I do not consent** (notifies the lecturer).

#### ST3 · Mic check

- **Step 1:** the browser asks for microphone permission. If blocked, show how to allow it in Chrome, Edge and Firefox.
- **Step 2:** a live level meter; the student reads a short sentence aloud.
- **Step 3:** the transcript of that sentence appears. The student confirms it looks right, or retries (up to 3 times). After 3 failed checks, the page suggests another mic or browser and offers Report a technical problem (S18).
- **Also:** a speaker test button that reads a sentence aloud, and a mic selector if several are connected.
- **Actions:** **Continue to the viva** (after a successful check), where the Start viva button begins it. A reminder appears: once started, the viva runs to the end.

#### ST4 · Viva session

The most important page. It is one screen that changes with the viva state ([section 10](06-viva-state-machine.md)).

- **Top bar:** "Question 3 of 8" (follow-ups shown as "Follow-up"), a progress bar, help link.
- **Question panel:** the question text in large type, and a **Replay question** button (1 replay).
- **Code panel:** the cited code with line numbers and the asked-about lines highlighted. Code is shown as an image-like block that cannot be selected or copied.
- **Answer panel, by state:**
  - *Thinking:* a countdown ring (10 seconds by default; skipped when the lecturer sets 0), and a **Start answering now** button.
  - *Recording:* starts by itself when the thinking time ends; a red recording dot, a live level meter, the remaining answer time (90 seconds by default), and a **Done** button.
  - *Uploading and transcribing:* a spinner with "Saving your answer…"; if the upload fails, "Retrying…" and the audio is kept in the browser.
  - *Transcript shown:* the student's transcript for 3 seconds (read-only), then the next question appears.
- **Keyboard:** Space ends the answer (the same as Done); every control is reachable by Tab.
- **Not on this page:** no text box, no back button, no links away, no right-click menu on the code.
- **Events sent to the backend:** tab hidden or shown, window blur or focus, fullscreen exits, speech start and pauses.
- **Text accommodation mode (S5):** the answer panel is a text box with paste blocked, the same timers, and a visible "text mode" label.
- **Start viva button:** the first question waits for one click, which also lets the browser speak later questions.
- **Waiting room (M19):** if the concurrency cap is full, the page shows the student's place in the queue and an estimated wait, and starts by itself when a place opens.
- **Fullscreen and one tab (M14):** Start viva also enters fullscreen. Leaving it shows a prompt to go back, and the exit is logged. If the viva opens in another tab or device, this tab shows "This viva is open elsewhere" and stops.
- **Back after a reload:** the page asks the server for the turn's deadline and shows only the remaining time; a recording saved in the browser uploads first.
- **Show me the line (S17):** for up to 2 questions, the code panel asks the student to click a line before recording starts. Lines can be clicked, not selected.
- **Report a technical problem (S18):** a small button in the top bar pauses the viva and tells the student that their lecturer will continue or reset it.
- **Paused:** after 3 interruptions or a problem report, a calm screen says the viva is paused until the lecturer continues it.

#### ST5 · Viva submitted

- **Shows:** confirmation, the submission time, and "Your lecturer will review your viva". A one-page fairness survey for pilot students (5 questions on a 1–5 scale and one comment).
- **Actions:** back to Student home.

#### ST6 · Practice viva (S1)

- Uses the same Viva session screen with 3 fixed questions, written by us, on a sample repo that ships with VivaCode. Transcription and follow-ups use the real AI, so students see exactly what the real viva does. A short notice before it starts says the audio is transcribed by Groq and then deleted.
- Clearly labelled "Practice: not recorded for your lecturer". The audio is transcribed but deleted after the session.
- At the end, shows the transcripts so the student can check how well their speech was captured.

### Shared components

Built once in `components/` and reused, so pages look and behave the same.

| Component | Used on | What it does |
| --- | --- | --- |
| `AppShell` | All lecturer pages | Top bar, sidebar, breadcrumbs |
| `StudentShell` | All student pages | Minimal top bar; locked mode during a viva |
| `CodeViewer` | L8, L9, L11, ST4 | Shiki-highlighted code with line numbers, highlighted ranges, optional author shading |
| `StatusPipeline` | L2, L5 | Row of step badges: done, running, failed, not started |
| `JobProgress` | L5, L7 | Polls a job every 2 s; shows steps, progress bar, errors and retry |
| `DataTable` | L3, L5, L10 | Sortable, filterable table with empty and loading states |
| `AudioRecorder` | ST3, ST4 | MediaRecorder wrapper: permission, level meter, timer, upload with retry |
| `CountdownRing` | ST4 | Answer timer counting to the server's deadline, and the thinking timer when one is set |
| `VivaGuard` | ST4 | Fullscreen, the tab token, the phone block and the paused screen |
| `TranscriptBlock` | L11, ST4, ST6 | Question, transcript, play button, highlighted evidence |
| `ScoreCard` | L11 | Criterion, score, evidence quote, confidence, override |
| `FlagBadge` | L10, L11 | Flag type, reason and link to its moment |
| `ConfirmDialog` | L4, L7 and others | Confirmation for destructive or irreversible actions |

### Data and state in the browser

- **Server data** (courses, teams, questions, vivas) is fetched and cached with TanStack Query. Mutations refresh the related lists automatically.
- **Forms** use React Hook Form with Zod rules that match the backend's Pydantic models.
- **The viva page** keeps a small local state machine (with React `useReducer`) that mirrors the server state. The server stays in charge: on load or reconnect, the page asks the server for the current state and continues from there. Timers count down to the server's deadline, so a reload never restarts them.
- **Recorded audio** is saved in the browser's IndexedDB until the server confirms the upload, so a crash or refresh does not lose an answer.
- **API types** are generated from the backend's OpenAPI description with openapi-typescript, so a backend change that breaks the frontend fails the build.

### Screen sizes, accessibility and language

- **Lecturer pages** are designed for laptops and desktops (1280 px and wider), and still usable down to tablet width.
- **Viva pages** need a laptop or desktop with a microphone. On a phone or small touch screen, viva pages are blocked and show a message asking the student to use a computer.
- **Accessibility:** WCAG 2.1 AA contrast, visible focus outlines, every control reachable by keyboard, screen-reader labels on icons and timers, and question text always on screen next to the spoken version.
- **Language (S2):** all interface text lives in message files, using the next-intl library, so Vietnamese is a translation file plus the viva language setting, not a rewrite.
