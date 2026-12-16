import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { Notice } from "@/components/notice";
import { PublicShell } from "@/components/public-shell";
import { SignInForm } from "@/features/auth/sign-in-form";

/*
 * P1 · Sign in, /login (design section 13).
 * The "Create a lecturer account" link in the mockup is C8, not built yet.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("signIn");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function SignInPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string | string[]; reset?: string | string[] }>;
}) {
  const [t, { next, reset }] = await Promise.all([getTranslations("signIn"), searchParams]);

  return (
    <PublicShell width="form">
      {/* After Reset password (P3) sends the user here. */}
      {reset === "done" ? (
        <Notice status className="mb-7">
          {t("passwordChanged")}
        </Notice>
      ) : null}
      <h1 className="type-page-title">{t("title")}</h1>
      <p className="m-0 mt-2 text-ink-muted">{t("intro")}</p>
      <SignInForm next={typeof next === "string" ? next : null} />
      <p className="m-0 mt-7 text-ink-muted">{t("studentsJoin")}</p>
    </PublicShell>
  );
}
