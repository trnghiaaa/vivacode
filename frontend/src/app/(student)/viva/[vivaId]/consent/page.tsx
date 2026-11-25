import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { VivaConsent } from "@/features/viva/viva-consent";

/*
 * ST2 · Viva consent, /viva/[vivaId]/consent (design section 13). Students
 * only (route guard). The viva loads in the browser; an ended session meets
 * the 401 handling there, which sends the student to Sign in.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("vivaConsent");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function VivaConsentPage({ params }: { params: Promise<{ vivaId: string }> }) {
  const { vivaId } = await params;
  return <VivaConsent vivaId={vivaId} />;
}
