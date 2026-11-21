import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { CourseShell } from "@/components/staff-shell";
import { CourseOverview } from "@/features/courses/course-overview";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L2 · Course overview, /courses/[courseId] (design section 13). The person
 * is loaded on the server for the shell; the course loads in the browser
 * (TanStack Query), so a new assignment refreshes the table and the sidebar
 * together.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("course");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function CoursePage({ params }: { params: Promise<{ courseId: string }> }) {
  const { courseId } = await params;
  const [tErrors, loaded] = await Promise.all([
    getTranslations("apiErrors"),
    loadSignedInUser(`/courses/${encodeURIComponent(courseId)}`),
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
      <CourseOverview courseId={courseId} />
    </CourseShell>
  );
}
