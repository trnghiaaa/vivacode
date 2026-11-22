"use client";

import { AppShell, type AppShellActive, type AppShellCourse } from "@/components/app-shell";
import { useAssignment } from "@/lib/api/assignments";
import { useSignOut } from "@/lib/api/auth";
import { useCourse, useCourses } from "@/lib/api/courses";
import { useTeam } from "@/lib/api/teams";
import type { CourseDetail, Me } from "@/lib/api/types";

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

/*
 * CourseShell: StaffShell for the pages inside one course (L2 to L4). It loads
 * the course (the same cache entry the page reads) to put its code and
 * assignments in the sidebar; until they arrive the sidebar shows Courses only.
 * The sidebar lists assignments in course order (earliest deadline first),
 * while the overview table puts the newest first, as the mockup draws them.
 */
export function CourseShell({
  user,
  courseId,
  children,
}: {
  user: Me;
  courseId: string;
  children: React.ReactNode;
}) {
  const course = useCourse(courseId);
  return (
    <StaffShell user={user} course={toShellCourse(course.data)} active={{ area: "course" }}>
      {children}
    </StaffShell>
  );
}

/*
 * AssignmentShell: StaffShell for the pages inside one assignment (L5 to L7).
 * The assignment names its course; the course (the same cache entry its
 * overview uses) then fills the sidebar, with this assignment marked.
 */
export function AssignmentShell({
  user,
  assignmentId,
  children,
}: {
  user: Me;
  assignmentId: string;
  children: React.ReactNode;
}) {
  const assignment = useAssignment(assignmentId);
  const course = useCourse(assignment.data?.course.id);
  return (
    <StaffShell user={user} course={toShellCourse(course.data)} active={{ area: "assignment", assignmentId }}>
      {children}
    </StaffShell>
  );
}

/*
 * TeamShell: StaffShell for the pages of one team (L7, L8). The team names
 * its course and assignment; the course fills the sidebar, with the team's
 * assignment marked.
 */
export function TeamShell({ user, teamId, children }: { user: Me; teamId: string; children: React.ReactNode }) {
  const team = useTeam(teamId);
  const course = useCourse(team.data?.course.id);
  const active = team.data
    ? ({ area: "assignment", assignmentId: team.data.assignment.id } as const)
    : ({ area: "course" } as const);
  return (
    <StaffShell user={user} course={toShellCourse(course.data)} active={active}>
      {children}
    </StaffShell>
  );
}

function toShellCourse(course: CourseDetail | undefined): AppShellCourse | undefined {
  if (!course) return undefined;
  return {
    id: course.id,
    code: course.code,
    assignments: [...course.assignments]
      .sort((a, b) => Date.parse(a.deadline) - Date.parse(b.deadline))
      .map(({ id, title }) => ({ id, title })),
  };
}
