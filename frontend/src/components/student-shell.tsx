"use client";

import Link from "next/link";
import { useEffect } from "react";
import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";
import { SiteFooter } from "@/components/site-footer";
import { UserMenu, type SignOutAction } from "@/components/user-menu";
import { VivaProgress } from "@/components/viva-progress";

/*
 * StudentShell: Student home (ST1). Top bar only (logo, course name, user
 * menu), 16px body, content up to 1200px, site footer.
 */
export function StudentShell({
  user,
  courseName,
  signOutAction,
  children,
}: {
  user: { name: string };
  courseName?: string;
  signOutAction?: SignOutAction;
  children: React.ReactNode;
}) {
  const t = useTranslations("common");
  return (
    <div className="flex min-h-screen flex-col bg-paper text-16 leading-body">
      <header className="flex h-topbar-student flex-none items-center gap-5 border-b border-line px-10">
        <Link href="/home" className="font-bold no-underline">
          {t("appName")}
        </Link>
        {courseName ? <span className="ml-6 hidden text-ink-muted sm:inline">{courseName}</span> : null}
        <UserMenu name={user.name} signOutAction={signOutAction} className="ml-auto" />
      </header>
      <main className="mx-auto flex w-full max-w-student flex-1 flex-col px-10 pt-9">
        {children}
        <div className="h-10" aria-hidden="true" />
        <SiteFooter />
      </main>
    </div>
  );
}

/*
 * VivaShell: the locked layout from Consent to Submitted (ST2 to ST5).
 * No links away. The top bar holds only the logo, where the student is
 * ("Question 3 of 8", "Before you start"), the progress bar and Help, which
 * opens the student guide in a new tab. Leaving the page asks first.
 *
 * `fill` pins the shell to the window height for the viva screen, where the
 * code panel takes the free space and the answer bar sits at the bottom.
 */
export function VivaShell({
  status,
  progress,
  actions,
  banner,
  fill = false,
  warnOnLeave = true,
  helpHref = "/help/student",
  children,
}: {
  status?: React.ReactNode;
  progress?: { current: number; total: number; label?: string };
  /** Extra top-bar controls before Help (for example Report a technical problem, S18). */
  actions?: React.ReactNode;
  /** A full-width strip under the top bar ("You left fullscreen."). */
  banner?: React.ReactNode;
  fill?: boolean;
  warnOnLeave?: boolean;
  helpHref?: string;
  children: React.ReactNode;
}) {
  const t = useTranslations("common");

  useEffect(() => {
    if (!warnOnLeave) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [warnOnLeave]);

  return (
    <div
      className={cn(
        "flex flex-col bg-paper text-16",
        fill ? "h-screen min-h-[760px] leading-ui" : "min-h-screen leading-body",
      )}
    >
      <header className="flex h-topbar-student flex-none items-center gap-5 border-b border-line px-10">
        <span className="font-bold">{t("appName")}</span>
        {status ? <span className="ml-6 font-semibold">{status}</span> : null}
        {progress ? <VivaProgress current={progress.current} total={progress.total} label={progress.label} /> : null}
        <div className="ml-auto flex items-center gap-5">
          {actions}
          <a href={helpHref} target="_blank" rel="noopener" aria-label={t("helpNewTab")}>
            {t("help")}
          </a>
        </div>
      </header>
      {banner}
      {children}
    </div>
  );
}

/* Centred column for the one-task student pages: consent, mic check, waiting, paused, submitted. */
export function StepContent({ className, children }: { className?: string; children: React.ReactNode }) {
  return <main className={cn("mx-auto flex w-full max-w-step flex-1 flex-col p-10", className)}>{children}</main>;
}
