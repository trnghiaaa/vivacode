import { expect, test } from "@playwright/test";

/*
 * Checks the fake-microphone set-up in playwright.config.ts: the browser gets a
 * microphone without a permission prompt, and it plays answer.wav, so the
 * level meter, the mic check and the voice viva hear real speech.
 */
test("the fake microphone plays the sample answer", async ({ page }) => {
  await page.goto("/login");

  const peak = await page.evaluate(async () => {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const context = new AudioContext();
    const analyser = context.createAnalyser();
    context.createMediaStreamSource(stream).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    let loudest = 0;
    // Listen for 2 seconds: answer.wav starts with speech, not silence.
    const until = performance.now() + 2000;
    while (performance.now() < until) {
      analyser.getFloatTimeDomainData(samples);
      for (const sample of samples)
        loudest = Math.max(loudest, Math.abs(sample));
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    stream.getTracks().forEach((track) => track.stop());
    await context.close();
    return loudest;
  });

  expect(peak).toBeGreaterThan(0.05);
});
