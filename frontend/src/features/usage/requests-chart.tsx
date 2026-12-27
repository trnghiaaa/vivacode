import { useTranslations } from "next-intl";

import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatCount } from "@/features/usage/amounts";
import type { AiProviderUsage } from "@/lib/api/types";
import { formatDateRangeEnds, formatShortDate, formatTime } from "@/lib/time";

/*
 * RequestsChart: one provider's requests per day as bars, with the same
 * numbers under "Show as a table". Plain elements and tokens, no chart
 * library. The bars are ink like every other bar: the author colours stand
 * for people. To a screen reader the chart is one image with a summary; the
 * table has every number.
 */

/** The top of the scale: the next 1, 2, 4, 6, 8 or 10 times a power of ten, so half of it is round too. */
export function scaleTop(max: number): number {
  if (max <= 2) return 2;
  const power = 10 ** Math.floor(Math.log10(max));
  return [1, 2, 4, 6, 8, 10].map((step) => step * power).find((top) => top >= max && top % 2 === 0) ?? 10 * power;
}

/** A provider's day ("2026-12-27") as "27 Dec". Its midnight UTC is the same date in Vietnam. */
const dayLabel = (date: string) => formatShortDate(`${date}T00:00:00Z`);

export function RequestsChart({ usage }: { usage: AiProviderUsage }) {
  const t = useTranslations("usage");
  const provider = t(`providers.${usage.provider}`);
  const days = usage.days;
  const first = days[0];
  const last = days.at(-1);
  if (!first || !last) return null;

  const highest = days.reduce((best, day) => (day.requests > best.requests ? day : best), first);
  const top = scaleTop(highest.requests);
  const range = formatDateRangeEnds(`${first.date}T00:00:00Z`, `${last.date}T00:00:00Z`);
  const summary =
    highest.requests > 0
      ? t("chart.label", { provider, ...range, max: formatCount(highest.requests), day: dayLabel(highest.date) })
      : t("chart.labelNone", { provider, ...range });
  const name = (date: string) => (date === last.date ? t("chart.today", { day: dayLabel(date) }) : dayLabel(date));

  return (
    <div className="mt-3.5 max-w-[800px]">
      <div role="img" aria-label={summary} className="grid grid-cols-[minmax(0,1fr)_40px] gap-x-1.5 pt-2 text-11 text-ink-muted">
        <div className="relative h-45">
          {[0, 50, 100].map((at) => (
            <span key={at} className="absolute inset-x-0 border-t border-line" style={{ bottom: `${at}%` }} />
          ))}
          <div className="absolute inset-0 flex">
            {days.map((day) => (
              // The whole column answers the pointer, not only the bar.
              <div key={day.date} className="group relative flex flex-1 items-end px-px sm:px-0.5">
                <span
                  data-slot="bar"
                  className="w-full bg-ink group-hover:bg-ink-soft"
                  // A day with a few requests still shows.
                  style={{ height: `${(day.requests / top) * 100}%`, minHeight: day.requests > 0 ? 2 : 0 }}
                />
                <span className="pointer-events-none absolute bottom-full left-1/2 z-10 hidden -translate-x-1/2 translate-y-5 border border-line-strong bg-surface px-1.5 py-1 whitespace-nowrap text-ink group-hover:block group-first:left-0 group-first:translate-x-0 group-last:right-0 group-last:left-auto group-last:translate-x-0">
                  {t("chart.bar", { day: name(day.date), count: day.requests })}
                </span>
              </div>
            ))}
          </div>
        </div>
        <div className="relative h-45">
          {[0, 50, 100].map((at) => (
            <span key={at} className="absolute left-0 translate-y-1/2" style={{ bottom: `${at}%` }}>
              {formatCount((top * at) / 100)}
            </span>
          ))}
        </div>
        <div className="mt-1.5 flex">
          {days.map((day, i) => {
            const [number, month] = dayLabel(day.date).split(" ");
            return (
              <span key={day.date} className="flex-1 text-center tabular-nums">
                {number}
                {/* The month where it starts, so 30, 1, 2 can't be misread. */}
                <span className="block">{i === 0 || number === "1" ? month : null}</span>
              </span>
            );
          })}
        </div>
      </div>
      <p className="m-0 mt-2 text-13 text-ink-muted">
        {t("chart.dayStarts", { time: formatTime(usage.resets_at), provider })}
      </p>
      <details className="mt-2">
        <summary className="w-fit cursor-pointer">{t("chart.showTable")}</summary>
        <div className="mt-2 w-fit">
          <Table aria-label={t("chart.tableLabel", { provider })}>
            <TableHeader>
              <TableRow>
                <TableHead>{t("chart.day")}</TableHead>
                <TableHead className="pr-0 text-right">{t("chart.requests")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {days.map((day) => (
                <TableRow key={day.date}>
                  <TableCell className="py-1">{name(day.date)}</TableCell>
                  <TableCell className="py-1 pr-0 text-right">{formatCount(day.requests)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </details>
    </div>
  );
}
