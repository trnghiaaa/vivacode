"use client";

import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

/*
 * InlinePanel: the white, ink-bordered panel that opens in place for a short
 * task ("New course", "Reset Student K's viva"), with Cancel on the right.
 */
export function InlinePanel({
  title,
  onCancel,
  cancelLabel,
  className,
  children,
}: {
  title: string;
  onCancel?: () => void;
  cancelLabel?: string;
  className?: string;
  children: React.ReactNode;
}) {
  const t = useTranslations("common");
  return (
    <section aria-label={title} className={cn("mt-5.5 border border-ink bg-surface px-5.5 py-5", className)}>
      <div className="flex items-baseline">
        <h2 className="type-panel-title">{title}</h2>
        {onCancel ? (
          <button type="button" onClick={onCancel} className="ml-auto link-button">
            {cancelLabel ?? t("cancel")}
          </button>
        ) : null}
      </div>
      {children}
    </section>
  );
}
