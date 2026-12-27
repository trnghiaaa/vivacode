/*
 * The numbers on AI usage (L12), short enough for a table cell. Amounts are
 * cut, not rounded: 199,900 tokens never reads as "200k of 200k" before the
 * limit is reached.
 */

const whole = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 0 });

const cut = (value: number) => Math.floor(value * 10 + 1e-9) / 10;

/** 1000 → "1,000". */
export function formatCount(value: number): string {
  return whole.format(Math.floor(value));
}

/** 950 → "950", 6200 → "6.2k", 186000 → "186k", 1250000 → "1.2M". */
export function formatTokens(value: number): string {
  if (value < 1000) return formatCount(value);
  const [size, unit] = value < 1_000_000 ? [1000, "k"] : [1_000_000, "M"];
  const amount = value / size;
  return `${amount >= 100 ? Math.floor(amount) : cut(amount)}${unit}`;
}

export type AudioUnit = "hours" | "minutes" | "seconds";

const UNIT_SECONDS: Record<AudioUnit, number> = { hours: 3600, minutes: 60, seconds: 1 };

/** The unit that suits a length: hours from an hour on, then minutes, then seconds. */
export function audioUnit(seconds: number): AudioUnit {
  if (seconds >= 3600) return "hours";
  return seconds >= 60 || seconds === 0 ? "minutes" : "seconds";
}

/** 22320 seconds in hours → "6.2". */
export function formatAudio(seconds: number, unit: AudioUnit): string {
  const amount = seconds / UNIT_SECONDS[unit];
  return unit === "seconds" ? formatCount(amount) : String(cut(amount));
}
