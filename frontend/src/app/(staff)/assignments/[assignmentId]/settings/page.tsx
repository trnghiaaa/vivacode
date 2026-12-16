import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { AssignmentShell } from "@/components/staff-shell";
import { AssignmentSettingsView } from "@/features/assignments/assignment-settings";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L6 · Assignment settings, /assignments/[assignmentId]/settings (design section 13).
 * Lecturers only: the route guard (lib/auth/routes.ts) shows No access to
 * tutors. The person is loaded on the server for the shell; the assignment
 * and the live estimate load in the browser (TanStack Query).
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("assignmentSettings");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function AssignmentSettingsPage({ params }: { params: Promise<{ assignmentId: string }> }) {
  const { assignmentId } = await params;
  const [tErrors, loaded] = await Promise.all([
    getTranslations("apiErrors"),
    loadSignedInUser(`/assignments/${encodeURIComponent(assignmentId)}/settings`),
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
      <AssignmentSettingsView assignmentId={assignmentId} />
    </AssignmentShell>
  );
}
