# Risks, open questions and glossary

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 19. Risks and mitigations

The two biggest risks are wrong authorship and voice problems in real rooms. Both are tested early, in weeks 5 and 6, rather than discovered in the pilot.

| Risk | Likelihood | Impact | Mitigation |
| --- | --- | --- | --- |
| Git authorship is not the same as understanding (pair programming, squashed merges, one person committing for others) | High | Medium | Treat authorship as "who touched it"; 60% ownership rule; lecturer reviews the map; students claiming shared code (S4) is not planned for this version |
| Transcription errors from accents, mixed English and Vietnamese, or background noise | Medium | High | Mic check before the viva; student sees their transcript; lecturer plays the audio; transcript errors never lower a score alone |
| AI asks about code that doesn't exist or gives wrong expected points | Medium | High | Validator; lecturer approval; prompt regression tests |
| Free AI limits cut or exceeded during the pilot | Medium | Medium | Fallback models; trimmed prompts; usage monitor; pilot spread over several days |
| Students still cheat by reading answers from a phone | Medium | Medium | Short thinking time (10 s by default) and a spoken answer limit; slow-start flags; fullscreen in one tab; "show me the line" questions (S17, not planned for this version); follow-ups built on their own answer; "what if" questions; in-person follow-up option; honest reporting of limits |
| Browser audio differs across devices (Safari, permissions, Bluetooth headsets) | Medium | Medium | Support Chrome, Edge, Firefox; mic check; clear error messages; Playwright fake-mic tests |
| AI scoring feels unfair or biased | Medium | High | AI never grades; evidence quotes; human override; consistent question mix |
| Student data sent to an AI provider | Medium | Medium | Real data only to Groq (with Zero Data Retention) or Vertex AI, never free Gemini; names removed; consent names the providers |
| Pilot needs ethics approval, or too few volunteers | Medium | Medium | Ask in the first week; round 1 with our own team still gives results |
| Free hosting sleeps or pauses during a demo | Medium | Low | Wake services early; backup video |
| Scope creep into Should and Could items | Medium | Medium | No Should or Could work until the Must flow passes end to end |
| Google Cloud trial ends (90 days or credit used) or charges the card after an upgrade | Medium | Low | Vertex is optional; set VERTEX_ENABLED=false to fall back to Groq; US$10 budget alert; start the trial when the build starts |
| Many students start at once and hit AI per-minute limits | High | High | Concurrency cap and waiting room (M19); slot booking (S13, not planned for this version); scoring queued; load test |
| Someone else takes the viva for the student | Medium | High | Lecturer listens to the audio; in-person follow-up; lockdown browser (S12), webcam snapshot (C7) and second-voice detection (C9) are not planned for this version |
| Forged Git authorship (commits made with --author) | Low | High | Author, committer and GitHub pusher compared; mismatches flagged (M4) |
| Back-dated commits: work done after the deadline, committed with an earlier date, is assessed as on time under "last commit before the deadline" | Low | High | Commit dates compared with when GitHub received the push; late pushes flagged (M4); the check runs soon after the deadline while GitHub still has the push history; the lecturer can pick a branch, tag or hash instead |
| Instructions hidden in code comments steer question generation | Medium | Medium | Code treated as data; instruction-like comments flagged; validator and lecturer review |
| Students share questions after their vivas | Medium | Low | Questions are about each student's own code; short viva windows; follow-ups built on live answers |
| Data lost after a bad migration or mistake | Low | High | Nightly backups; restore tested in week 8 |
| Students reload the page to buy time on a question | Medium | Medium | Server-side deadlines; only the remaining time on return; repeated reloads flagged; the viva pauses after 3 interruptions |
| UI style drifts across the pages | Low | Medium | UI style guide and tokens; Tailwind default colours switched off; CI design-token check (`npm run lint:tokens`) fails on hard-coded colours |
| Poor function boundaries in languages without a tested parser | Medium | Low | 30-line block fallback; "best effort" label; lecturer checks the map; tested Python and TypeScript later (C2) |

## 20. Open questions and glossary

### Open questions

- [ ] Does the lecturer accept turn-by-turn voice (speak after each question), or require a live two-way voice call?
- [ ] Are a 10-second thinking time and a 90-second answer limit right for the lecturer, and are the slow-start thresholds (10 seconds and twice the student's own median) right once we see real data?
- [ ] Does the pilot need ethics approval, and who signs the consent text?
- [ ] Does the university treat voice recordings as sensitive data with extra rules?
- [ ] Which Gemini Flash model is on the free tier when we start? Pin its exact name in configuration.
- [ ] Which Java versions and JavaScript styles (plain scripts, Node, React) appear in the pilot repos?
- [ ] Do Vertex AI's current terms confirm that prompts are not used for training? Does Gemini on Vertex need the trial upgraded to pay-as-you-go first?
- [ ] Does the lecturer want Safe Exam Browser required (S12), and do any students use Linux? (S12 is not planned for this version, so this only matters if it is picked up later.)
- [x] Is one appeal note per viva enough, and who answers it: the reviewer or the course owner? One per attempt, and any lecturer or tutor of the course can answer it, once (S19).
- [ ] Should resets be limited (for example, one per student), or left to the lecturer?
- [x] Do we buy a domain for email (about US$10 a year), or use another free sender? Neither: the free domain from the GitHub Student Developer Pack, verified in Resend ([section 18](12-deployment.md))
- [ ] Which university email domains count for lecturer sign-up (C8)?
- [ ] Is documenting access control and encryption at rest enough, or is column-level encryption expected?
- [ ] Should names, emails and student IDs ever be deleted after the retention date? Today accounts and course members stay, and a course can't be deleted once a viva has started in it (M2).

### Glossary

| Term | Meaning |
| --- | --- |
| Viva | A short oral exam where a student explains their own work |
| Turn by turn | The system asks, the student answers, then the system responds; not a live call |
| Authorship map | Which student wrote which lines and functions, from `git blame` |
| Hot spot | A function chosen as worth asking about |
| Grounded question | A question that quotes real lines of the student's own code |
| Validator | Code that checks each question against the repository |
| Follow-up | An extra question generated from the student's answer |
| Integrity signal or flag | An event shown to the lecturer, such as leaving the tab; never a penalty |
| Data mode | Course setting: demo (own repos, free Gemini allowed) or real-student (Groq, plus Vertex AI if enabled; never free Gemini) |
| Fake provider | Our own pretend AI that returns fixed answers, for tests |
| Fallback | The next provider or model tried when the first fails or hits its limit |
| Rate limit | A provider's cap on requests or tokens per minute or day; going over returns error 429 |
| Token | A piece of text (about 3–4 characters) that AI providers count for limits |
| Zero Data Retention | A Groq setting that stops it keeping request data |
| Speech to text | Turning recorded speech into written text; we use Groq Whisper |
| Question pool | The about 12 questions generated per student, from which the lecturer picks the 8 used in the viva |
| Concurrency cap | The most vivas allowed to run at the same time; others wait in a queue |
| CSRF | Cross-site request forgery: another website tricking a signed-in browser into sending a request |
| Attempt | One run of a student's viva; a reset (M20) starts a new attempt with unseen questions |
| Low contribution | A flag raised by the picker when a student has fewer than 4 suitable candidates after the 30% shared-function fallback, or by the validator when fewer than 8 valid questions survive (M5) |
| Safe Exam Browser (SEB) | A free lockdown browser that blocks other apps, websites and copy-paste during the viva (S12) |
| Vertex AI | Google Cloud's AI service; runs Gemini as a paid service, paid here from the US$300 trial credit ([section 9](05-ai-design.md)) |
| Response delay | Time from the start of recording (after the thinking time) to the student's first speech; feeds the slow start flag |
| Server deadline | When a turn must end, set by the server when the question is shown; a reload never moves it |
| Best effort (language) | A language the analysis reads but our fixture repos do not test; labelled in the UI |
| Accommodation | A recorded adjustment for one student: extra time, a later deadline or text mode (S5) |
| Co-owner | Another lecturer in a course, with the owner's rights except deleting the course, deleting all course data, moving the retention date earlier and transferring ownership (M1) |
| Read-aloud allowance | Time added to a turn's server deadline for the browser to read the question aloud: 0.4 seconds per word, 3 to 30 seconds |
| Slot | A bookable time in the viva window that holds as many students as the concurrency cap (S13) |
| Tab token | The token that marks the one browser tab allowed to run a viva |
