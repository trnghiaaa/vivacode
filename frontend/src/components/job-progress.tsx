import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";
import { Progress } from "@/components/ui/progress";
import { StatusLabel, type MarkerState } from "@/components/status-marker";

/*
 * JobProgress: the live steps of a background job (import, generate) on L5
 * and L7: one row per step with its marker and, on the right, how long it
 * took or what it waits for. The page polls GET /jobs/{id} every 2 seconds
 * and passes the result in; on failure it passes `error` with a Retry.
 */
export type JobStepState = "done" | "running" | "waiting" | "failed";

export type JobStep = {
  label: string;
  state: JobStepState;
  /** Right-hand text: "18 s", "waits for author mapping". */
  detail?: React.ReactNode;
};

const toMarker: Record<JobStepState, MarkerState> = {
  done: "done",
  running: "partial",
  waiting: "todo",
  failed: "failed",
};

export function JobProgress({
  steps,
  progress,
  error,
  className,
}: {
  steps: JobStep[];
  /** 0 to 100 while the job runs; leave out when it is finished. */
  progress?: number;
  error?: React.ReactNode;
  className?: string;
}) {
  const t = useTranslations("job");
  return (
    <div className={cn("flex max-w-prose flex-col", className)}>
      {progress !== undefined ? (
        <Progress value={progress} label={t("progress")} valueText={`${Math.round(progress)}%`} className="mt-3" />
      ) : null}
      <ul aria-label={t("steps")} className="m-0 mt-2 list-none p-0">
        {steps.map((step) => (
          <li key={step.label} className="flex items-center gap-3 border-b border-line py-2">
            <StatusLabel state={toMarker[step.state]}>{step.label}</StatusLabel>
            {step.detail ? <span className="ml-auto text-ink-muted">{step.detail}</span> : null}
          </li>
        ))}
      </ul>
      {error ? (
        <p role="alert" className="m-0 mt-3 text-danger">
          {error}
        </p>
      ) : null}
    </div>
  );
}
