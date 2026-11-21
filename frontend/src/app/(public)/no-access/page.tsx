import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";

import { Button } from "@/components/ui/button";
import { PublicShell } from "@/components/public-shell";
import { homeFor, type Audience } from "@/lib/auth/routes";
import type { Role } from "@/lib/api/types";

/*
 * No access (design section 13, routing rules). Never opened directly: the
 * route guard (src/proxy.ts) shows it in place of a page meant for another
 * role, keeping that page's address, and passes `for` (who the page is for)
 * and `as` (the signed-in role).
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("noAccess");
  return { title: `${t("metaTitle")} · VivaCode` };
}

const AUDIENCES: readonly Audience[] = ["staff", "lecturers", "students"];
const ROLES: readonly Role[] = ["lecturer", "tutor", "student"];

function pick<T extends string>(value: string | string[] | undefined, allowed: readonly T[]): T | null {
  return typeof value === "string" && (allowed as readonly string[]).includes(value) ? (value as T) : null;
}

export default async function NoAccessPage({
  searchParams,
}: {
  searchParams: Promise<{ for?: string | string[]; as?: string | string[] }>;
}) {
  const [t, params] = await Promise.all([getTranslations("noAccess"), searchParams]);
  const audience = pick(params.for, AUDIENCES);
  const role = pick(params.as, ROLES);

  return (
    <PublicShell width="page">
      <h1 className="type-page-title">{audience ? t("title", { audience }) : t("titleUnknown")}</h1>
      <p className="m-0 mt-3 max-w-measure-sm text-ink-soft">{role ? t("body", { role }) : t("bodyUnknown")}</p>
      <div className="mt-5.5">
        <Button asChild>
          <Link href={role ? homeFor(role) : "/"} className="text-surface no-underline hover:text-surface">
            {role ? t("goHome", { role }) : t("goHomeUnknown")}
          </Link>
        </Button>
      </div>
    </PublicShell>
  );
}
