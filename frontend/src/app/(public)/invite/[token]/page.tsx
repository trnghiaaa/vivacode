import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";

import { ServerErrorState } from "@/components/page-states";
import { PublicShell } from "@/components/public-shell";
import { ExistingAccountForm, NewAccountForm } from "@/features/auth/accept-invite-forms";
import { ApiError } from "@/lib/api/client";
import { serverGet } from "@/lib/api/server";
import type { InvitePreview } from "@/lib/api/types";

/*
 * P2 · Accept invite, /invite/[token] (design section 13).
 * The invite is loaded on the server, then the page shows one of:
 * - a new account form (name, password) that creates the account and joins;
 * - "Sign in to join", when the invited email already has an account;
 * - "This invite link no longer works", when it expired or was used.
 * The mockup draws the last two side by side; a visitor sees only one.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("invite");
  return { title: `${t("metaTitle")} · VivaCode` };
}

type Loaded =
  | { kind: "invite"; invite: InvitePreview }
  | { kind: "gone"; invite: InvitePreview | null }
  | { kind: "error"; unreachable: boolean; requestId: string | null };

async function loadInvite(token: string): Promise<Loaded> {
  try {
    const invite = await serverGet<InvitePreview>(`/invites/${encodeURIComponent(token)}`);
    return invite.status === "open" ? { kind: "invite", invite } : { kind: "gone", invite };
  } catch (error) {
    // An unknown token is a link that no longer works, never an error page.
    if (error instanceof ApiError && (error.code === "not_found" || error.code === "conflict")) {
      return { kind: "gone", invite: null };
    }
    return {
      kind: "error",
      unreachable: error instanceof ApiError && error.code === "network_error",
      requestId: error instanceof ApiError ? error.requestId : null,
    };
  }
}

export default async function AcceptInvitePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  const [t, tErrors, loaded] = await Promise.all([
    getTranslations("invite"),
    getTranslations("apiErrors"),
    loadInvite(token),
  ]);

  if (loaded.kind === "error") {
    return (
      <PublicShell width="form">
        <ServerErrorState title={t("loadError")} requestId={loaded.requestId ?? undefined}>
          {tErrors(loaded.unreachable ? "network_error" : "internal_error")}
        </ServerErrorState>
      </PublicShell>
    );
  }

  // A used or expired invite still names the course and lecturer when the server sends them.
  if (loaded.kind === "gone") {
    const gone = loaded.invite;
    return (
      <PublicShell width="form">
        <h1 className="type-page-title">{t("goneTitle")}</h1>
        <p className="m-0 mt-3 text-ink-soft">
          {gone?.inviter_name
            ? t("goneBody", { name: gone.inviter_name, code: gone.course.code })
            : t("goneBodyNoName")}
        </p>
        <p className="m-0 mt-5">
          <Link href="/login">{t("signInInstead")}</Link>
        </p>
      </PublicShell>
    );
  }

  const { invite } = loaded;
  const eyebrow = invite.inviter_name
    ? t("invitedBy", { name: invite.inviter_name })
    : t("invitedNoName", { code: invite.course.code });

  if (invite.has_account) {
    return (
      <PublicShell width="form">
        <span className="text-ink-muted">{eyebrow}</span>
        <h1 className="mt-1.5 type-page-title">{t("existingTitle", { code: invite.course.code })}</h1>
        <p className="m-0 mt-3 text-ink-soft">{t("existingIntro")}</p>
        <ExistingAccountForm token={token} email={invite.email} />
      </PublicShell>
    );
  }

  return (
    <PublicShell width="form">
      <span className="text-ink-muted">{eyebrow}</span>
      <h1 className="mt-1.5 type-page-title">
        {t("joinTitle", { code: invite.course.code, name: invite.course.name })}
      </h1>
      <NewAccountForm token={token} email={invite.email} role={invite.role} />
    </PublicShell>
  );
}
