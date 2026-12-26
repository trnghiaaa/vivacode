"use client";

import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

/*
 * Every page has three states besides its content (design section 13):
 * - LoadingState: a grey "Loading vivas…" line and a skeleton of the content.
 * - EmptyState:   a heading, one sentence and the next step.
 * - ErrorState:   a red ✕ heading, what happened, and Try again.
 * Empty and error states sit between an ink rule and a hairline, like the
 * content they replace.
 */

export function LoadingState({
  label,
  className,
  children,
}: {
  /** "Loading vivas…". Defaults to "Loading…". */
  label?: string;
  className?: string;
  /** A skeleton shaped like the content: TableSkeleton or SkeletonLines. */
  children?: React.ReactNode;
}) {
  const t = useTranslations("states");
  return (
    <div className={cn("mt-4.5", className)}>
      <p role="status" className="m-0 text-ink-muted">
        {label ?? t("loading")}
      </p>
      {children ? <div className="mt-3.5">{children}</div> : null}
    </div>
  );
}

const skeletonWidths = ["w-[70%]", "w-[60%]", "w-[80%]", "w-[75%]", "w-[55%]", "w-[70%]", "w-[40%]", "w-[60%]"];

/* Table header with real column names, then rows of skeleton bars. */
export function TableSkeleton({
  columns,
  rows = 6,
  gridClassName,
}: {
  columns: string[];
  rows?: number;
  /** Column widths, e.g. "grid-cols-[1.2fr_0.7fr_1fr]". Equal columns by default. */
  gridClassName?: string;
}) {
  const grid = cn("grid gap-3.5", gridClassName);
  const style = gridClassName ? undefined : { gridTemplateColumns: `repeat(${columns.length}, minmax(0, 1fr))` };
  return (
    <div aria-hidden="true">
      <div className={cn(grid, "border-b border-ink py-2.5")} style={style}>
        {columns.map((c) => (
          <span key={c} className="text-13 text-ink-muted">
            {c}
          </span>
        ))}
      </div>
      {Array.from({ length: rows }, (_, r) => (
        <div key={r} className={cn(grid, "border-b border-line py-4")} style={style}>
          {columns.map((c, i) => (
            <Skeleton key={c} className={skeletonWidths[i % skeletonWidths.length]} />
          ))}
        </div>
      ))}
    </div>
  );
}

/* Stacked skeleton lines for non-table content (cards, panels). */
export function SkeletonLines({ lines = 3 }: { lines?: number }) {
  return (
    <div aria-hidden="true" className="flex flex-col gap-3">
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} className={skeletonWidths[i % skeletonWidths.length]} />
      ))}
    </div>
  );
}

export function EmptyState({
  title,
  action,
  className,
  children,
}: {
  title: React.ReactNode;
  /** The next step, usually a primary Button. */
  action?: React.ReactNode;
  className?: string;
  children?: React.ReactNode;
}) {
  return (
    <section className={cn("mt-7 border-t border-b border-t-ink border-b-line py-8", className)}>
      <h2 className="type-empty-title">{title}</h2>
      {children ? <p className="m-0 mt-2 max-w-measure text-ink-soft">{children}</p> : null}
      {action ? <div className="mt-4.5">{action}</div> : null}
    </section>
  );
}

/*
 * ErrorState for a page whose data loads on the server: Try again reloads the
 * page's data (router.refresh), keeping the address and anything typed.
 */
export function ServerErrorState(props: Omit<React.ComponentProps<typeof ErrorState>, "onRetry">) {
  const router = useRouter();
  return <ErrorState {...props} onRetry={() => router.refresh()} />;
}

export function ErrorState({
  title,
  onRetry,
  retryRef,
  hint,
  requestId,
  className,
  children,
}: {
  title?: React.ReactNode;
  onRetry?: () => void;
  /** The Try again button, for a page that moves the keyboard focus to it. */
  retryRef?: React.Ref<HTMLButtonElement>;
  /** Grey text beside Try again: "If it keeps happening, …". */
  hint?: React.ReactNode;
  /** The X-Request-ID of the failed call, for bug reports. */
  requestId?: string;
  className?: string;
  /** What happened. Defaults to the generic "did not answer in time". */
  children?: React.ReactNode;
}) {
  const t = useTranslations();
  return (
    <section role="alert" className={cn("mt-6 border-t border-b border-t-ink border-b-line py-6", className)}>
      <h2 className="m-0 text-20 font-semibold">
        <span aria-hidden="true" className="text-danger">
          ✕
        </span>{" "}
        {title ?? t("states.errorTitle")}
      </h2>
      <p className="m-0 mt-2 text-ink-soft">{children ?? t("states.errorBody")}</p>
      {requestId ? <p className="m-0 mt-1 type-meta">{t("states.requestId", { id: requestId })}</p> : null}
      {onRetry || hint ? (
        <div className="mt-4 flex flex-wrap items-center gap-4">
          {onRetry ? (
            <Button ref={retryRef} onClick={onRetry}>
              {t("common.tryAgain")}
            </Button>
          ) : null}
          {hint ? <span className="text-ink-muted">{hint}</span> : null}
        </div>
      ) : null}
    </section>
  );
}
