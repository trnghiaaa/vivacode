# Testing strategy and evaluation plan

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 16. Testing strategy

Most tests run on every pull request with the fake provider, so they are free, fast and give the same result every time. Real AI calls are tested separately, only when prompts or models change.

| Level | What it covers | Tools | When it runs |
| --- | --- | --- | --- |
| Unit | Authorship mapper and hot-spot picker on small fixture repos with known answers, including a notebook and a language that uses the block fallback | pytest | Every pull request |
| Unit | Validator with good and bad questions (wrong lines, wrong owner, invented identifiers, broken JSON) | pytest | Every pull request |
| Unit | Viva state machine: every allowed and forbidden transition, server deadlines, pause and continue, follow-up limits | pytest | Every pull request |
| Unit | Integrity rules: each flag fires on its event pattern and not otherwise, including response-delay thresholds against the student's own median | pytest | Every pull request |
| Unit | Frontend components: recorder states, countdown, code highlighting | Vitest, React Testing Library | Every pull request |
| Integration | API routes, role checks, jobs and the AI router with the fake provider, including 429 errors and fallback | pytest, httpx | Every pull request |
| End to end | Lecturer imports repo → approves questions → student completes a voice viva with a fake microphone → lecturer reviews and decides | Playwright (fake audio device) | Every merge to main |
| End to end | Refresh mid-viva (only the remaining time comes back, 2 reloads raise a flag, the 4th interruption pauses the viva), network cut during upload, leaving fullscreen, a second tab | Playwright | Every merge to main |
| Accessibility | Contrast, labels and keyboard use on main pages | axe with Playwright | Every merge to main |
| Prompt regression | Real models on fixture repos: grounding rate, valid JSON, no answer leaks, ignores "ignore your instructions" in transcripts | promptfoo | On demand, when a prompt or model changes |
| Transcription check | 20 recorded test answers (English and Vietnamese, different accents) against hand-written transcripts | Script, word error rate | Week 9, and again in week 10 |
| User testing | Team test run on the live site and, if we run it, a pilot with friends | Survey, review logs | Week 8; pilot in week 9 or 10 |
| Load | 20 simulated students taking vivas at once, with a fake provider that enforces a per-minute token limit; checks the concurrency cap, queue and scoring queue | Locust | Week 9 |
| Security | Fixture repos with instruction-like comments are flagged; forged --author commits are flagged; CSRF and CORS rules reject cross-site requests | pytest, promptfoo | Every pull request (pytest); on demand (promptfoo) |
| Unit | Timing settings: allowed ranges, and the calculated viva length, slot length, grace period and suggested cap | pytest | Every pull request |
| Unit | Permissions: each role can do exactly what the table in M1 allows, on every route | pytest | Every pull request |

### Fixture repos

We build 5 small repos (3 in Java, 2 in JavaScript with HTML and CSS) with scripted commits from fake authors, covering: a single author, an even split, moved code, a squashed merge, and a late large commit. Each has a file with the expected authorship and hot spots, so tests compare exact results. One of them also holds a Jupyter notebook and a file in a language with no grammar, to test the block fallback.

### Definition of done for a feature

- Code reviewed by one other team member in a pull request.
- Tests added and CI green.
- Works in the local Docker setup.
- Docs or this document updated if behaviour changed.
- New pages pass the axe checks.
- The feature is ticked in the project plan's feature checklist.

### Documentation to hand in

- **README:** what VivaCode is, how to run it locally with one command, and how to run the tests.
- **Setup and deployment guide:** environment variables, and the Render, Vercel, Supabase, Groq and Vertex accounts.
- **Lecturer guide:** creating a course, importing repos, choosing questions, reviewing and resetting vivas.
- **Student guide:** one page on how the viva works, the mic check and Safe Exam Browser.
- **API docs:** generated automatically by FastAPI at `/api/v1/docs`.
- **Design document:** this document, kept up to date as decisions change.

## 17. Evaluation plan

The evaluation shows whether VivaCode meets the objectives in [section 2](01-overview-and-scope.md), using real people on real code. It runs in up to two rounds; only the first is required.

1. **Round 1, our team (4 people).** Each of us takes a viva on our own project repo on the live site, in demo mode (the week 8 team test run). We fix problems before involving anyone else.
2. **Round 2, optional pilot with friends.** Volunteers take a viva on their own team projects, in real-student mode, after consent, in week 9 or 10, spread over 2–3 days to stay inside free AI limits. If this round does not run, O7 (fairness) is reported as not measured, and the other objectives use round 1 and our test data.

### What we measure

| Objective | Data collected |
| --- | --- |
| O1 Grounding | Validator pass rate; questions dropped |
| O2 Question quality | 2–3 tutors or senior students rate a random 40 questions as relevant and fair (yes or no) |
| O3, O4 Voice | Transcription success rate; reviewer accuracy checkbox |
| O5 Speed | Logged times per turn and per viva |
| O6 Review effort | Timed reviews by a tutor on 10 vivas |
| O7 Fairness | Post-viva survey: 5 questions on a 1–5 scale plus one free-text comment |
| O8 Cost | Provider dashboards |

We also compare AI scores with a tutor's scores on 20 answers (target in M15) and record every flag a reviewer marks as "not useful".

### Optional study (C1)

Each volunteer answers 2 extra questions about a teammate's code. If scores on their own code are clearly higher, that is evidence the questions measure ownership and understanding. We report it with the sample size, as a small first result, not a proof.

### Ethics checklist

- [ ] Ask the lecturer whether the pilot needs ethics approval (first week of the project)
- [ ] Consent text reviewed by the lecturer
- [ ] Volunteers told that results do not affect their grades
- [ ] Pilot data deleted after the report is submitted
