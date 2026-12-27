"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import { Banner } from "@/components/notice";
import { useAiUsage } from "@/lib/api/ai-usage";
import type { AiUsageWarning } from "@/lib/api/types";
import { formatDateTime } from "@/lib/time";

/*
 * UsageBanner: the yellow strip under the top bar of every lecturer page when
 * an AI model has used 80% or more of a daily limit (S9). One model gets a
 * sentence and its reset time; two or more are listed, and AI usage (L12) has
 * the rest. Without a warning, and when the numbers can't be loaded, there is
 * no strip: it must never get in the way of the page under it.
 */
export function UsageBanner() {
  const t = useTranslations("usage");
  const warnings = useAiUsage().data?.warnings ?? [];
  const first = warnings[0];
  if (!first) return null;

  const model = (w: AiUsageWarning) => t("banner.model", { model: w.name, provider: t(`providers.${w.provider}`) });
  const link = <Link href="/usage" className="underline">{t("banner.link")}</Link>;

  if (warnings.length === 1) {
    return (
      <Banner
        tone="warning"
        title={t(`banner.one.${first.limit}`, { model: model(first), percent: first.percent })}
        action={link}
      >
        {t("banner.resets", { time: formatDateTime(first.resets_at) })}
      </Banner>
    );
  }
  const list = warnings.map((w) => t(`banner.item.${w.limit}`, { model: model(w), percent: w.percent })).join(", ");
  return (
    <Banner tone="warning" title={t("banner.many", { count: warnings.length })} action={link}>
      {`${list}.`}
    </Banner>
  );
}
