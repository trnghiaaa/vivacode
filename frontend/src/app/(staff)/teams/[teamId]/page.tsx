import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { TeamShell } from "@/components/staff-shell";
import { TeamSetup } from "@/features/teams/team-setup";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L7 · Team and repo setup, /teams/[teamId] (design section 13).
 * The person is loaded on the server for the shell; the team, its import
 * job and its Git authors load in the browser (TanStack Query), which polls
 * the job every 2 seconds while it runs.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("team");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function TeamPage({ params }: { params: Promise<{ teamId: string }> }) {
  const { teamId } = await params;
  const [tErrors, loaded] = await Promise.all([
    getTranslations("apiErrors"),
    loadSignedInUser(`/teams/${encodeURIComponent(teamId)}`),
  ]);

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
    <TeamShell user={loaded.me} teamId={teamId}>
      <TeamSetup teamId={teamId} />
    </TeamShell>
  );
}
