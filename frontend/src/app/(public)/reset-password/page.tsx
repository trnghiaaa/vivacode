import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { PublicShell } from "@/components/public-shell";
import { ChoosePasswordForm } from "@/features/auth/choose-password-form";
import { RequestResetForm } from "@/features/auth/request-reset-form";
import { StepPanel } from "@/features/auth/step-panel";

/*
 * P3 · Reset password, /reset-password (design section 13).
 * - Step 1, no token: ask for a reset link by email.
 * - Step 2, /reset-password?token=…, opened from the email: choose a new password.
 * The mockup draws both steps side by side to show the flow; a visitor only
 * ever sees the one step they are on.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("resetPassword");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function ResetPasswordPage({
  searchParams,
}: {
  searchParams: Promise<{ token?: string | string[] }>;
}) {
  const [t, { token }] = await Promise.all([getTranslations("resetPassword"), searchParams]);
  const resetToken = typeof token === "string" && token.length > 0 ? token : null;

  return (
    <PublicShell width="form">
      {resetToken ? (
        <StepPanel step={t("chooseStep")} title={t("chooseTitle")}>
          <ChoosePasswordForm token={resetToken} />
        </StepPanel>
      ) : (
        <StepPanel step={t("requestStep")} title={t("requestTitle")}>
          <RequestResetForm />
        </StepPanel>
      )}
    </PublicShell>
  );
}
