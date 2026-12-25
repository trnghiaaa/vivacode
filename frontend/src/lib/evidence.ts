/*
 * Where the scores' evidence quotes sit in a transcript (L11, M15). The backend
 * checks each quote against the transcript, but allows different spacing and
 * reads the redacted text the AI was given, so a quote is not always an exact
 * part of the transcript shown here.
 */

/** What takes the place of names and secrets before the AI reads a transcript (backend ai/redaction.py). */
const REDACTED = /the author|\[REDACTED(?:_\w+)?\]/;
/** The one to four words a placeholder can stand for. */
const REMOVED_WORDS = String.raw`\s*\S+?(?:\s+\S+?){0,3}?\s*`;
/** Fewer words than this around a placeholder could match anywhere. */
const MIN_WORDS = 3;

const wordsOf = (text: string) => text.split(/\s+/).filter(Boolean);
const patternOf = (words: string[]) => words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join(String.raw`\s+`);

function matches(text: string, pattern: string): [number, number][] {
  return pattern ? Array.from(text.matchAll(new RegExp(pattern, "g")), (m) => [m.index, m.index + m[0].length]) : [];
}

function quoteRanges(text: string, quote: string): [number, number][] {
  const found = matches(text, patternOf(wordsOf(quote)));
  if (found.length > 0 || !REDACTED.test(quote)) return found;
  // A placeholder at either end is left out: nothing says where the removed words start or stop.
  const parts = quote.split(REDACTED).map(wordsOf).filter((words) => words.length > 0);
  if (parts.flat().length < MIN_WORDS) return [];
  return matches(text, parts.map(patternOf).join(REMOVED_WORDS));
}

/** The [start, end) ranges of `text` that any quote covers, in order; overlapping quotes become one range. */
export function evidenceRanges(text: string, quotes: string[]): [number, number][] {
  const merged: [number, number][] = [];
  for (const [start, end] of quotes.flatMap((q) => quoteRanges(text, q)).sort((a, b) => a[0] - b[0])) {
    const last = merged[merged.length - 1];
    if (last && start < last[1]) last[1] = Math.max(last[1], end);
    else merged.push([start, end]);
  }
  return merged;
}
