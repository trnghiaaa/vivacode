import { redirect } from "next/navigation";

/*
 * "/" has no page of its own: it goes to Sign in. Once the route guard is
 * built (src/proxy.ts), a signed-in user is sent to their home page instead
 * (Courses for staff, Student home for students) before this runs.
 */
export default function RootPage() {
  redirect("/login");
}
