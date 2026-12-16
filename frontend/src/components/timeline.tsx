"use client";

import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

/*
 * VivaTimeline: the bar across the top of the review page (L11). One button
 * per question and follow-up, as wide as its answer was long:
 * - open now:        12px ink bar, bold ink number
 * - reviewed:        6px grey bar
 * - not opened yet:  6px white bar with a strong-line outline
 * A follow-up sits 2px after its question and is labelled "+". Flags show
 * under the bar as ◆ (review) or ○ (info). Previous / Next step through.
 */
export type TimelineSegment = {
  /** 1-based question number. */
  question: number;
  followUp?: boolean;
  /** Answer length in seconds; sets the segment's width. */
  seconds: number;
  flag?: "review" | "info";
};

export function VivaTimeline({
  segments,
  current,
  reviewed,
  onSelect,
  className,
}: {
  segments: TimelineSegment[];
  /** The open question number. */
  current: number;
  /** Question numbers already opened. */
  reviewed: ReadonlySet<number> | number[];
  onSelect: (question: number) => void;
  className?: string;
}) {
  const t = useTranslations("review");
  const seen = reviewed instanceof Set ? reviewed : new Set(reviewed);
  const questions = Array.from(new Set(segments.map((s) => s.question))).sort((a, b) => a - b);
  const first = questions[0] ?? 1;
  const last = questions[questions.length - 1] ?? 1;

  return (
    <nav aria-label={t("timeline")} className={cn("mt-6.5 flex flex-col gap-2", className)}>
      <div className="flex items-center gap-4.5">
        <Button
          variant="secondary"
          size="xs"
          className="flex-none"
          disabled={current <= first}
          onClick={() => onSelect(Math.max(first, current - 1))}
        >
          {t("previousQuestion")}
        </Button>
        <div className="flex min-w-0 flex-1 items-end">
          {segments.map((s, i) => {
            const isCurrent = s.question === current;
            const isReviewed = !isCurrent && seen.has(s.question);
            const name = [
              s.followUp ? t("segmentFollowUp", { index: s.question }) : t("segmentQuestion", { index: s.question }),
              isCurrent ? t("segmentCurrent") : isReviewed ? t("segmentReviewed") : t("segmentUnseen"),
              s.flag === "review" ? t("segmentReviewFlag") : s.flag === "info" ? t("segmentInfoFlag") : null,
            ]
              .filter(Boolean)
              .join(", ");
            return (
              <button
                key={`${s.question}-${s.followUp ? "f" : "q"}-${i}`}
                type="button"
                aria-label={name}
                aria-current={isCurrent ? "step" : undefined}
                onClick={() => onSelect(s.question)}
                // Width follows the answer length, a value computed from data.
                style={{ flex: `${Math.max(1, s.seconds)} 1 0` }}
                className={cn(
                  "flex min-w-0 flex-col gap-1 border-0 bg-transparent p-0 text-left text-13 leading-4",
                  s.followUp ? "ml-0.5" : "ml-2.5",
                  isCurrent ? "font-bold text-ink" : "text-ink-muted",
                )}
              >
                <span>{s.followUp ? "+" : s.question}</span>
                <span
                  className={cn(
                    "border",
                    isCurrent
                      ? "h-3 border-ink bg-ink"
                      : isReviewed
                        ? "h-1.5 border-line-strong bg-line-strong"
                        : "h-1.5 border-line-strong bg-surface",
                  )}
                />
                <span className="text-11">{s.flag === "review" ? "◆" : s.flag === "info" ? "○" : " "}</span>
              </button>
            );
          })}
        </div>
        <Button
          variant="secondary"
          size="xs"
          className="flex-none"
          disabled={current >= last}
          onClick={() => onSelect(Math.min(last, current + 1))}
        >
          {t("nextQuestion")}
        </Button>
      </div>
      <span className="type-meta">{t("timelineLegend")}</span>
    </nav>
  );
}
