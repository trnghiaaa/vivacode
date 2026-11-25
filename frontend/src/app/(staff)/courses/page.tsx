import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { StaffShell } from "@/components/staff-shell";
import { CoursesView } from "@/features/courses/courses-view";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L1 · Courses, /courses (design section 13): where lecturers and tutors land
 * after signing in. The person is loaded on the server for the shell; the
 * course list loads in the browser (TanStack Query), so creating a course
 * refreshes the list and the course switcher together.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("courses");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function CoursesPage() {
  const [tErrors, loaded] = await Promise.all([getTranslations("apiErrors"), loadSignedInUser("/courses")]);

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
    <StaffShell user={loaded.me} active={{ area: "courses" }}>
      <CoursesView canCreate={loaded.me.role === "lecturer"} />
    </StaffShell>
  );
}
