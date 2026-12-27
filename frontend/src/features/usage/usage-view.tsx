"use client";

import { useTranslations } from "next-intl";

import { Progress } from "@/components/ui/progress";
import { DataTable, type Column } from "@/components/data-table";
import { Notice } from "@/components/notice";
import { PageHeader } from "@/components/page-header";
import { ErrorState, LoadingState, TableSkeleton } from "@/components/page-states";
import { SectionHeading } from "@/components/section-heading";
import { StatRow } from "@/components/stat-row";
import { audioUnit, formatAudio, formatCount, formatTokens } from "@/features/usage/amounts";
import { RequestsChart } from "@/features/usage/requests-chart";
import { useAiUsage } from "@/lib/api/ai-usage";
import type { AiModelUsage, AiUsage, AiUsageError } from "@/lib/api/types";
import { formatDateTime } from "@/lib/time";

/*
 * L12 · AI usage, /usage (design section 13; S9). Lecturers only.
 *
 * - Four totals for today, over every model.
 * - A row per model: requests, and tokens or audio, against the model's daily
 *   limit. Without a limit it shows use only, with no bar.
 * - Requests per day for 14 days, one chart per provider used, since their
 *   days start at different times (each provider's own reset).
 * - The latest failed calls: what kind, for which task. The API sends no
 *   course, student or error text, so none can show here.
 *
 * Limits are per model, so the audio total has none. The warning at 80% is
 * the strip under the top bar (components/usage-banner.tsx).
 */

/** From this share of a limit the amount is bold, with its percentage: the same 80% the API warns at. */
const WARNING_PERCENT = 80;

export function UsageView() {
  const t = useTranslations("usage");
  const tErrors = useTranslations("apiErrors");
  const usage = useAiUsage();
  const loading = usage.isPending || (usage.isError && usage.isFetching);

  if (usage.data) return <Usage usage={usage.data} />;
  return (
    <>
      <PageHeader title={t("title")} />
      {loading ? (
        <LoadingState label={t("loading")}>
          <TableSkeleton
            columns={[t("models.model"), t("models.requests"), t("models.tokensOrAudio")]}
            rows={3}
          />
        </LoadingState>
      ) : (
        <ErrorState
          title={t("loadError")}
          onRetry={() => void usage.refetch()}
          requestId={usage.error?.code === "internal_error" ? (usage.error.requestId ?? undefined) : undefined}
        >
          {tErrors(usage.error?.code === "network_error" ? "network_error" : "internal_error")}
        </ErrorState>
      )}
    </>
  );
}

function Usage({ usage }: { usage: AiUsage }) {
  const t = useTranslations("usage");
  const { totals } = usage;
  const unit = audioUnit(totals.audio_seconds);
  const noBudgets = usage.models.every(
    (m) => m.requests.limit === null && m.tokens.limit === null && m.audio_seconds.limit === null,
  );
  // A provider whose every call was refused has an error to show, not "no requests".
  const charts = usage.providers.filter(
    (p) => p.days.some((d) => d.requests > 0) || usage.recent_errors.some((e) => e.provider === p.provider),
  );

  return (
    <>
      <PageHeader
        title={t("title")}
        meta={[
          t("updated", { time: formatDateTime(usage.generated_at) }),
          ...usage.providers.map((p) =>
            t("resets", { provider: t(`providers.${p.provider}`), time: formatDateTime(p.resets_at) }),
          ),
        ].join(" · ")}
      />
      <StatRow
        className="mt-5"
        label={t("totals.label")}
        stats={[
          { label: t("totals.requests"), value: formatCount(totals.requests) },
          { label: t("totals.tokens"), value: formatTokens(totals.tokens) },
          {
            label: t("totals.audio"),
            value: formatAudio(totals.audio_seconds, unit),
            unit: t(`audioUnits.${unit}`),
          },
          { label: t("totals.errors"), value: formatCount(totals.errors) },
        ]}
      />
      {noBudgets ? <Notice className="mt-4.5">{t("noBudgets")}</Notice> : null}
      <ModelsTable models={usage.models} />

      <SectionHeading
        aside={
          charts.length === 1 ? (
            <span className="text-ink-muted">
              {t("chart.caption", { provider: t(`providers.${charts[0]!.provider}`) })}
            </span>
          ) : undefined
        }
      >
        {t("chart.title")}
      </SectionHeading>
      {charts.length === 0 ? <p className="m-0 mt-3.5 text-ink-muted">{t("chart.empty")}</p> : null}
      {charts.map((provider) => (
        <div key={provider.provider}>
          {charts.length > 1 ? (
            <h3 className="m-0 mt-5 text-14 font-semibold">
              {t("chart.caption", { provider: t(`providers.${provider.provider}`) })}
            </h3>
          ) : null}
          <RequestsChart usage={provider} />
        </div>
      ))}

      <SectionHeading>{t("errors.title")}</SectionHeading>
      <ErrorsTable errors={usage.recent_errors} />
    </>
  );
}

const andList = new Intl.ListFormat("en-GB", { type: "conjunction" });

function ModelsTable({ models }: { models: AiModelUsage[] }) {
  const t = useTranslations("usage");

  /** "Questions, follow-ups and scoring", "Speech to text" or "Fallback". */
  const role = (m: AiModelUsage) => {
    if (m.fallback_only) return t("models.fallback");
    // Only in AI_DAILY_BUDGETS: a limit for a model the app doesn't call.
    if (m.tasks.length === 0) return t("models.notInApp");
    const text = andList.format(m.tasks.map((task) => t(`tasks.${task}`)));
    return text.charAt(0).toUpperCase() + text.slice(1);
  };

  const columns: Column<AiModelUsage>[] = [
    {
      key: "model",
      header: t("models.model"),
      // The other two give way first on a tablet.
      headClassName: "min-w-[190px]",
      cell: (m) => (
        <>
          <span className="font-semibold">
            {t("providerModel", { provider: t(`providers.${m.provider}`), model: m.name })}
          </span>
          <span className="block text-13 text-ink-muted">{role(m)}</span>
        </>
      ),
    },
    {
      key: "requests",
      header: t("models.requests"),
      headClassName: "w-[260px]",
      cell: (m) =>
        unused(m) ? (
          <span className="text-ink-muted">{t("models.notUsed")}</span>
        ) : (
          <Amount amount={m.requests}>
            {m.requests.limit === null
              ? t("amounts.requests", { used: formatCount(m.requests.used) })
              : t("amounts.requestsOf", {
                  used: formatCount(m.requests.used),
                  limit: formatCount(m.requests.limit),
                })}
          </Amount>
        ),
    },
    {
      key: "tokens-or-audio",
      header: t("models.tokensOrAudio"),
      headClassName: "w-[260px]",
      cell: (m) => (unused(m) ? null : <TokensOrAudio model={m} />),
    },
  ];

  return (
    <DataTable
      label={t("models.label")}
      columns={columns}
      rows={models}
      getRowKey={(m) => `${m.provider}/${m.model}`}
      className="mt-3.5"
    />
  );
}

const unused = (m: AiModelUsage) =>
  m.requests.used === 0 && m.tokens.used === 0 && m.audio_seconds.used === 0 && m.errors === 0;

/** Tokens for a text model, audio for speech to text; both when a model has both. */
function TokensOrAudio({ model }: { model: AiModelUsage }) {
  const t = useTranslations("usage");
  const { tokens, audio_seconds: audio } = model;
  const speechOnly = model.tasks.length > 0 && model.tasks.every((task) => task === "transcription");
  const showAudio = audio.used > 0 || audio.limit !== null || speechOnly;
  const showTokens = tokens.used > 0 || tokens.limit !== null || !showAudio;
  const unit = audioUnit(audio.limit ?? audio.used);
  return (
    <div className="flex flex-col gap-2">
      {showTokens ? (
        <Amount amount={tokens}>
          {tokens.limit === null
            ? t("amounts.tokens", { used: formatTokens(tokens.used) })
            : t("amounts.tokensOf", { used: formatTokens(tokens.used), limit: formatTokens(tokens.limit) })}
        </Amount>
      ) : null}
      {showAudio ? (
        <Amount amount={audio}>
          {audio.limit === null
            ? t("amounts.audio", { used: formatAudio(audio.used, unit), unit: t(`audioUnits.${unit}`) })
            : t("amounts.audioOf", {
                used: formatAudio(audio.used, unit),
                limit: formatAudio(audio.limit, unit),
                unit: t(`audioUnits.${unit}`),
              })}
        </Amount>
      ) : null}
    </div>
  );
}

/** "412 of 1,000" over a small bar; bold with its percentage from 80% on. No limit, no bar. */
function Amount({ amount, children }: { amount: AiModelUsage["requests"]; children: string }) {
  const t = useTranslations("usage");
  if (amount.percent === null) return <div>{children}</div>;
  const near = amount.percent >= WARNING_PERCENT;
  return (
    <div>
      {near ? <strong className="font-semibold">{t("amounts.withPercent", { amount: children, percent: amount.percent })}</strong> : children}
      {/* No accessible name: the text above says the same. */}
      <Progress value={amount.percent} className="mt-1 max-w-40" />
    </div>
  );
}

function ErrorsTable({ errors }: { errors: AiUsageError[] }) {
  const t = useTranslations("usage");
  const columns: Column<AiUsageError>[] = [
    { key: "time", header: t("errors.time"), headClassName: "w-[120px]", cell: (e) => formatDateTime(e.at) },
    {
      key: "provider",
      header: t("errors.provider"),
      headClassName: "w-[240px]",
      cell: (e) => t("providerModel", { provider: t(`providers.${e.provider}`), model: e.name }),
    },
    {
      key: "what",
      header: t("errors.what"),
      cell: (e) => t("errors.row", { kind: t(`errors.kinds.${e.kind}`), task: t(`errors.tasks.${e.task}`) }),
    },
  ];
  return (
    <DataTable
      label={t("errors.title")}
      columns={columns}
      rows={errors}
      getRowKey={(e) => `${e.at}/${e.provider}/${e.model}/${e.task}`}
      empty={<p className="m-0 mt-3.5 text-ink-muted">{t("errors.empty")}</p>}
    />
  );
}
