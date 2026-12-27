import Link from "next/link";
import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";
import { SiteFooter } from "@/components/site-footer";
import { CourseSwitcher, UserMenu, type CourseOption, type SignOutAction } from "@/components/user-menu";

/*
 * AppShell: every lecturer and tutor page (L1 to L13).
 * Top bar (logo, course switcher, Help, user menu), left sidebar, then the
 * page in a 32px-padded column that ends with the site footer. Pages put
 * Breadcrumbs, PageHeader and SectionTabs at the top of `children`.
 *
 * Lecturers also get AI usage (L12, S9) in the sidebar, and a strip under the
 * top bar when an AI model is close to a daily limit. Tutors see neither.
 */

export type AppShellActive =
  | { area: "courses" }
  | { area: "course" }
  | { area: "assignment"; assignmentId: string }
  | { area: "usage" }
  | { area: "account" };

export type AppShellCourse = {
  id: string;
  code: string;
  assignments: { id: string; title: string }[];
};

type AppShellProps = {
  user: { name: string };
  /** Every course this person teaches, for the switcher. */
  courses: CourseOption[];
  /** The course the page belongs to; adds its assignments to the sidebar. */
  course?: AppShellCourse;
  active: AppShellActive;
  /** The AI usage link in the sidebar, for lecturers only. */
  showUsage?: boolean;
  /** A strip under the top bar (UsageBanner). */
  banner?: React.ReactNode;
  helpHref?: string;
  signOutAction?: SignOutAction;
  children: React.ReactNode;
};

export function AppShell({
  user,
  courses,
  course,
  active,
  showUsage = false,
  banner,
  helpHref = "/help/lecturer",
  signOutAction,
  children,
}: AppShellProps) {
  const t = useTranslations();
  return (
    <div className="flex min-h-screen flex-col bg-paper text-14 leading-ui">
      <header className="flex h-topbar flex-none items-center gap-5 border-b border-line bg-paper px-6">
        <Link href="/courses" className="w-logo text-15 font-bold no-underline">
          {t("common.appName")}
        </Link>
        {courses.length > 0 ? <CourseSwitcher courses={courses} currentId={course?.id} /> : null}
        <a href={helpHref} className="ml-auto">
          {t("common.help")}
        </a>
        <UserMenu name={user.name} accountHref="/account" signOutAction={signOutAction} />
      </header>
      {banner}

      <div className="flex flex-1">
        <nav aria-label={t("nav.main")} className="flex w-sidebar flex-none flex-col gap-0.5 border-r border-line py-5.5">
          <SidebarLink href="/courses" current={active.area === "courses"}>
            {t("nav.courses")}
          </SidebarLink>
          {course ? (
            <>
              <SidebarLink href={`/courses/${course.id}`} current={active.area === "course"} className="mt-3.5 text-13" muted>
                {course.code}
              </SidebarLink>
              {course.assignments.map((a) => (
                <SidebarLink
                  key={a.id}
                  href={`/assignments/${a.id}`}
                  current={active.area === "assignment" && active.assignmentId === a.id}
                >
                  {a.title}
                </SidebarLink>
              ))}
            </>
          ) : null}
          <span className="h-4" aria-hidden="true" />
          {showUsage ? (
            <SidebarLink href="/usage" current={active.area === "usage"}>
              {t("nav.usage")}
            </SidebarLink>
          ) : null}
          <SidebarLink href="/account" current={active.area === "account"}>
            {t("nav.account")}
          </SidebarLink>
        </nav>

        <main className="flex min-w-0 flex-1 flex-col px-8 pt-6.5">
          {children}
          <div className="h-10" aria-hidden="true" />
          <SiteFooter />
        </main>
      </div>
    </div>
  );
}

function SidebarLink({
  href,
  current,
  muted = false,
  className,
  children,
}: {
  href: string;
  current: boolean;
  /** The course code line: small and grey unless it is the current page. */
  muted?: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <Link
      href={href}
      aria-current={current ? "page" : undefined}
      className={cn(
        "px-6 py-1.5 no-underline",
        muted && !current && "text-ink-muted",
        current && "border-l-3 border-ink pl-[21px] font-semibold text-ink",
        className,
      )}
    >
      {children}
    </Link>
  );
}
