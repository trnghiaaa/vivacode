import Link from "next/link";
import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

/* Bottom of every page: name, privacy notice link, the time-zone reminder. */
export function SiteFooter({ className }: { className?: string }) {
  const t = useTranslations("common");
  return (
    <footer className={cn("mt-auto flex gap-4.5 border-t border-line pt-4.5 pb-5 text-13 text-ink-muted", className)}>
      <span>{t("appName")}</span>
      <Link href="/privacy" className="text-ink-muted">
        {t("privacyNotice")}
      </Link>
      <span>{t("vietnamTime")}</span>
    </footer>
  );
}
