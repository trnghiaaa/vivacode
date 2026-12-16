import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { PublicShell } from "@/components/public-shell";

/* Framework 404. Uses the shared shell so even a wrong URL looks like VivaCode. */
export default function NotFound() {
  const t = useTranslations("notFound");
  return (
    <PublicShell width="page">
      <h1 className="type-page-title">{t("title")}</h1>
      <p className="m-0 mt-3 max-w-measure-sm text-ink-soft">{t("body")}</p>
      <div className="mt-5.5">
        <Button asChild>
          <Link href="/" className="text-surface no-underline hover:text-surface">
            {t("action")}
          </Link>
        </Button>
      </div>
    </PublicShell>
  );
}
