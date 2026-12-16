import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { StudentHome } from "@/features/viva/student-home";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * ST1 · Student home, /home (design section 13). Students only; the route
 * guard sends staff to No access. The person is loaded on the server for the
 * top bar; their vivas load in the browser (TanStack Query).
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("studentHome");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function StudentHomePage() {
  const [tErrors, loaded] = await Promise.all([getTranslations("apiErrors"), loadSignedInUser("/home")]);

  // Without the person there is no top bar to draw, so the error stands alone.
  if (loaded.kind === "error") {
    return (
      <PublicShell width="page">
        <ServerErrorState requestId={loaded.requestId ?? undefined}>
          {tErrors(loaded.unreachable ? "network_error" : "internal_error")}
        </ServerErrorState>
      </PublicShell>
    );
  }

  return <StudentHome user={loaded.me} />;
}
