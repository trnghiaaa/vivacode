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

/**
 * Makes the next answer say `text`. The fake microphone always plays the same
 * clip, so this adds the text to the end of the recording as it is uploaded, and
 * the fake AI provider "hears" it (TRANSCRIPT_MARKER in backend/src/vivacode/ai/fake.py).
 * Call it while the viva is open, before the answer ends; a reload forgets it.
 */
export async function sayInNextAnswer(page: Page, text: string): Promise<void> {
  await page.evaluate((said) => {
    const original = FormData.prototype.append;
    FormData.prototype.append = function (this: FormData, name: string, value: string | Blob) {
      if (name === "audio" && value instanceof File) {
        FormData.prototype.append = original;
        const file = new File([value, `FAKE-TRANSCRIPT:${said}`], value.name, { type: value.type });
        return original.call(this, name, file);
      }
      return original.call(this, name, value as string);
    } as typeof original;
  }, text);
}
