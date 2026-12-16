import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { ReviewShell } from "@/components/staff-shell";
import { VivaReviewView } from "@/features/review/viva-review";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L11 · Viva review, /vivas/[vivaId]/review (design section 13). Lecturers
 * and tutors. The person is loaded on the server for the shell; the viva's
 * transcript, scores and flags load in the browser.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("vivaReview");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function VivaReviewPage({ params }: { params: Promise<{ vivaId: string }> }) {
  const { vivaId } = await params;
  const [tErrors, loaded] = await Promise.all([
    getTranslations("apiErrors"),
    loadSignedInUser(`/vivas/${encodeURIComponent(vivaId)}/review`),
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
    <ReviewShell user={loaded.me} vivaId={vivaId}>
      <VivaReviewView vivaId={vivaId} />
    </ReviewShell>
  );
}
