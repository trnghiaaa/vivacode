# Overview, objectives, scope and workflow

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 1. Overview

VivaCode is a web app that reads a team's Git history, works out who wrote which code, and runs a short spoken oral exam (a viva) for each student about their own commits. The lecturer reviews the transcript, audio, rubric scores and flags, and always makes the final decision.

The AI is an existing hosted model (Groq and Gemini, with Gemini through Google Cloud's Vertex AI as an option) called through an API. We train no model. Our work is the software around the model: authorship analysis, grounded question generation, the voice viva flow, scoring with evidence, and the review tools.

**Design principles**

- **Human decides.** The AI suggests scores and raises flags. It never sets a grade.
- **Grounded in real code.** Every question quotes lines the student actually wrote, and a validator rejects anything that does not match the repository.
- **Spoken, not typed.** Students answer by voice under a time limit, so pasting an answer from an AI chatbot is not possible.
- **Same for everyone.** Every student gets the same mix of question types, the same time limits and the same follow-up limits. The only exceptions are recorded accommodations (S5) and lecturer-approved shorter vivas for low contribution (M5).
- **Fair vivas at scale, not cheater-catching.** A student who used AI tools but understands their code passes.
- **Free to build and run.** Free tiers of Groq, Gemini and the hosting services, plus the optional Google Cloud credit, cover development, the pilot and the demo.

## 2. Objectives and success measures

By the end of the course, VivaCode must meet these targets, measured in our own test runs and, if we run it, the optional pilot with friends ([section 17](11-testing-and-evaluation.md)).

| # | Objective | Target | How we measure it |
| --- | --- | --- | --- |
| O1 | Grounding | At least 8 questions per student, each tied to code they authored; 100% pass the line-reference check | Validator logs |
| O2 | Question quality | At least 80% of questions rated "relevant and fair" | 2–3 tutors or senior students rate a sample |
| O3 | Voice reliability | At least 95% of spoken answers transcribed without a retry | Transcription logs |
| O4 | Transcript accuracy | Lecturers rate at least 90% of transcripts "accurate enough to judge" | Reviewer checkbox on the review page |
| O5 | Speed | Next question starts within 3 s after the transcript; transcript ready within 5 s; with default timings, a standard viva in about 17 minutes, never more than about 27 minutes (all 6 follow-ups asked) | Timing logs |
| O6 | Review effort | Lecturer reviews one viva in 3 minutes or less | Timed review sessions |
| O7 | Fairness | At least 70% of pilot students rate the viva fair | Post-viva survey |
| O8 | Cost | US$0 for development, pilot and demo (the email domain is the free one from the GitHub Student Developer Pack; the Google Cloud credit is free but needs a card) | Provider dashboards |

A standard viva (8 questions and a couple of follow-ups) takes about 17 minutes. With the maximum of 6 follow-ups, that is 14 spoken answers of up to 90 seconds each, each after 10 seconds of thinking time, plus the time to read each question aloud and save each answer, so it can take up to about 27 minutes. With the longest timings a lecturer can set (30 seconds of thinking and a 120-second answer limit), a viva stays under about 40 minutes. An extra-time accommodation (S5) makes it longer. These figures use the default timings; with custom timings, Assignment settings (L6) shows the new estimate ([section 6](03-voice-and-integrity.md)).

## 3. Scope

The MVP is every Must item working end to end. No Should or Could work starts until a lecturer can import a repo and a student can finish a voice viva that the lecturer then reviews.

Voice mode is a Must because our lecturer requires it: in a text chat, a student can paste an answer from an AI chatbot, so typed answers alone do not prove understanding.

### Must (MVP)

| ID | Feature | Notes |
| --- | --- | --- |
| M1 | Accounts and roles | Lecturer, tutor and student roles; students join by invite link |
| M2 | Course, assignment and team setup | Create a course and assignment, add teams, move a student between teams, map Git author emails to students |
| M3 | GitHub repository import | Public repos by URL; private repos with a read-only access token; excluded paths (defaults plus a .vivaignore file) are skipped |
| M4 | Authorship map | `git blame` per function on the final commit, shown per file and per student |
| M5 | Hot-spot picker | Ranks each student's functions by complexity, size, change history and late commits |
| M6 | Grounded question generation | Questions at three difficulty levels, each citing file and lines, as structured JSON |
| M7 | Line-reference validator | Rejects or regenerates any question that does not match the repo |
| M8 | Question approval | Lecturer or tutor picks 8 questions per student from the pool of about 12, editing or dropping as needed |
| M9 | Consent and microphone check | Consent recorded before every viva; short recording test |
| M10 | Voice viva | Questions read aloud and shown on screen; student answers by voice; no text box; laptops and desktops only, phones are blocked |
| M11 | Speech-to-text transcript | Each answer transcribed, with the audio kept for review |
| M12 | Follow-up questions | Up to 2 per question when an answer is vague or off-topic |
| M13 | Answer time limits | Thinking time (10 s by default, 0–30 s) and maximum answer length (90 s by default, 45–120 s), set per assignment within allowed ranges |
| M14 | Integrity signals | Logs slow starts, long pauses, leaving the tab or fullscreen, a second tab, repeated reloads and very short answers as flags |
| M15 | Rubric scoring with evidence | Understanding, Reasoning and Ownership, each with a quoted transcript line |
| M16 | Lecturer review page | Transcript, audio playback, code, scores, flags and a final decision |
| M17 | AI provider layer | Groq, Gemini and optional Vertex AI behind one interface, with automatic fallback, plus a fake provider for tests |
| M18 | Audit log | Records who changed which question, score or decision, and when |
| M19 | Concurrency cap and waiting room | Only a few vivas run at once (default 4); others wait in a queue, so free AI limits are never exceeded |
| M20 | Viva reset | Lecturer reopens a failed viva with a reason; the new attempt uses different questions |

### Should (if on track)

| ID | Feature | Notes |
| --- | --- | --- |
| S1 | Practice mode | Students try a short viva on a sample repo before the real one |
| S2 | Vietnamese vivas | Questions, speech and transcripts in Vietnamese |
| S3 | Class overview | All vivas in one list, flagged ones first |
| S4 | Claim shared code | Students claim lines written while pair programming; the lecturer approves |
| S5 | Accommodations | Extra time per student; a later viva deadline for one student; text-answer mode only when the lecturer grants it |
| S6 | Reminder emails | Emails before the viva window closes to students who have not started or booked (the window itself is part of M2) |
| S7 | CSV export | Scores, flags and decisions per student |
| S8 | Lecturer-written questions | Add a question by hand, still checked by the validator |
| S9 | AI usage monitor | Requests, tokens and audio used per AI model per day, with a warning near a model's daily limit |
| S10 | GitHub login for lecturers | Sign in with GitHub instead of email and password |
| S11 | HTML and CSS questions | Simple layout and styling questions about HTML and CSS the student wrote |
| S12 | Lockdown browser mode | Lecturer can require the viva to run in Safe Exam Browser, which blocks other apps, websites and copy-paste ([section 6](03-voice-and-integrity.md)) |
| S13 | Viva slot booking | Students book a time slot in the viva window; each slot holds as many students as the concurrency cap |
| S14 | Custom rubric per assignment | Lecturer edits the criteria names and the wording of each score level |
| S15 | Student data request | Student downloads a copy of their own recordings and transcripts |
| S16 | Time per question type | Different thinking and answer times per question type, for example more thinking time for trace-the-output questions |
| S17 | Show me the line | Up to 2 questions per viva ask the student to click the line in their code where something happens, before answering; the click and its delay are recorded |
| S18 | Technical problem report | A button in the viva pauses the session, records the moment and notifies the lecturer, who continues or resets it without penalty |
| S19 | Result and appeal | Once the lecturer decides, the student sees the decision (not scores or flags) and can send one appeal note |

### Could (stretch)

| ID | Feature | Notes |
| --- | --- | --- |
| C1 | Ownership study | Questions on own code versus a teammate's code, to test whether scores really reflect ownership |
| C2 | Tested Python and TypeScript | Fixture repos and tuned parsing for Python and TypeScript; every other language already works in best-effort mode (M4) |
| C3 | Speech pattern signals | Flags reading-like speech, such as no pauses or a steady speed |
| C4 | Student feedback on questions | Students mark a question as unclear; the lecturer sees it |
| C5 | Moodle or Canvas integration | Send decisions back to the course site |
| C6 | Team contribution report | Each member's share of code across the project, for the lecturer |
| C7 | Webcam and screen recording | Optional per assignment: webcam snapshots or screen recording during the viva, shown on the review page; needs separate consent and more storage ([section 6](03-voice-and-integrity.md)) |
| C8 | Lecturer sign-up | Lecturers sign up themselves with a university email address, confirmed by an email link; they still see a course only when its owner invites them. Students stay invite-only |
| C9 | Second-voice detection | Flags answers where more than one speaker is heard, for the lecturer to listen to |

### Out of scope

- Automatic final grades
- Plagiarism detection and AI-writing detection
- Local models such as Ollama (decision for this version: hosted providers only)
- Live two-way voice calls; the viva is turn by turn instead
- Vivas on phones or tablets: laptops and desktops only
- Viva languages other than English and Vietnamese
- Many universities or many large courses from one deployment; the design targets one course at a time on free tiers

## 4. End-to-end workflow

A viva goes from repository to reviewed decision in ten steps. Steps 1–6 happen before vivas open: once per team for the repo, and once per student for questions. Steps 7–10 happen once per student.

1. **Set up.** The lecturer creates a course and assignment, adds teams, and invites students by email or link.
2. **Connect the repo.** The lecturer adds each team's GitHub URL and the commit to assess (default: the last commit before the deadline). The system lists every Git author email it finds, and the lecturer maps each one to a student.
3. **Map authorship.** A background job clones the repo and runs `git blame` on that commit, then rolls the result up per function.
4. **Pick hot spots.** For each student, the system ranks their functions and picks 4–6 of the most worth asking about, spread across files.
5. **Generate and validate questions.** The AI writes a pool of about 12 questions per student as JSON. The validator checks each one against the repo and regenerates or drops failures.
6. **Approve.** The lecturer or tutor reads each student's pool and picks 8, editing or dropping questions as needed. Vivas open only for approved sets.
7. **Consent and mic check.** From Student home, the student starts the viva (at their booked slot, if slot booking is on), reads what is recorded and who processes it, gives consent, and records a short test phrase. If the concurrency cap is full, they wait in a short queue.
8. **Voice viva.** Each question is shown with its code and read aloud. The viva runs fullscreen in one tab, and after a short thinking time (10 seconds by default) the student answers by voice. The answer is transcribed, and the AI may ask up to 2 follow-ups.
9. **Score and flag.** After the last answer, the AI scores the viva on the rubric, quoting the transcript as evidence. The system adds integrity flags from the timing and focus logs.
10. **Review and decide.** The lecturer reads the transcript, plays audio where needed, checks scores and flags, and records a decision with an optional note.

The student never sees scores or flags. Once the lecturer records a decision, the student sees it and can send one appeal note (S19).
