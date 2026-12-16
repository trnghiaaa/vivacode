import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { StaffShell } from "@/components/staff-shell";
import { AccountView } from "@/features/account/account-view";
import { loadSignedInUser } from "@/lib/auth/current-user";

/*
 * L13 · Account, /account (design section 13). The person, with their email
 * preferences, is loaded on the server (GET /me); each section saves with
 * PATCH /me and then refreshes this page, so the top bar shows a new name.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("account");
  return { title: `${t("metaTitle")} · VivaCode` };
}

export default async function AccountPage() {
  const [tErrors, loaded] = await Promise.all([getTranslations("apiErrors"), loadSignedInUser("/account")]);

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
    <StaffShell user={loaded.me} active={{ area: "account" }}>
      <AccountView me={loaded.me} />
    </StaffShell>
  );
}
