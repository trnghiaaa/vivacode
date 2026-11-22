import type { StudentViva } from "@/lib/api/types";

/*
 * Which student page fits a viva's state, so each step can send the student
 * on if they arrive at the wrong one (a bookmark, Back, a reload): consent,
 * then the mic check, then the viva, then Submitted. Null for a state no
 * step page shows (not open, paused, expired…): the page explains it.
 */
export type VivaStep = "consent" | "mic-check" | "viva" | "done";

const STEP: Partial<Record<StudentViva["state"], VivaStep>> = {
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

/** A mic check is done once the student confirms a transcript; the viva page (ST4) then starts it. */
export function stepFor(viva: Pick<StudentViva, "state" | "mic_check">): VivaStep | null {
  if (viva.state === "mic_check" && viva.mic_check.confirmed) return "viva";
  return STEP[viva.state] ?? null;
}

export function vivaStepPath(vivaId: string, step: VivaStep): string {
  const base = `/viva/${encodeURIComponent(vivaId)}`;
  return step === "viva" ? base : `${base}/${step}`;
}
