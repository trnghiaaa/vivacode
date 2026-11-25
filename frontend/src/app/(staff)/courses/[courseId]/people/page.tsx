import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { CourseShell } from "@/components/staff-shell";
import { PeopleView } from "@/features/courses/people-view";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L3 · People and invites, /courses/[courseId]/people (design section 13).
 * The person is loaded on the server for the shell; the course and its people
 * load in the browser (TanStack Query), so every change refreshes them together.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("people");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function PeoplePage({ params }: { params: Promise<{ courseId: string }> }) {
  const { courseId } = await params;
  const [tErrors, loaded] = await Promise.all([
    getTranslations("apiErrors"),
    loadSignedInUser(`/courses/${encodeURIComponent(courseId)}/people`),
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
    <CourseShell user={loaded.me} courseId={courseId}>
      <PeopleView courseId={courseId} myUserId={loaded.me.id} />
    </CourseShell>
  );
}
