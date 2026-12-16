import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { VivaDone } from "@/features/viva/viva-done";

/*
 * ST5 · Viva submitted, /viva/[vivaId]/done (design section 13). Students
 * only (route guard). The viva loads in the browser, like the steps before.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("vivaDone");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function VivaDonePage({ params }: { params: Promise<{ vivaId: string }> }) {
  const { vivaId } = await params;
  return <VivaDone vivaId={vivaId} />;
}
