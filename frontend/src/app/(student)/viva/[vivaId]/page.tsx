import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { VivaSession } from "@/features/viva/viva-session";

/*
 * ST4 · Viva session, /viva/[vivaId] (design section 13). Students only
 * (route guard). The viva runs in the browser; the server decides every
 * step and deadline.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("vivaSession");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function VivaSessionPage({ params }: { params: Promise<{ vivaId: string }> }) {
  const { vivaId } = await params;
  return <VivaSession vivaId={vivaId} />;
}
