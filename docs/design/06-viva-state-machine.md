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
  state "Thinking<br/>Off by default" as Thinking
  state "Recording<br/>Default up to 90 s" as Recording
  state "Transcribing<br/>Groq Whisper" as Transcribing
  state "Deciding<br/>Follow-up or next" as Deciding
  state "Scoring<br/>Queued, one AI call" as Scoring
  state "Submitted<br/>Flags added" as Submitted
  state "Reviewed<br/>Lecturer decides" as Reviewed
  state "Reset<br/>Lecturer, with a reason" as Reset

  [*] --> Consent
  Consent --> MicCheck
  MicCheck --> Waiting: cap full
  MicCheck --> QuestionShown: cap not full
  Waiting --> QuestionShown: a place opens
  QuestionShown --> Recording: read aloud (default)
  QuestionShown --> Thinking: thinking time set
  Thinking --> Recording: student starts, or countdown ends
  Recording --> Transcribing: Done, or time up
  Transcribing --> Deciding
  Deciding --> QuestionShown: follow-up or next question
  Deciding --> Scoring: after the last answer
  Scoring --> Submitted
  Submitted --> Reviewed
  Reviewed --> Reset
  Reset --> Consent: new attempt with unseen questions

  classDef sometimes stroke-dasharray: 5 5
  class Thinking, Waiting, Reset sometimes
```

*Each answer loops back to a question until the last one is scored. Thinking, Waiting and Reset (dashed) happen only sometimes.*

A follow-up goes back through "Question shown" like any question, so it gets the same answer limit (and the thinking time, if the lecturer set one).

Dashed boxes happen only sometimes: **Thinking**, only when the lecturer sets a thinking time; **Waiting**, when the concurrency cap is full (M19); and **Reset**, when the lecturer reopens a viva (M20).

**Stored state values:** `not_open`, `ready`, `consent`, `mic_check`, `waiting`, `question_shown`, `thinking`, `recording`, `transcribing`, `deciding`, `interrupted`, `paused`, `scoring`, `submitted`, `reviewed`, `reset`, `expired`, plus `declined` when the student does not consent, and cancelled when the student is removed from the course or team. A request that does not fit the current state is refused with a `conflict` error.

### Rules outside the main flow

| Situation | What happens |
| --- | --- |
| Page refresh, closed tab or lost connection | The session is marked interrupted, but its clock keeps running: every question has a server-side deadline (when it was shown, plus the read-aloud allowance, any thinking time and the answer limit). On return, the student gets the same question with only the remaining time, and any recording saved in the browser uploads first. If the deadline passed while they were away, the turn closes with whatever was uploaded, or as "no answer". Each interruption is logged. |
| Upload fails | The browser keeps the audio and retries 3 times, then keeps trying every 10 seconds while the page is open. The state stays "Recording" until the server confirms. A recording made before the deadline is accepted even if it arrives after it. |
| Transcription fails | Retried once on Groq; if it still fails, the turn is flagged "needs audio review" and the viva continues. |
| Silent or empty answer | Silence is decided from the browser's mic level and Whisper's no-speech score, never from whether text came back, because Whisper can invent words such as "Thank you." for a silent clip. The turn is recorded with a "silent audio" flag and any invented text is hidden; no follow-up. |
| AI provider down | The router tries the fallback model; if all fail, the viva pauses with a message and resumes when the student retries. This pause happens between questions, so it uses none of the student's time and does not count as an interruption. |
| Viva window closes | Unstarted sessions become expired. A started session can still finish: it closes after a grace period calculated from the settings (40 minutes with default timings), enough for the longest viva plus extra time. |
| More than 3 interruptions | The viva pauses and tells the student to wait. The lecturer chooses Continue, which keeps the remaining time, or Reset (M20). From 2 reloads on, the "repeated reloads" flag is raised. |
| Concurrency cap is full | After the mic check, the session waits in a queue (Waiting) and moves to the first question automatically when a place opens. |
| Lecturer resets the viva | The attempt is closed as reset; a new attempt starts at Consent with unseen questions (M20). |
| Technical problem (S18) | The student presses "Report a technical problem". The viva pauses with the moment recorded, and the lecturer is notified. The lecturer chooses Continue or Reset, with no penalty. |
| Viva opened in a second tab or device | The newest tab takes over; the older one shows "This viva is open elsewhere" and stops. The second-tab flag is logged. |
| Viva opened on a phone | Viva pages need a desktop browser; a phone or small touch screen sees a message asking the student to use a computer. |
| Sign-in close to expiring during a viva | A sign-in always lasts longer than the longest viva plus the grace period, and every viva request renews it, so it never ends mid-viva. |
| Repo re-imported after vivas started | Refused with a conflict error once any student in that team has started a viva, the same way timings lock, so nobody is questioned on code that changed under them. |
| Student removed from the course or team | Any open viva is cancelled and written to the audit log, and nothing new is generated for them. Their data follows the normal deletion rules (L4). |
| Two staff decide the same viva at once | A decision is saved with the version it was based on; a save from an outdated page gets a conflict error and reloads. Changing a decision later (for example after an appeal) adds a new Decision row, and the student sees the latest one. |
| Lecturer cancels or moves a booked slot | The booked students are emailed and can rebook before the slot list opens to others again. |
| Microphone stops mid-viva | The browser notices the audio track ended, ends the turn with what it recorded, and shows a message with the Report a technical problem button (S18). |
| Student does not consent | The session becomes declined and the lecturer is emailed. The student can still consent later while the window is open; otherwise the lecturer arranges an in-person viva. |
| Viva not finished by the end of the grace period | A scheduled task submits it with the answers it has. Unanswered questions count as no answer, and the viva gets a "viva not finished" flag. |
