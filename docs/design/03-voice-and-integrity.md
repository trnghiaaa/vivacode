# Voice viva and academic integrity

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 6. Voice viva and academic integrity

The viva is **turn by turn**: the system asks, the student speaks, the system transcribes and decides what comes next. This blocks copy-paste from an AI chatbot. It is also far simpler and cheaper than a live two-way voice call, and every step can be logged and replayed.

### How one question runs

1. **Show and speak.** The question appears with its highlighted code, and the browser reads it aloud. A "replay question" button allows 1 replay.
2. **Think: 10 seconds.** Once the question has been read aloud (or as soon as it is shown, if the device has no voice), a thinking countdown runs. Recording starts when it ends, or earlier if the student presses **Start answering now**; unused thinking time is not added to the answer time. The server's deadline for the turn includes a read-aloud allowance of 0.4 seconds per word of the question (at least 3, at most 30 seconds), so reading time never comes out of the thinking or answer time. The lecturer can set 0–30 seconds of thinking time (below); with 0, recording starts as soon as the question has been read aloud. The replay button works until the student starts speaking, and the clock keeps running.
3. **Answer: up to 90 seconds.** A live level meter shows the mic is working. The student presses "Done" or recording stops at 90 seconds. If no speech has been heard after 10 seconds, the page says so and asks the student to check that the microphone isn't muted; the recording goes on, so time to think is never cut short. There is no text box and no re-recording.
4. **Upload and transcribe.** The audio is uploaded and sent to Groq's Whisper speech-to-text model. The transcript appears to the student, so they can see what was captured.
5. **Follow-up or next.** The AI checks the transcript against the expected answer points. If the answer is vague, off-topic or missing a key point, it asks a follow-up (up to 2 per question, up to 6 per viva). Otherwise it moves to the next question.

**Behind one answer.** The diagram shows the calls in order. The browser asks for the next turn once the transcript has been on screen for 3 seconds, because the next turn's clock starts when the server gives it; the follow-up decision runs during that call. Failures (upload, transcription, AI provider) follow the rules in [section 10](06-viva-state-machine.md).

```mermaid
sequenceDiagram
    participant B as Student's browser
    participant API as Backend (FastAPI)
    participant DB as Postgres
    participant ST as Storage
    participant W as Groq Whisper
    participant AI as AI model
    B->>API: GET /vivas/{id}/next
    API->>DB: read state
    API-->>B: question + server deadline
    Note over B: Speak the question aloud, start recording at once,<br/>keep a copy in IndexedDB, mark the first speech
    B->>API: POST /vivas/{id}/answers + audio
    API->>ST: save audio
    rect rgba(80, 140, 220, 0.12)
    API->>W: transcribe
    W-->>API: transcript
    end
    API->>DB: save turn
    API-->>B: transcript
    Note over B: Delete the saved copy, show the transcript for 3 s,<br/>then ask for the next turn
    B->>API: GET /vivas/{id}/next
    rect rgba(80, 140, 220, 0.12)
    API->>AI: follow-up?
    AI-->>API: decision
    end
    API->>DB: save state
    API-->>B: follow-up or next question
```

*The server saves and transcribes every answer before it picks the next turn. Dashed arrows are replies; the two AI calls are shaded.*

The times above are defaults. The lecturer can change them per assignment within allowed ranges: thinking time 0–30 seconds (10 by default), answer limit 45–120 seconds (90 by default), follow-ups 0–2 per question and 0–6 per viva. Extra time for individual students is an accommodation (S5). Settings lock once any student has started, so everyone in an assignment gets the same times.

**Everything else follows the settings.** Nothing that depends on viva length is fixed; it is calculated from the assignment's timings:

| Value | How it is calculated | With default timings |
| --- | --- | --- |
| Longest viva | (8 questions + max follow-ups) × (read-aloud allowance + thinking time + answer limit + about 5 s to save and transcribe). Max follow-ups is the per-viva limit, or 8 × the per-question limit if that is smaller. The read-aloud allowance is that of a typical 25-word question (10 s), so a viva of very long questions can run up to about 5 minutes longer; the grace period's 15-minute margin covers this | 14 × about 115 s, about 27 minutes |
| Standard viva | About 60–65% of the longest, because most answers end before the limit | About 17 minutes |
| Longest possible viva | The longest viva with the maximum settings (30 s thinking, 120 s answer, 6 follow-ups) | 14 × about 165 s, under about 40 minutes |
| Slot length (S13) | Longest viva, rounded up to the next 5 minutes; the lecturer can make it longer | 30 minutes |
| Grace period after the window closes | Longest viva with the largest extra time among the assignment's students (extra time stretches the thinking and answer time), plus 15 minutes, rounded up to the next 5 minutes | 45 minutes |
| Suggested concurrency cap (M19) | Half the provider's tokens-per-minute limit (8,000 on Groq's free tier, M19) divided by the tokens one live viva uses per minute: one follow-up call of about 1,875 tokens per turn ([section 9](05-ai-design.md), free-tier budget). Shorter turns mean more calls per minute and a lower cap. Kept between 1 and 20 | 4 |

Students always see the real configured times on Student home and in the countdowns, never fixed numbers.

**Starting the first question.** Browsers block sound until the user clicks something on the page, so the viva begins with a **Start viva** button. That click also allows the browser to speak every later question.

### Browser technology

| Job | Technology | Why |
| --- | --- | --- |
| Record the answer | MediaRecorder API, WebM/Opus audio (MP4/AAC on Safari) | Built into all modern browsers; small files (about 2–3 MB for a standard viva, up to about 4 MB for the longest) |
| Read the question aloud | Web Speech API (`speechSynthesis`) | Free and runs in the browser; question text is always shown too |
| Mic level meter | Web Audio API (AnalyserNode) | Shows the student the mic works before and during answers |
| Tab and focus tracking | Page Visibility API, window blur and focus events | Logs when the student leaves the viva page |
| Speech start and pauses | Web Audio level threshold in the browser, confirmed by Whisper segment timestamps | Measures response delay and long pauses with no extra service |
| Fullscreen | Fullscreen API | The viva runs fullscreen; every exit is logged |
| One active tab | A per-tab token checked on every viva request | Opening the viva elsewhere closes the first tab, and the event is logged |
| Speech to text | Groq Whisper (`whisper-large-v3-turbo`) | Free tier, fast, supports English and Vietnamese |

The browser's built-in voices vary by device, and some have no Vietnamese voice. The question text is always on screen, so a missing voice never blocks the viva.

### Response delay

Every student gets the same short thinking time, and VivaCode also measures how quickly each student starts speaking once answering begins.

- **What is measured:** the response delay, from the moment recording starts (the end of the thinking time, or when the student presses Start answering now) to the student's first speech. Thinking time never counts as delay.
- **How:** the browser marks speech when the mic level stays above a threshold for 300 ms; the backend confirms it with Whisper's segment timestamps, so a cough or a click does not count.
- **Each student's own pace:** the delay in the mic check, then the median delay across their viva so far. A naturally slow speaker is compared with themselves, not with others.
- **Pauses:** silences inside an answer are measured the same way.

These feed the slow start, long pause and no answer flags below. Trace-the-output questions get 5 extra seconds before a start counts as slow, and extra-time accommodations (S5) scale every threshold.

### Integrity signals

These become **flags for the lecturer, never automatic penalties**. Each flag shows its reason and the moment in the timeline.

| Signal | Rule (default) | Why it is a flag, not proof |
| --- | --- | --- |
| Left the page | Tab hidden or window lost focus during a question | The student may have checked another app, or a notification took focus |
| Slow start | Response delay over 10 seconds and over twice the student's median (trace questions +5 s) | Could mean looking things up, or simply a hard question |
| Long pause | Silence over 8 seconds inside an answer | Could mean reading from somewhere, or losing the thread |
| No answer | No speech in the whole answer, or nothing uploaded by the deadline | Could mean no knowledge, or a microphone problem |
| Pattern of delays | 3 or more slow starts or long pauses in one viva | One slow start means little; a pattern is worth listening to |
| Left fullscreen | The viva left fullscreen mode | Could mean switching apps, or an accidental key press |
| Second tab or device | The viva was opened somewhere else, which closed the first tab | Could mean someone helping, or a student who lost the first tab |
| Repeated reloads | 2 or more reloads or reconnections in one viva | Could mean trying to buy time, or a weak connection |
| Point-to-line miss (S17) | Wrong line clicked, or the click took over 20 seconds | Could mean not knowing the code, or a long file |
| Very short answer | Under 5 seconds of speech | Could mean no knowledge, or a mic problem |
| Silent or noisy audio | Transcript empty or mostly noise | Usually a technical problem |
| Prompt injection | Transcript tries to give the examiner instructions ("ignore your rules") | Logged and shown verbatim |
| Score without evidence | AI score has no valid transcript quote | AI output problem, needs a human |
| Big gap between questions | Strong on some answers, near zero on others about similar code | Could be shared code or a misattributed function |
| Low contribution | The analysis finds the student wrote little of the final code, or fewer than 8 valid questions could be built from their own code (M5) | Could mean little work, or work done in HTML and CSS or through pair programming |
| Low AI confidence | The AI marked a score as low confidence (M15) | The answer may be unclear, or the AI unsure; a human should look |
| Transcription failed | Whisper failed twice on an answer; the audio is kept | A technical problem; listen to the audio |
| Second voice (C9) | More than one speaker heard in an answer | Could mean someone helping, or a voice in the background |
| Viva not finished | The grace period ended before the student finished | Could mean giving up, or a lost connection |

**Severity.** Flags that need a human to look are marked **review** and sort first in the vivas list (S3): pattern of delays, second tab or device, repeated reloads, prompt injection, score without evidence, transcription failed, second voice and viva not finished. A commit author mismatch (M4) also counts as review; a late push is info. All others are **info**, shown on the timeline for context.

### What voice does not stop

A student could still read an answer from a phone, or have someone help them. We reduce this rather than claim to stop it:

- Questions are not shown before the viva, and each student's set is different.
- Follow-ups are generated from the student's own spoken answer, so they cannot be prepared in advance.
- A short thinking time (10 seconds by default), spoken answers under a time limit and slow-start flags make looking up and reading an answer slow and noticeable.
- The viva runs fullscreen in one tab only; leaving fullscreen or opening the viva in a second tab or device is logged.
- "Show me the line" questions (S17) ask the student to click the relevant line in their code before answering, which is hard to hand off to someone else quickly.
- "What if" questions change the code scenario, so a generic AI explanation of the code is not enough.
- The lecturer can mark "Needs follow-up" and meet the student in person.
- Someone else could take the viva in the student's place. A login proves the account, not the speaker. Mitigations: the lockdown browser (S12), an optional webcam snapshot at the start (C7), the lecturer listening to the audio, and in-person follow-up whenever there is doubt.

We will state this honestly in the report: VivaCode raises the effort needed to cheat and gives the lecturer evidence, and the lecturer still decides.

### Accessibility exception

A student who cannot use voice (for example, a speech impairment) can be given text-answer mode by the lecturer (S5). In text mode, paste is blocked, the same time limits apply, and the review page labels the viva "text mode (accommodation)".

### Lockdown browser option (S12)

For stricter vivas, the lecturer can require students to take the viva inside **Safe Exam Browser (SEB)**, a free, open-source exam browser for Windows, macOS and iOS ([download page](https://safeexambrowser.org/download_en.html)). VivaCode itself does not change: SEB opens the normal viva page in a locked, full-screen window.

**What SEB blocks during the viva**

- Other apps and windows, and switching to them
- Other websites (only the VivaCode viva URLs are allowed)
- Copy and paste (the clipboard is cleared on start and quit) and the right-click menu

**How it works with VivaCode**

1. The lecturer turns on "Require Safe Exam Browser" in Assignment settings (L6).
2. VivaCode generates a SEB configuration for that assignment: the start URL, allowed URLs, microphone allowed, quit password.
3. On Student home (ST1), the viva card shows **Open in Safe Exam Browser** with an install link. The button opens the configuration, which starts SEB on the viva.
4. With "send keys in HTTP header" on, SEB adds a `X-SafeExamBrowser-ConfigKeyHash` header to every request ([SEB developer docs](https://safeexambrowser.org/developer/seb-config-key.html)). The backend checks it on every viva route and refuses requests from a normal browser.
5. The review page labels the viva "taken in Safe Exam Browser".

**Limits to plan for**

- No Linux version: students on Linux need a lab computer or an exception.
- Students must install SEB before the viva; the practice viva (ST6) should also run in SEB so they test it first.
- Microphone access must be allowed in the SEB configuration and tested on both Windows and macOS before S12 is used. S12 is not planned for this version.
- SEB does not stop a second device such as a phone; the voice and follow-up design still matters.

**Effort:** about 3–5 days for one person (config generation, header check, setup guide, testing), after the Must flow works.

### Webcam and screen recording option (C7)

This is a stretch feature, built only after the Must flow works end to end. Adding it takes these steps:

1. **Approval first.** Confirm with the lecturer and the university. Face video is more sensitive than voice and may count as sensitive personal data. It needs separate consent, must be optional per assignment, and needs an alternative for students who refuse.
2. **Snapshots, not video.** Take a small webcam photo every 30 seconds (about 30 KB each, roughly 1 MB for a standard viva and 1.6 MB for the longest). Full video would fill the 1 GB free storage after a few dozen vivas.
3. **Screen recording.** The browser asks the student to choose what to share each time. VivaCode checks that the whole screen was chosen and flags the viva if sharing stops. Record at a low frame rate, or take a screenshot every few seconds.
4. **Review page.** Show the images as a thumbnail strip along the viva timeline. No automatic face detection: it misreads people and creates unfair flags, so a human looks instead.
5. **Storage.** Screen recordings likely need a larger free storage service (such as Cloudflare R2) or a shorter retention period.
6. **Effort.** About 1–1.5 weeks for one person.

The report should state the limit honestly: a second device, such as a phone, is still not visible.
