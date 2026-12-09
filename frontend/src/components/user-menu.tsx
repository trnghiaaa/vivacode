"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

export type SignOutAction = () => void | Promise<void>;

/* "Lecturer 1 ▾": Account (staff only) and Sign out. */
export function UserMenu({
  name,
  accountHref,
  signOutAction,
  className,
}: {
  name: string;
  /** Staff only. Students have no account page. */
  accountHref?: string;
  /** Ends the session and loads Sign in (useSignOutAction in lib/api/auth.ts). */
  signOutAction?: SignOutAction;
  className?: string;
}) {
  const t = useTranslations("common");
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="secondary" size="xs" className={className} aria-label={t("userMenu", { name })}>
          {name} ▾
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {accountHref ? (
          <DropdownMenuItem asChild>
            <Link href={accountHref} className="no-underline">
              {t("account")}
            </Link>
          </DropdownMenuItem>
        ) : null}
        {accountHref && signOutAction ? <DropdownMenuSeparator /> : null}
        {signOutAction ? (
          // Not a form: choosing an item closes the menu, which unmounts a form
          // before the browser submits it, so the click would do nothing.
          <DropdownMenuItem onSelect={() => void signOutAction()}>{t("signOut")}</DropdownMenuItem>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export type CourseOption = { id: string; code: string; name?: string };

/* "ISYS2101 ▾": jump between the courses this person teaches. */
export function CourseSwitcher({ courses, currentId }: { courses: CourseOption[]; currentId?: string }) {
  const t = useTranslations("common");
  const current = courses.find((c) => c.id === currentId);
  const label = current?.code ?? t("allCourses");
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="secondary" size="xs" aria-label={t("courseSwitcher", { code: label })}>
          {label} ▾
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuRadioGroup value={currentId ?? ""}>
          {courses.map((course) => (
            <DropdownMenuRadioItem key={course.id} value={course.id} asChild>
              <Link href={`/courses/${course.id}`} className="no-underline">
                {course.code}
                {course.name ? <span className="text-ink-muted">{course.name}</span> : null}
              </Link>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <Link href="/courses" className="no-underline">
            {t("allCourses")}
          </Link>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
