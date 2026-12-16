import { redirect } from "next/navigation";

/*
 * "/" has no page of its own. The route guard (src/proxy.ts) sends it to the
 * role's home page, or to Sign in without a session, before this runs; this
 * redirect is only the fallback if the guard is skipped.
 */
export default function RootPage() {
  redirect("/login");
}
