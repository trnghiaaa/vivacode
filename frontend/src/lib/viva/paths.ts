import type { VivaState } from "@/lib/api/types";

/*
 * Which student page fits a viva's state, so each step can send the student
 * on if they arrive at the wrong one (a bookmark, Back, a reload): consent,
 * then the mic check, then the viva, then Submitted. Null for a state no
 * step page shows (not open, paused, expired…): the page explains it.
 */
export type VivaStep = "consent" | "mic-check" | "viva" | "done";

const STEP: Partial<Record<VivaState, VivaStep>> = {
  ready: "consent",
  consent: "consent",
  declined: "consent",
  mic_check: "mic-check",
  waiting: "viva",
  question_shown: "viva",
  thinking: "viva",
  recording: "viva",
  transcribing: "viva",
  deciding: "viva",
  interrupted: "viva",
  scoring: "done",
  submitted: "done",
  reviewed: "done",
};

export const stepFor = (state: VivaState): VivaStep | null => STEP[state] ?? null;

export function vivaStepPath(vivaId: string, step: VivaStep): string {
  const base = `/viva/${encodeURIComponent(vivaId)}`;
  return step === "viva" ? base : `${base}/${step}`;
}
