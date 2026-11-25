import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { AssignmentShell } from "@/components/staff-shell";
import { AssignmentOverview } from "@/features/assignments/assignment-overview";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L5 · Assignment overview, /assignments/[assignmentId] (design section 13).
 * The person is loaded on the server for the shell; the assignment, its
 * teams and jobs load in the browser (TanStack Query), which also polls
 * them every 2 seconds while anything is in progress.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("assignment");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function AssignmentPage({ params }: { params: Promise<{ assignmentId: string }> }) {
  const { assignmentId } = await params;
  const [tErrors, loaded] = await Promise.all([
    getTranslations("apiErrors"),
    loadSignedInUser(`/assignments/${encodeURIComponent(assignmentId)}`),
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
    <AssignmentShell user={loaded.me} assignmentId={assignmentId}>
      <AssignmentOverview assignmentId={assignmentId} />
    </AssignmentShell>
  );
}
