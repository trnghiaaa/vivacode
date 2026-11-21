import type { Metadata } from "next";
import { useTranslations } from "next-intl";
import { getTranslations } from "next-intl/server";

import { PublicShell } from "@/components/public-shell";
import { formatDate } from "@/lib/time";

/*
 * P4 · Privacy notice, /privacy (design sections 13 and 15).
 * Public, linked from every invite, the consent page and the footer.
 * The text lives in en.json under "privacy". Change LAST_UPDATED whenever it
 * changes, so readers can tell which version they agreed to.
 */
const LAST_UPDATED = "2026-11-20";

/** Section ids, in page order. Each has a title and body in en.json. */
const SECTIONS = ["collects", "why", "processors", "whoSees", "retention", "choices"] as const;

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("privacy");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default function PrivacyPage() {
  const t = useTranslations("privacy");

  return (
    <PublicShell width="page">
      <h1 className="type-page-title">{t("title")}</h1>
      <span className="mt-1.5 text-ink-muted">{t("lastUpdated", { date: formatDate(LAST_UPDATED) })}</span>

      <div className="mt-6 flex flex-col gap-8 md:flex-row md:gap-14">
        <nav
          aria-label={t("onThisPage")}
          className="flex flex-col self-start border-t border-ink pt-3.5 md:sticky md:top-6 md:w-50 md:flex-none"
        >
          {SECTIONS.map((id) => (
            <a key={id} href={`#${id}`} className="py-1 no-underline">
              {t(`sections.${id}.title`)}
            </a>
          ))}
        </nav>

        <div className="min-w-0 flex-1 border-t border-ink">
          {SECTIONS.map((id) => (
            <section key={id} id={id} aria-labelledby={`${id}-title`} className="border-b border-line py-5">
              <h2 id={`${id}-title`} className="mb-2 type-panel-title">
                {t(`sections.${id}.title`)}
              </h2>
              <p className="m-0 max-w-prose">{t(`sections.${id}.body`)}</p>
            </section>
          ))}
        </div>
      </div>
    </PublicShell>
  );
}
