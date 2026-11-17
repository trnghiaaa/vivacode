"use client";

import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

/*
 * The design's view and show toggles.
 *
 * ViewToggleGroup: the "Shelf" on the review page. Pills that put a column
 * on the desk (Transcript, Code, AI scores, Flags). An open pill is ink with
 * its column position in the left cell; a closed one is white with "+".
 * When the desk is full, closed pills are disabled.
 *
 * TextToggleGroup: text options where the chosen one is semibold and
 * underlined ("1×  1.5×").
 *
 * For a single show/hide switch ("Lines around the asked ones",
 * "Use this desk for every viva") use CheckboxField from ui/checkbox.
 */

export type ViewOption = { id: string; label: string };

export function ViewToggleGroup({
  label,
  options,
  selected,
  max,
  onToggle,
  status,
  aside,
  className,
}: {
  /** Group name shown on the left: "Shelf". */
  label: string;
  options: ViewOption[];
  /** Open option ids, in column order. */
  selected: string[];
  max: number;
  onToggle: (id: string) => void;
  /** Grey text after the pills; defaults to "2 of 3 on the desk. Columns follow this order." */
  status?: React.ReactNode;
  /** Right-hand control, e.g. a CheckboxField. */
  aside?: React.ReactNode;
  className?: string;
}) {
  const t = useTranslations("review");
  const full = selected.length >= max;
  const defaultStatus = `${t("shelfStatus", { count: selected.length, max })} ${full ? t("shelfFull") : t("shelfOrder")}`;

  return (
    <div
      role="group"
      aria-label={label}
      className={cn("mt-5.5 flex flex-wrap items-center gap-x-2.5 gap-y-2 border-y border-line py-3.5", className)}
    >
      <span className="mr-1.5 font-semibold">{label}</span>
      {options.map((option) => {
        const position = selected.indexOf(option.id);
        const on = position >= 0;
        const disabled = !on && full;
        return (
          <button
            key={option.id}
            type="button"
            aria-pressed={on}
            disabled={disabled}
            onClick={() => onToggle(option.id)}
            className={cn(
              "flex h-8.5 items-center gap-2.5 rounded-control border pr-3.5",
              on
                ? "border-ink bg-ink font-semibold text-surface"
                : "border-line-strong bg-surface font-medium text-ink disabled:cursor-not-allowed disabled:text-ink-muted",
            )}
          >
            <span
              aria-hidden="true"
              className={cn(
                "flex w-7.5 items-center justify-center self-stretch border-r font-mono text-12",
                on ? "border-ink" : "border-line-strong",
              )}
            >
              {on ? position + 1 : "+"}
            </span>
            {option.label}
          </button>
        );
      })}
      <span className="text-ink-muted">{status ?? defaultStatus}</span>
      {aside ? <span className="ml-auto">{aside}</span> : null}
    </div>
  );
}

export function TextToggleGroup<Value extends string>({
  label,
  options,
  value,
  onChange,
  className,
}: {
  /** Accessible name: "Audio speed". */
  label: string;
  options: { value: Value; label: string }[];
  value: Value;
  onChange: (value: Value) => void;
  className?: string;
}) {
  return (
    <div role="group" aria-label={label} className={cn("flex gap-3", className)}>
      {options.map((option) => {
        const on = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={on}
            onClick={() => onChange(option.value)}
            className={cn(
              "border-0 bg-transparent p-0 text-ink underline-offset-4",
              on ? "font-semibold underline" : "font-normal no-underline",
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
