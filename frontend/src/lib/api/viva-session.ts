import { apiRequest } from "@/lib/api/client";
import type { VivaAnswerResult, VivaEvent, VivaNext, VivaQueueOut, VivaStart, VivaTab } from "@/lib/api/types";

/*
 * The calls the viva screen (ST4) makes while it runs. Every one after
 * attach carries this tab's token in X-Viva-Tab (design section 12); a call
 * from an older tab gets `conflict`, so only one tab runs the viva (M14).
 * Plain functions, not hooks: the viva screen calls them in order.
 */
const path = (vivaId: string, rest: string) => `/vivas/${encodeURIComponent(vivaId)}/${rest}`;
const tab = (token: string) => ({ "X-Viva-Tab": token });

/**
 * An answer's figures besides its audio, kept with the audio in the browser
 * until the server has it. `duration_ms` is only shown on the page; the
 * server measures the length from the file.
 */
export type AnswerMeta = {
  turn_id: string;
  duration_ms: number;
  /** From the start of recording to the first speech; null if none was heard. */
  speech_start_ms: number | null;
  /** Each silence over 2 seconds inside the answer (guide 6.3). */
  pauses_ms: number[];
  /** When recording started (ISO 8601, UTC), by the server's clock. */
  recorded_at: string;
};

/**
 * The multipart body of POST /vivas/{id}/answers (engineering guide 6.3).
 * `savedBeforeReload` marks audio kept in the browser that is sent again
 * (after a reload, or a try that failed or was refused as late), so the server
 * still takes it after the deadline when it was recorded before.
 */
export function answerForm(audio: Blob, meta: AnswerMeta, savedBeforeReload: boolean): FormData {
  const form = new FormData();
  const type = audio.type || "audio/webm";
  form.append("turn_id", meta.turn_id);
  form.append("audio", new File([audio], `answer.${type.includes("mp4") ? "m4a" : "webm"}`, { type }));
  if (meta.speech_start_ms !== null) form.append("speech_start_ms", String(meta.speech_start_ms));
  // Answers kept by an older version of this page have no pauses list.
  form.append("pauses_ms", JSON.stringify(meta.pauses_ms ?? []));
  if (meta.recorded_at) form.append("recorded_at", meta.recorded_at);
  form.append("saved_before_reload", String(savedBeforeReload));
  return form;
}

export const vivaSession = {
  attach: (vivaId: string) => apiRequest<VivaTab>(path(vivaId, "attach"), { method: "POST" }),

  start: (vivaId: string, token: string) =>
    apiRequest<VivaStart>(path(vivaId, "start"), { method: "POST", headers: tab(token) }),

  queue: (vivaId: string, token: string, signal?: AbortSignal) =>
    apiRequest<VivaQueueOut>(path(vivaId, "queue"), { headers: tab(token), signal }),

  next: (vivaId: string, token: string) => apiRequest<VivaNext>(path(vivaId, "next"), { headers: tab(token) }),

  answer: (vivaId: string, token: string, audio: Blob, meta: AnswerMeta, savedBeforeReload = false) =>
    apiRequest<VivaAnswerResult>(path(vivaId, "answers"), {
      method: "POST",
      body: answerForm(audio, meta, savedBeforeReload),
      headers: tab(token),
    }),

  events: (vivaId: string, token: string, events: VivaEvent[]) =>
    apiRequest<void>(path(vivaId, "events"), { method: "POST", body: { events }, headers: tab(token) }),

  /** Pauses the viva and emails the lecturers (S18). Safe to send again while it is paused. */
  reportProblem: (vivaId: string, token: string) =>
    apiRequest<void>(path(vivaId, "technical-problem"), { method: "POST", headers: tab(token) }),

  finish: (vivaId: string, token: string) =>
    apiRequest<void>(path(vivaId, "finish"), { method: "POST", headers: tab(token) }),
};
