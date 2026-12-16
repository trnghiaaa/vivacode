/*
 * When the student starts speaking in an answer, and the pauses inside it,
 * from the microphone level (design section 6: "Web Audio level threshold in
 * the browser, confirmed by Whisper segment timestamps"). Fed one level
 * reading at a time while recording; sent with the answer (engineering
 * guide 6.3: `speech_start_ms` and `pauses_ms`).
 */
const SPEAKING = 0.08;
const SILENT = 0.04;
/** Only a silence longer than this counts as a pause (guide 6.3). */
export const PAUSE_MS = 2_000;

export class SpeechTiming {
  private startedAt: number;
  private speechAt: number | null = null;
  private quietSince: number | null = null;
  private pauses: number[] = [];

  constructor(now: number) {
    this.startedAt = now;
  }

  /** One level reading (0 to 1) at time `now` (ms). */
  hear(level: number, now: number) {
    if (level >= SPEAKING) {
      if (this.speechAt === null) this.speechAt = now;
      if (this.quietSince !== null && now - this.quietSince > PAUSE_MS) this.pauses.push(Math.round(now - this.quietSince));
      this.quietSince = null;
    } else if (level < SILENT && this.speechAt !== null && this.quietSince === null) {
      this.quietSince = now;
    }
  }

  /** Whether any speech has been heard yet (the replay closes then). */
  get speaking() {
    return this.speechAt !== null;
  }

  /** The figures sent with the answer, at the moment recording ends. */
  result(now: number) {
    // A pause that runs to the end of the answer is not a pause within it.
    return {
      duration_ms: Math.round(now - this.startedAt),
      speech_start_ms: this.speechAt === null ? null : Math.round(this.speechAt - this.startedAt),
      pauses_ms: [...this.pauses],
      recorded_at: new Date(this.startedAt).toISOString(),
    };
  }
}
