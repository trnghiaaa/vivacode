import type { AssignmentSettings } from "@/lib/api/types";

/**
 * Assignment.settings with the backend's defaults (design section 11, JSON
 * shapes), as GET /assignments/{id} sends them. Tests override the fields
 * they are about.
 */
export function assignmentSettings(overrides: Partial<AssignmentSettings> = {}): AssignmentSettings {
  return {
    thinking_seconds: 10,
    answer_seconds: 90,
    follow_ups_per_question: 2,
    follow_ups_per_viva: 6,
    question_mix: { explain: 2, why: 3, what_if: 2, trace: 1 },
    per_type_timings: { trace: { thinking_seconds: 20, answer_seconds: 120 } },
    concurrency_cap: 4,
    slots: { enabled: false, slot_minutes: 30, slots_per_day: 8 },
    reminders: { enabled: true, hours_before_close: [48, 24] },
    exclude_patterns: ["node_modules/", "dist/", "build/", "*.lock", "package-lock.json", "*.min.js"],
    language: "en",
    seb: { required: false },
    rubric: null,
    ...overrides,
  };
}
