"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";
import { formatClock, secondsUntil } from "@/lib/time";

/*
 * Countdowns always run to a deadline sent by the server, never from a full
 * limit, so a reload shows only the time that is really left (engineering
 * guide 6.3: answer_deadline).
 */

/** Seconds left until `deadline` (UTC ISO), updated a few times a second. `null` before mount. */
export function useCountdown(deadline: string | null | undefined, intervalMs = 250): number | null {
  const [now, setNow] = useState<number | null>(null);

  useEffect(() => {
    if (!deadline) return;
    const tick = () => setNow(Date.now());
    const first = window.requestAnimationFrame(tick);
    const id = window.setInterval(tick, intervalMs);
    return () => {
      window.cancelAnimationFrame(first);
      window.clearInterval(id);
    };
  }, [deadline, intervalMs]);

  return deadline && now !== null ? secondsUntil(deadline, now) : null;
}

/*
 * CountdownRing: the thinking timer. A 64px ring (hairline track, ink arc that
 * shrinks as time runs out) and the seconds in 40px light figures.
 */
export function CountdownRing({
  secondsLeft,
  totalSeconds,
  className,
}: {
  secondsLeft: number;
  totalSeconds: number;
  className?: string;
}) {
  const t = useTranslations("viva");
  const radius = 26;
  const circumference = 2 * Math.PI * radius;
  const fraction = totalSeconds > 0 ? Math.max(0, Math.min(1, secondsLeft / totalSeconds)) : 0;
  const whole = Math.ceil(secondsLeft);

  return (
    <div className={cn("flex items-center gap-3.5", className)}>
      <svg
        role="img"
        aria-label={t("thinkingLeftLabel", { seconds: whole, total: totalSeconds })}
        width="64"
        height="64"
        viewBox="0 0 64 64"
      >
        <circle cx="32" cy="32" r={radius} fill="none" className="stroke-line" strokeWidth="4" />
        <circle
          cx="32"
          cy="32"
          r={radius}
          fill="none"
          className="stroke-ink"
          strokeWidth="4"
          strokeDasharray={`${fraction * circumference} ${circumference}`}
          transform="rotate(-90 32 32)"
        />
      </svg>
      <span role="timer" className="text-40 font-light tabular-nums">
        {formatClock(secondsLeft)}
      </span>
    </div>
  );
}

/*
 * CountdownText: the answer timer. "1:08" in 48px light figures with
 * "left of 1:30" beside it. Pair it with a 4px Progress for the time bar.
 */
export function CountdownText({
  secondsLeft,
  totalSeconds,
  className,
}: {
  secondsLeft: number;
  totalSeconds: number;
  className?: string;
}) {
  const t = useTranslations("viva");
  const clock = formatClock(secondsLeft);
  const minutes = Math.floor(Math.ceil(secondsLeft) / 60);
  const seconds = Math.ceil(secondsLeft) % 60;
  const spoken = minutes > 0 ? t("minutesSeconds", { minutes, seconds }) : t("secondsOnly", { seconds });
  return (
    <div className={cn("flex items-baseline gap-2.5", className)}>
      <span role="timer" aria-label={t("timeLeftLabel", { time: spoken })} className="type-timer">
        {clock}
      </span>
      <span className="text-ink-muted">{t("leftOf", { total: formatClock(totalSeconds) })}</span>
    </div>
  );
}
