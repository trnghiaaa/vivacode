/*
 * Time helpers. The API sends and receives UTC ISO strings; everything shown
 * to people is Vietnam time (engineering guide 4.3).
 */
export const VIETNAM_TIME_ZONE = "Asia/Ho_Chi_Minh";

/** Seconds as a countdown clock: 68 → "1:08", 5 → "0:05". */
export function formatClock(totalSeconds: number): string {
  const s = Math.max(0, Math.ceil(totalSeconds));
  const minutes = Math.floor(s / 60);
  const seconds = s % 60;
  return `${minutes}:${seconds.toString().padStart(2, "0")}`;
}

/** Seconds as a recording offset: 185 → "03:05". */
export function formatOffset(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  return `${Math.floor(s / 60).toString().padStart(2, "0")}:${(s % 60).toString().padStart(2, "0")}`;
}

/** Whole seconds from `now` until a UTC ISO deadline, never below zero. */
export function secondsUntil(deadline: string | Date, now: number = Date.now()): number {
  const end = typeof deadline === "string" ? Date.parse(deadline) : deadline.getTime();
  return Math.max(0, (end - now) / 1000);
}

const dateTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: VIETNAM_TIME_ZONE,
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const dateTimeWithYear = new Intl.DateTimeFormat("en-GB", {
  timeZone: VIETNAM_TIME_ZONE,
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const dateOnly = new Intl.DateTimeFormat("en-GB", {
  timeZone: VIETNAM_TIME_ZONE,
  day: "numeric",
  month: "short",
  year: "numeric",
});

/** "14 Nov, 14:05" in Vietnam time, as in tables. */
export function formatDateTime(iso: string | Date, options: { withYear?: boolean } = {}): string {
  const d = typeof iso === "string" ? new Date(iso) : iso;
  return (options.withYear ? dateTimeWithYear : dateTime).format(d).replace(" at ", ", ");
}

/** "31 May 2027" in Vietnam time. */
export function formatDate(iso: string | Date): string {
  return dateOnly.format(typeof iso === "string" ? new Date(iso) : iso);
}
