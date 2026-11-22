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

const dayMonth = new Intl.DateTimeFormat("en-GB", { timeZone: VIETNAM_TIME_ZONE, day: "numeric", month: "short" });

/** "3 Nov" in Vietnam time, for recent dates in a table ("Sent 3 Nov"). */
export function formatShortDate(iso: string | Date): string {
  return dayMonth.format(typeof iso === "string" ? new Date(iso) : iso);
}

const dayParts = new Intl.DateTimeFormat("en-GB", {
  timeZone: VIETNAM_TIME_ZONE,
  day: "numeric",
  month: "short",
  year: "numeric",
});

function vietnamDay(iso: string | Date) {
  const parts = dayParts.formatToParts(typeof iso === "string" ? new Date(iso) : iso);
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === type)?.value ?? "";
  return { day: part("day"), month: part("month"), year: part("year") };
}

/**
 * The two ends of a date range in Vietnam time, with what they share left off
 * the start: 12 and 21 Nov → "12", "21 Nov"; 28 Oct and 4 Nov → "28 Oct",
 * "4 Nov". The year shows only when the range crosses one. The words between
 * them ("12 to 21 Nov") come from the message files.
 */
export function formatDateRangeEnds(start: string | Date, end: string | Date): { start: string; end: string } {
  const a = vietnamDay(start);
  const b = vietnamDay(end);
  if (a.year !== b.year) {
    return { start: `${a.day} ${a.month} ${a.year}`, end: `${b.day} ${b.month} ${b.year}` };
  }
  if (a.month !== b.month) return { start: `${a.day} ${a.month}`, end: `${b.day} ${b.month}` };
  return { start: a.day, end: `${b.day} ${b.month}` };
}

const LOCAL_INPUT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/;

/**
 * A date and time input's value ("2026-11-10T23:59"), read as Vietnam time,
 * as a UTC ISO string for the API ("2026-11-10T16:59:00.000Z"). Vietnam is
 * UTC+7 all year, with no daylight saving. Null when the value is not a full
 * date and time.
 */
export function vietnamInputToUtc(value: string): string | null {
  if (!LOCAL_INPUT.test(value)) return null;
  const date = new Date(`${value}:00+07:00`);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

const isoDay = new Intl.DateTimeFormat("en-CA", { timeZone: VIETNAM_TIME_ZONE, year: "numeric", month: "2-digit", day: "2-digit" });

/** Today's date in Vietnam as a date input's value ("2026-11-21"). */
export function vietnamToday(now: Date = new Date()): string {
  return isoDay.format(now);
}

const inputParts = new Intl.DateTimeFormat("en-CA", {
  timeZone: VIETNAM_TIME_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/** A UTC ISO string as a date and time input's value in Vietnam time: the reverse of vietnamInputToUtc. */
export function utcToVietnamInput(iso: string): string {
  const parts = inputParts.formatToParts(new Date(iso));
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}T${part("hour")}:${part("minute")}`;
}

const clockTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: VIETNAM_TIME_ZONE,
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

/** "10:31" in Vietnam time: a time today ("Checked 10:31", "Opens 08:00"). */
export function formatTime(iso: string | Date): string {
  return clockTime.format(typeof iso === "string" ? new Date(iso) : iso);
}
