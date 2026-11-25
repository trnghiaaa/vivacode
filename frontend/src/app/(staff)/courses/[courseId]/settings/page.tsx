import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { CourseShell } from "@/components/staff-shell";
import { SettingsView } from "@/features/courses/settings-view";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L4 · Course settings, /courses/[courseId]/settings (design section 13).
 * Lecturers only: the route guard (lib/auth/routes.ts) shows No access to
 * tutors. The person is loaded on the server for the shell; the course, its
 * people and its audit log load in the browser (TanStack Query).
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("settings");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function CourseSettingsPage({ params }: { params: Promise<{ courseId: string }> }) {
  const { courseId } = await params;
  const [tErrors, loaded] = await Promise.all([
    getTranslations("apiErrors"),
    loadSignedInUser(`/courses/${encodeURIComponent(courseId)}/settings`),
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
      <SettingsView courseId={courseId} />
    </CourseShell>
  );
}
