"use client";

import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";
import { levelWord } from "@/lib/audio/level-meter";

/*
 * LevelMeter: the live microphone level.
 * - compact: viva answer bar. "Microphone", a 3px grey bar up to 220px, "hearing you".
 * - large:   mic check. "Level", a 6px ink bar up to 320px, "hearing you".
 * Feed it `useAudioLevel(stream)` from lib/audio/level-meter.ts.
 */
export function LevelMeter({
  level,
  variant = "compact",
  className,
}: {
  /** 0 to 1 */
  level: number;
  variant?: "compact" | "large";
  className?: string;
}) {
  const t = useTranslations("viva");
  const word = levelWord(level);
  const large = variant === "large";
  const percent = Math.round(Math.max(0, Math.min(1, level)) * 100);

  return (
    <div className={cn("flex items-center", large ? "gap-3" : "gap-2.5 text-14 text-ink-muted", className)}>
      <span className={large ? "text-ink-muted" : undefined}>{large ? t("level") : t("microphone")}</span>
      <div
        role="img"
        aria-label={t("levelLabel", { level: t(`levels.${word}`) })}
        className={cn("flex-1 bg-line", large ? "h-1.5 max-w-80" : "h-[3px] max-w-55")}
      >
        <div className={cn("h-full", large ? "bg-ink" : "bg-ink-muted")} style={{ width: `${percent}%` }} />
      </div>
      <span className={large ? "text-ink-muted" : undefined}>{word === "silent" ? t("notHearingYou") : t("hearingYou")}</span>
    </div>
  );
}
