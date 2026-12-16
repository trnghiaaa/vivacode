import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { MicCheck } from "@/features/viva/mic-check";

/*
 * ST3 · Mic check, /viva/[vivaId]/mic-check (design section 13). Students
 * only (route guard). Everything happens in the browser: the microphone,
 * the recording and the viva itself.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("micCheck");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function MicCheckPage({ params }: { params: Promise<{ vivaId: string }> }) {
  const { vivaId } = await params;
  return <MicCheck vivaId={vivaId} />;
}
