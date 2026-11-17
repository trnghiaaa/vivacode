import Link from "next/link";
import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

/*
 * Breadcrumbs, PageHeader and SectionTabs: the top of every staff page, in
 * that order. "Courses / ISYS2101 / Assignment 2", then the 32px title with
 * its grey meta line and actions on the right, then the section tabs.
 */

export type Crumb = { label: string; href?: string };

export function Breadcrumbs({ items, aside }: { items: Crumb[]; aside?: React.ReactNode }) {
  const t = useTranslations("nav");
  return (
    <div className="flex flex-wrap items-center gap-2 text-ink-muted">
      <nav aria-label={t("breadcrumb")} className="flex flex-wrap items-center gap-2">
        {items.map((item, i) => {
          const last = i === items.length - 1;
          return (
            <span key={`${item.label}-${i}`} className="contents">
              {last || !item.href ? (
                <span aria-current={last ? "page" : undefined} className={last ? "text-ink" : undefined}>
                  {item.label}
                </span>
              ) : (
                <Link href={item.href} className="text-ink-muted no-underline">
                  {item.label}
                </Link>
              )}
              {last ? null : <span aria-hidden="true">/</span>}
            </span>
          );
        })}
      </nav>
      {aside ? <div className="ml-auto flex items-center gap-3.5 text-ink">{aside}</div> : null}
    </div>
  );
}

export function PageHeader({
  title,
  meta,
  actions,
  className,
}: {
  title: React.ReactNode;
  /** Grey line under the title: "Deadline 10 Nov 2026, 23:59 · Viva window …" */
  meta?: React.ReactNode;
  /** Right side: a Badge, a primary button, a decision status. */
  actions?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("mt-5 flex flex-wrap items-end gap-x-6 gap-y-3", className)}>
      <div className="flex flex-col gap-1.5">
        <h1 className="type-page-title">{title}</h1>
        {meta ? <span className="text-ink-muted">{meta}</span> : null}
      </div>
      {actions ? <div className="ml-auto flex flex-wrap items-center gap-2.5">{actions}</div> : null}
    </div>
  );
}

export type SectionTab = { label: string; href: string; current?: boolean };

/* Link tabs that switch a course or assignment sub-page without losing the breadcrumb. */
export function SectionTabs({ items, className }: { items: SectionTab[]; className?: string }) {
  const t = useTranslations("nav");
  return (
    <nav aria-label={t("sections")} className={cn("mt-5.5 flex gap-7 border-b border-line", className)}>
      {items.map((item) => (
        <Link
          key={item.href}
          href={item.href}
          aria-current={item.current ? "page" : undefined}
          className={cn(
            "border-b-2 pb-2.5 text-ink no-underline hover:text-ink",
            item.current ? "border-ink font-semibold" : "border-transparent",
          )}
        >
          {item.label}
        </Link>
      ))}
    </nav>
  );
}
