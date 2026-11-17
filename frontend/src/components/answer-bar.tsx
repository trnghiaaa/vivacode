import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

/*
 * AnswerBar: the bottom of the viva screen, under an ink rule. Four cells
 * (state, timer, details, action) on a fixed grid, so the layout does not
 * jump as the viva moves between thinking, recording, saving and transcript.
 *
 *   <AnswerBar>
 *     <RecordingIndicator />
 *     <CountdownText … />
 *     <div>…time bar and LevelMeter…</div>
 *     <Button size="xl">Done</Button>
 *   </AnswerBar>
 */
export function AnswerBar({ className, children }: { className?: string; children: React.ReactNode }) {
  const t = useTranslations("viva");
  return (
    <footer
      aria-label={t("answerRegion")}
      className={cn(
        "grid flex-none grid-cols-[auto_auto_minmax(0,1fr)_220px] items-center gap-x-8 border-t border-ink px-10 pt-4 pb-4.5",
        className,
      )}
    >
      {children}
    </footer>
  );
}

/* Red dot and "Recording". */
export function RecordingIndicator({ className }: { className?: string }) {
  const t = useTranslations("viva");
  return (
    <span className={cn("flex items-center gap-[9px] text-16 font-semibold text-danger", className)}>
      <span aria-hidden="true" className="size-[11px] rounded-full bg-record" />
      {t("recording")}
    </span>
  );
}

/* The open-arc spinner drawn for "Saving your answer…" and "Retrying…". */
export function Spinner({ className }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      className={cn("animate-spin stroke-ink motion-reduce:animate-none", className)}
      strokeWidth="2.4"
      strokeLinecap="round"
    >
      <path d="M21 12a9 9 0 1 1-6.2-8.6" />
    </svg>
  );
}

/* Spinner and a status word, announced to screen readers. */
export function BusyStatus({ className, children }: { className?: string; children: React.ReactNode }) {
  return (
    <span role="status" className={cn("flex items-center gap-2.5 font-semibold", className)}>
      <Spinner />
      {children}
    </span>
  );
}
