/*
 * The demo accounts that `python -m vivacode.seed` creates on every backend
 * start (README, engineering guide 1.2). Every laptop and CI has the same ones.
 */
export const DEMO_PASSWORD = "VivaCode-Demo-2026";

export const DEMO_LECTURER = "lecturer@vivacode.test";
export const DEMO_TUTOR = "tutor@vivacode.test";
export const DEMO_STUDENT = "student1@vivacode.test";
/** Their viva is open and not started. */
export const DEMO_READY_STUDENT = "student2@vivacode.test";

/**
 * A fresh email for an account a test creates, so a run never meets one left
 * over from an earlier run, and the reset-link limit (3 per email an hour)
 * never trips. The .test domain is reserved, so no real mail can go out.
 */
export function uniqueEmail(label: string): string {
  const stamp = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  return `e2e-${label}-${stamp}@vivacode.test`;
}

/** A fresh password for an account a test creates (17 characters, over the 10 the rules ask for). */
export function freshPassword(): string {
  return `E2e-${crypto.randomUUID().slice(0, 8)}-Pass`;
}
