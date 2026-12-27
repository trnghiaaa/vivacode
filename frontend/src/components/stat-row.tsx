import { cn } from "@/lib/utils";

/*
 * StatRow: the row of big numbers that opens most pages: an ink rule on top,
 * a hairline under, hairlines between cells. "Students 24", "Vivas done 9 of 16".
 */
export type Stat = {
  label: React.ReactNode;
  value: React.ReactNode;
  /** Grey text after the number: "of 6 teams", "minutes". */
  unit?: React.ReactNode;
  /** Grey line under the number: "Opens 08:00, closes 23:59". */
  note?: React.ReactNode;
  /** Anything else under the number, such as ScoreSegments. */
  extra?: React.ReactNode;
};

const columns = {
  1: "grid-cols-1",
  2: "grid-cols-2",
  3: "grid-cols-3",
  4: "grid-cols-4",
  5: "grid-cols-5",
} as const;

export function StatRow({
  stats,
  label,
  className,
  columnsClassName,
}: {
  stats: Stat[];
  /** Accessible name when the row needs one ("Viva summary"). */
  label?: string;
  className?: string;
  /** Override the equal columns, e.g. "grid-cols-[repeat(3,minmax(0,1fr))_minmax(0,1.2fr)]". */
  columnsClassName?: string;
}) {
  const count = Math.min(5, Math.max(1, stats.length)) as keyof typeof columns;
  return (
    <dl
      aria-label={label}
      className={cn("m-0 grid border-t border-b border-t-ink border-b-line", columnsClassName ?? columns[count], className)}
    >
      {stats.map((stat, i) => (
        <div
          key={i}
          className={cn(
            "flex flex-col gap-1.5 pt-3 pr-4.5 pb-3.5",
            i > 0 && "pl-4.5",
            i < stats.length - 1 && "border-r border-line",
          )}
        >
          <dt className="text-ink-muted">{stat.label}</dt>
          <dd className="m-0 flex flex-wrap items-baseline gap-x-2 gap-y-1.5">
            <span className="type-stat">{stat.value}</span>
            {stat.unit ? <span className="text-ink-muted">{stat.unit}</span> : null}
          </dd>
          {/* A group in a <dl> may hold only <dt> and <dd>. */}
          {stat.note ? <dd className="m-0 text-ink-muted">{stat.note}</dd> : null}
          {stat.extra ? <dd className="m-0">{stat.extra}</dd> : null}
        </div>
      ))}
    </dl>
  );
}
