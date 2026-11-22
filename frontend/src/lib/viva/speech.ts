/*
 * Reading questions aloud with the browser's speech (Web Speech API,
 * speechSynthesis). The question is always on screen too, so a browser
 * without speech still works: speak() then resolves at once.
 */
const available = () => typeof window !== "undefined" && "speechSynthesis" in window;

/**
 * Browsers only allow speech after a click on the page, so Start viva calls
 * this: an empty utterance in the click opens the way for every later one.
 */
export function unlockSpeech() {
  if (!available()) return;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(new SpeechSynthesisUtterance(""));
}

/** Reads `text` aloud; resolves when it ends, fails, or after `maxMs` at the latest. */
export function speak(text: string, maxMs = 30_000): Promise<void> {
  if (!available()) return Promise.resolve();
  return new Promise((resolve) => {
    let finished = false;
    const finish = () => {
      if (finished) return;
      finished = true;
      window.clearTimeout(timer);
      resolve();
    };
    const timer = window.setTimeout(() => {
      window.speechSynthesis.cancel();
      finish();
    }, maxMs);
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "en-GB";
    utterance.onend = finish;
    utterance.onerror = finish;
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(utterance);
  });
}

export function stopSpeaking() {
  if (available()) window.speechSynthesis.cancel();
}
