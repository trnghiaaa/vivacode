import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { StaffShell } from "@/components/staff-shell";
import { UsageView } from "@/features/usage/usage-view";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L12 · AI usage, /usage (design section 13; S9). Lecturers only: the rule in
 * lib/auth/routes.ts sends anyone else away. The numbers load in the browser,
 * from the same cache as the warning strip.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("usage");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function UsagePage() {
  const [tErrors, loaded] = await Promise.all([getTranslations("apiErrors"), loadSignedInUser("/usage")]);

  // Without the person there is no shell to draw, so the error stands alone.
  if (loaded.kind === "error") {
    return (
      <PublicShell width="page">
        <ServerErrorState requestId={loaded.requestId ?? undefined}>
          {tErrors(loaded.unreachable ? "network_error" : "internal_error")}
        </ServerErrorState>
      </PublicShell>
    );
  }

  return (
    <StaffShell user={loaded.me} active={{ area: "usage" }}>
      <UsageView />
    </StaffShell>
  );
}
