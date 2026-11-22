import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { AssignmentShell } from "@/components/staff-shell";
import { VivasList } from "@/features/review/vivas-list";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L10 · Vivas list, /assignments/[assignmentId]/vivas (design section 13).
 * Lecturers and tutors. The person is loaded on the server for the shell;
 * the vivas load in the browser, checked every 10 seconds while any run.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("vivas");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function VivasPage({ params }: { params: Promise<{ assignmentId: string }> }) {
  const { assignmentId } = await params;
  const [tErrors, loaded] = await Promise.all([
    getTranslations("apiErrors"),
    loadSignedInUser(`/assignments/${encodeURIComponent(assignmentId)}/vivas`),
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
      <VivasList assignmentId={assignmentId} />
    </AssignmentShell>
  );
}
