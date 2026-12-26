"use client";

import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

/*
 * ScoreCard: one rubric score on the review page (M15). Criterion, score out
 * of 3, Override; then the level's wording and the AI's confidence (low
 * confidence is bold: "check first"); then the quoted evidence.
 * Stack them under an ink rule; each card ends on a hairline.
 */
export type Confidence = "low" | "medium" | "high";

export function ScoreCard({
  criterion,
  score,
  levelText,
  confidence,
  quote,
  onOverride,
  className,
}: {
  criterion: string;
  /** Null when nobody has scored it yet: the AI gave no score. */
  score: number | null;
  /** The rubric wording for this level: "Gives a reason." */
  levelText: string;
  /** Null when the AI returned no score for the question, so it has none. */
  confidence: Confidence | null;
  quote?: string;
  onOverride?: () => void;
  className?: string;
}) {
  const t = useTranslations("review");
  return (
    <div className={cn("flex flex-col gap-1 border-b border-line py-3", className)}>
      <div className="flex items-baseline gap-2.5">
        <span className="font-semibold">{criterion}</span>
        <span className="text-16 font-semibold tabular-nums">{t("scoreOf", { score: score ?? "–" })}</span>
        {onOverride ? (
          <button type="button" onClick={onOverride} className="ml-auto link-button">
            {score === null ? t("giveScore") : t("override")}
          </button>
        ) : null}
      </div>
      <span>
        {levelText}{" "}
        {confidence === "low" ? (
          <strong className="font-semibold">{t("lowConfidence")}</strong>
        ) : confidence ? (
          <span className="text-ink-muted">{confidence === "high" ? t("highConfidence") : t("mediumConfidence")}</span>
        ) : null}
      </span>
      {quote ? <span className="text-ink-soft">&ldquo;{quote}&rdquo;</span> : null}
    </div>
  );
}

/*
 * ScoreSegments: an average out of 3 as three 4px segments, 96px wide
 * (the review summary row).
 */
export function ScoreSegments({ value, className }: { value: number; className?: string }) {
  const t = useTranslations("review");
  return (
    <span role="img" aria-label={t("scoreLabel", { score: value })} className={cn("flex w-24 flex-none gap-[3px]", className)}>
      {[0, 1, 2].map((i) => {
        const fill = Math.max(0, Math.min(1, value - i)) * 100;
        return (
          <span key={i} className="h-1 flex-1 bg-line">
            <span className="block h-1 bg-ink" style={{ width: `${fill}%` }} />
          </span>
        );
      })}
    </span>
  );
}
