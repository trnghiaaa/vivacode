import type { Page } from "@playwright/test";

/*
 * The viva reads each question aloud with the computer's own voice, which would
 * play through the speakers of whoever runs the tests. This keeps it silent:
 * every utterance ends at once, and its text is kept so a test can check what
 * would have been read. Call it before the page opens.
 */
export async function silenceSpeech(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const spoken: string[] = [];
    Object.assign(window, { spokenByTest: spoken });
    window.speechSynthesis.speak = (utterance) => {
      if (utterance.text.trim()) spoken.push(utterance.text);
      window.setTimeout(() => {
        utterance.dispatchEvent(new Event("start"));
        utterance.dispatchEvent(new Event("end"));
      }, 50);
    };
  });
}

/** What the page has read aloud since it last loaded. */
export async function spokenTexts(page: Page): Promise<string[]> {
  return page.evaluate(() => (window as unknown as { spokenByTest: string[] }).spokenByTest);
}
