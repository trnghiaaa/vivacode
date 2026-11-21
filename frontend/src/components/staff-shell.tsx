"use client";

import { AppShell, type AppShellActive, type AppShellCourse } from "@/components/app-shell";
import { useSignOut } from "@/lib/api/auth";
import { useCourses } from "@/lib/api/courses";
import type { Me } from "@/lib/api/types";

/*
 * StaffShell: AppShell with its data, for every lecturer and tutor page.
 * - `user` is the person loaded on the server (lib/auth/current-user.ts).
 * - The course switcher lists the courses from GET /courses, the same cache
 *   Courses (L1) reads, so a new course appears in both at once. Until the
 *   list arrives the switcher is left out.
 * - Sign out ends the session, then loads Sign in as a new page, so nothing
 *   cached for this person stays in memory. If the server cannot be reached
 *   the cookie may outlive the click; Sign in is shown anyway.
 */
export function StaffShell({
  user,
  course,
  active,
  children,
}: {
  user: Me;
  course?: AppShellCourse;
  active: AppShellActive;
  children: React.ReactNode;
}) {
  const courses = useCourses();
  const signOut = useSignOut();

  const options = (courses.data?.items ?? []).map(({ id, code, name }) => ({ id, code, name }));

  async function signOutAction() {
    try {
      await signOut.mutateAsync();
    } catch {
      // Go to Sign in anyway: the menu has no room for an error.
    }
    // A full page load on purpose: it drops every cached answer at once.
    window.location.assign("/login"); // eslint-disable-line @next/next/no-location-assign-relative-destination
  }

  return (
    <AppShell
      user={{ name: user.display_name }}
      courses={options}
      course={course}
      active={active}
      signOutAction={signOutAction}
    >
      {children}
    </AppShell>
  );
}
