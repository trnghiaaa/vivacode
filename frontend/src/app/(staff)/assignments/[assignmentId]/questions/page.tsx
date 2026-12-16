import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { AssignmentShell } from "@/components/staff-shell";
import { QuestionReview } from "@/features/questions/question-review";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L9 · Question review, /assignments/[assignmentId]/questions (design
 * section 13). Lecturers and tutors (M8). The person is loaded on the server
 * for the shell; the students and their question pools load in the browser.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("questions");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function QuestionsPage({
  params,
  searchParams,
}: {
  params: Promise<{ assignmentId: string }>;
  searchParams: Promise<{ student?: string | string[] }>;
}) {
  const [{ assignmentId }, search] = await Promise.all([params, searchParams]);
  const student = Array.isArray(search.student) ? search.student[0] : search.student;
  const path = `/assignments/${encodeURIComponent(assignmentId)}/questions${student ? `?student=${encodeURIComponent(student)}` : ""}`;
  const [tErrors, loaded] = await Promise.all([getTranslations("apiErrors"), loadSignedInUser(path)]);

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
      <QuestionReview assignmentId={assignmentId} />
    </AssignmentShell>
  );
}
