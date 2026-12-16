import { apiRequest } from "@/lib/api/client";
import type { VivaAnswerResult, VivaEvent, VivaNext, VivaQueue, VivaStart, VivaTab } from "@/lib/api/types";

/*
 * The calls the viva screen (ST4) makes while it runs. Every one after
 * attach carries this tab's token in X-Viva-Tab (design section 12); a call
 * from an older tab gets `conflict`, so only one tab runs the viva (M14).
 * Plain functions, not hooks: the viva screen calls them in order.
 */
const path = (vivaId: string, rest: string) => `/vivas/${encodeURIComponent(vivaId)}/${rest}`;
const tab = (token: string) => ({ "X-Viva-Tab": token });

/** The parts of an answer besides its audio (POST /vivas/{id}/answers). */
export type AnswerMeta = {
  turn_id: string;
  duration_ms: number;
  /** From the start of recording to the first speech; null if none was heard. */
  speech_start_ms: number | null;
  longest_pause_ms: number;
};

export const vivaSession = {
  attach: (vivaId: string) => apiRequest<VivaTab>(path(vivaId, "attach"), { method: "POST" }),

  start: (vivaId: string, token: string) =>
    apiRequest<VivaStart>(path(vivaId, "start"), { method: "POST", headers: tab(token) }),

  queue: (vivaId: string, token: string, signal?: AbortSignal) =>
    apiRequest<VivaQueue>(path(vivaId, "queue"), { headers: tab(token), signal }),

  next: (vivaId: string, token: string) => apiRequest<VivaNext>(path(vivaId, "next"), { headers: tab(token) }),

  answer: (vivaId: string, token: string, audio: Blob, meta: AnswerMeta) => {
    const form = new FormData();
    const type = audio.type || "audio/webm";
    form.append("file", new File([audio], `answer.${type.includes("mp4") ? "m4a" : "webm"}`, { type }));
    for (const [key, value] of Object.entries(meta)) form.append(key, value === null ? "" : String(value));
    return apiRequest<VivaAnswerResult>(path(vivaId, "answers"), { method: "POST", body: form, headers: tab(token) });
  },

  events: (vivaId: string, token: string, events: VivaEvent[]) =>
    apiRequest<void>(path(vivaId, "events"), { method: "POST", body: { events }, headers: tab(token) }),

  finish: (vivaId: string, token: string) =>
    apiRequest<void>(path(vivaId, "finish"), { method: "POST", headers: tab(token) }),
};
