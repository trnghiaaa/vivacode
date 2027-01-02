# Viva state machine

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 10. Viva state machine

Each viva is a state machine stored in `VivaSession.state`. The server, not the browser, decides every transition, so a student cannot skip a timer or a question by editing the page.

```mermaid
stateDiagram-v2
  state "Consent<br/>Recorded before start" as Consent
  state "Mic check<br/>Test clip transcribed" as MicCheck
  state "Waiting<br/>Only if the cap is full" as Waiting
  state "Question shown<br/>Shown and read aloud" as QuestionShown
  state "Thinking<br/>Default 10 s" as Thinking
  state "Recording<br/>Default up to 90 s" as Recording
  state "Transcribing<br/>Groq Whisper" as Transcribing
  state "Deciding<br/>Follow-up or next" as Deciding
  state "Scoring<br/>Queued, one AI call" as Scoring
  state "Submitted<br/>Flags added" as Submitted
  state "Reviewed<br/>Lecturer decides" as Reviewed
  state "Reset<br/>Lecturer, with a reason" as Reset
  state "Expired<br/>Window closed, never started" as Expired

  [*] --> Consent
  Consent --> MicCheck
  Consent --> Expired: window closes before the start
  MicCheck --> Waiting: cap full
  MicCheck --> QuestionShown: cap not full
  Waiting --> QuestionShown: a place opens
  Waiting --> Expired: no place by the end of the grace period
  QuestionShown --> Thinking: read aloud (default)
  QuestionShown --> Recording: thinking time set to 0
  Thinking --> Recording: student starts, or countdown ends
  Recording --> Transcribing: Done, or time up
  Transcribing --> Deciding
  Deciding --> QuestionShown: follow-up or next question
  Deciding --> Scoring: after the last answer
  Scoring --> Submitted
  Submitted --> Reviewed
  Submitted --> Reset
  Reviewed --> Reset
  Expired --> Reset
  Reset --> Consent: new attempt with unseen questions

  classDef sometimes stroke-dasharray: 5 5
  class Waiting, Reset, Expired sometimes
```

*Each answer loops back to a question until the last one is scored. Waiting, Reset and Expired (dashed) happen only sometimes. Reset is also allowed from every started state; the full list is under "Transitions implemented outside the main diagram".*

A follow-up goes back through "Question shown" like any question, so it gets the same thinking time and answer limit.

Dashed boxes happen only sometimes: **Waiting**, when the concurrency cap is full (M19); **Expired**, when the window closes before the viva starts, or the grace period ends while it is still waiting; and **Reset**, when the lecturer reopens a viva (M20).

**Stored state values:** `not_open`, `ready`, `consent`, `mic_check`, `waiting`, `question_shown`, `thinking`, `recording`, `transcribing`, `deciding`, `interrupted`, `paused`, `scoring`, `submitted`, `reviewed`, `reset`, `expired`, plus `declined` when the student does not consent, and `cancelled` when the student is removed from the course or team. A viva counts as open in any state before `scoring`, and when `declined`. A request that does not fit the current state is refused with a `conflict` error.

**Transitions implemented outside the main diagram:**

- **Opening and consent:** `not_open` moves to `ready` when the lecturer opens vivas. From `ready`, a viva moves to `consent`, directly to `mic_check` (when consenting on ST2), or to `declined` (and from `consent` to `mic_check` or `declined`; from `declined` back to `mic_check` while the window is open). Withdrawing consent from `mic_check` is not allowed.
- **Direct HTTP turn transitions:** Because the browser runs reading, thinking and recording locally, the server accepts `question_shown` or `thinking` directly to `transcribing` on answer upload, `question_shown`, `thinking` or `recording` directly to `deciding` when a turn closes as "no answer", and `interrupted` directly to `transcribing` when a recording saved before a reload uploads first.
- **Interruptions and pause:** Any active turn state (`question_shown`, `thinking`, `recording`, `transcribing`, `deciding`) can move to `interrupted` or `paused`. `waiting` has no active turn or concurrency slot yet, so it does not enter `interrupted` or `paused`. Continuing a `paused` viva moves it to `question_shown`, `deciding`, or `interrupted`.
- **Closing, grace period, reset, and cancellation:** All open states (`not_open` through `paused`, plus `declined`) can move to `cancelled`. Only opened, unstarted states (`ready`, `consent`, `mic_check`, `declined`) move to `expired` when the window closes (`not_open` does not expire). A viva still in `waiting` at the end of the grace period moves to `expired`: it never got a question, so there is nothing to score, and the lecturer can reset it. Any other started, unfinished state (`question_shown`, `thinking`, `recording`, `transcribing`, `deciding`, `interrupted`, `paused`) moves to `scoring` at the end of the grace period. Resetting a viva moves any started, post-start, or expired state (`waiting`, `question_shown`, `thinking`, `recording`, `transcribing`, `deciding`, `interrupted`, `paused`, `scoring`, `submitted`, `reviewed`, `expired`) to `reset`; the old `VivaSession` row stays read-only in `reset`, and the new attempt is created as a separate row starting at `ready` (ready for consent) when enough already-approved unseen questions exist, or at `not_open` when unseen questions still need to be selected and approved first (so `reset` and `cancelled` are terminal on the old row).

### Rules outside the main flow

| Situation | What happens |
| --- | --- |
| Page refresh, closed tab or lost connection | The session is marked interrupted, but its clock keeps running: every question has a server-side deadline (when it was shown, plus the read-aloud allowance, any thinking time and the answer limit). On return, the student gets the same question with only the remaining time, and any recording saved in the browser uploads first (`interrupted` can move directly to `transcribing`). If the deadline passed while they were away, the turn closes with whatever was uploaded, or as "no answer". Each interruption is logged. A reload while no question is open (during an AI outage, or while the next question is on its way) is logged too, but it is not an interruption: no clock is running. |
| Upload fails | The browser keeps the audio and retries 3 times, then keeps trying every 10 seconds while the page is open. The state stays "Recording" until the server confirms. A recording made before the deadline is accepted even if it arrives after it. |
| Transcription fails | Retried once on Groq; if it still fails, the turn is flagged "needs audio review" and the viva continues. Its question is not scored by the AI and stays out of the averages until a person listens and scores it. |
| Silent or empty answer | Silence is decided from the browser's mic level and Whisper's no-speech score, never from whether text came back, because Whisper can invent words such as "Thank you." for a silent clip. The turn is recorded with a "silent audio" flag and any invented text is hidden; no follow-up. |
| AI provider down | The router tries the fallback model; if all fail, the viva pauses with a message and resumes when the student retries. This pause happens between questions, so it uses none of the student's time and does not count as an interruption, and neither does reloading the page during it. |
| Viva window closes | Opened, unstarted sessions (`ready`, `consent`, `mic_check`, `declined`) become `expired` (`not_open` does not expire). A started session can still finish: it closes after a grace period calculated from the settings (45 minutes with default timings), enough for the longest viva plus extra time. |
| More than 3 interruptions | The viva pauses and tells the student to wait. The lecturer chooses Continue (`paused` to `question_shown`, `deciding`, or `interrupted`), which keeps the remaining time (the clock waits until the student's page is open again, up to the grace deadline) and resets the session's interruption counter to 0 so the student gets three reloads again, or Reset (M20). Total reloads stay in `IntegrityEvent` so from 2 reloads on, the "repeated reloads" flag is raised; reloads with no question open don't count towards it. |
| Concurrency cap is full | After the mic check, the session waits in a queue (`waiting`) and moves to `question_shown` automatically when a place opens (or to `expired` if no place opens before the end of the grace period; the lecturer can then reset it). A `paused` viva gives up its place immediately. A promoted session with no question served yet holds its place for 2 minutes so an abandoned waiting-room tab cannot block the queue; an `interrupted` viva holds its place for 10 minutes; and an active viva where the student closes the tab without returning stops holding a place 10 minutes after its open question's `answer_deadline` (or 10 minutes after its last activity when no question is open, such as `deciding`). If the student returns after any of those windows has ended — or when the lecturer chooses Continue on a `paused` viva — while the cap is full, they still resume their viva directly (temporarily exceeding the cap) and no waiting student is promoted until active sessions drop below the cap. |
| Lecturer resets the viva | Any started, post-start, or expired attempt (`waiting` through `reviewed`, plus `expired`) can be closed as `reset` (terminal on that row); a new attempt row is created with unseen questions starting at `ready` (ready for consent) if enough already-approved unseen questions exist, or at `not_open` when questions still need approving first (M20). |
| Technical problem (S18) | The student presses "Report a technical problem" while the viva is running and confirms. The viva pauses, an answer still being recorded is dropped, and the owner and co-owners are emailed. A lecturer or tutor chooses Continue or Reset. Viva review shows the report as information; it is never a flag or an interruption. |
| Viva opened in a second tab or device | The newest tab takes over; the older one shows "This viva is open elsewhere" and stops. The second-tab flag is logged. |
| Viva opened on a phone | Viva pages need a desktop browser; a phone or small touch screen sees a message asking the student to use a computer. |
| Sign-in close to expiring during a viva | A sign-in always lasts longer than the longest viva plus the grace period, and every viva request renews it, so it never ends mid-viva. |
| Repo re-imported after vivas started | Refused with a conflict error once any student in that team has started a viva, the same way timings lock, so nobody is questioned on code that changed under them. |
| Student removed from the course or team | Any open viva is cancelled and written to the audit log, and nothing new is generated for them. Their data stays until the course's data is deleted, or until a lecturer deletes it on Course settings (L4), which still lists a student removed from the course. |
| Two staff decide the same viva at once | A decision is saved with the version it was based on; a save from an outdated page gets a conflict error and reloads. Changing a decision later (for example after an appeal) adds a new Decision row, and the student sees the latest one. |
| Lecturer cancels or moves a booked slot | The booked students are emailed and can rebook before the slot list opens to others again. |
| Microphone stops mid-viva | The browser notices the audio track ended, ends the turn with what it recorded, and shows a message with the Report a technical problem button (S18). |
| Student does not consent | The session becomes declined and the lecturer is emailed. The student can still consent later while the window is open; otherwise the lecturer arranges an in-person viva. |
| Viva not finished by the end of the grace period | A scheduled task submits it with the answers it has. Unanswered questions count as no answer, and the viva gets a "viva not finished" flag. A viva still waiting for a place becomes `expired` instead, since it has no answers. |
