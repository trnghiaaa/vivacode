import Link from "next/link";
import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";
import { SiteFooter } from "@/components/site-footer";

/*
 * PublicShell: sign in, accept invite, reset password, privacy (P1 to P4) and
 * the no-access page. Logo and Help, a centred column 64px from the top, footer.
 * - form:  440px, one form (sign in, accept invite)
 * - split: 980px, two panels side by side (reset password, invite states)
 * - page:  1040px, reading pages (privacy notice, no access)
 */
const widths = {
  form: "max-w-form",
  split: "max-w-split",
  page: "max-w-page",
} as const;

export function PublicShell({
  width = "form",
  helpHref = "/help",
  children,
}: {
  width?: keyof typeof widths;
  helpHref?: string;
  children: React.ReactNode;
}) {
  const t = useTranslations("common");
  return (
    <div className="flex min-h-screen flex-col bg-paper text-16 leading-body">
      <header className="flex h-topbar-student flex-none items-center border-b border-line px-10">
        {/* "/" goes to the visitor's home page, or to Sign in (src/proxy.ts). */}
        <Link href="/" className="font-bold no-underline">
          {t("appName")}
        </Link>
        <a href={helpHref} className="ml-auto">
          {t("help")}
        </a>
      </header>
      <main className={cn("mx-auto flex w-full flex-1 flex-col px-6 pt-16", widths[width])}>
        {children}
        <div className="h-12" aria-hidden="true" />
      </main>
      <div className="px-10">
        <SiteFooter />
      </div>
    </div>
  );
}
