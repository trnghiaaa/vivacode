"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { hashKey, useIsMutating, useQueryClient, type QueryKey } from "@tanstack/react-query";

/*
 * What the deletes of a course (L4), an assignment (L6) and a team (L7) share.
 * Each hook lives with its page's other hooks and refreshes the parent page's
 * list. The deleted item itself is never reloaded: it would only answer "not
 * found" while the page is still leaving.
 */

/** Everything cached about the work in a course. The keys hold no course id. */
export const COURSE_WORK_KEYS = ["assignments", "teams", "vivas", "jobs"] as const;

export const deleteMutationKey = (id: string) => ["delete", id] as const;

/**
 * True while the item is being deleted. A page that reloads itself (a running
 * job) can find the item gone before the delete has answered, and then keeps
 * what it shows.
 */
export function useIsDeleting(id: string): boolean {
  return useIsMutating({ mutationKey: deleteMutationKey(id) }) > 0;
}

type Leaving = {
  /** The parent page. */
  href: string;
  /** Shown until the parent page opens: "Team 6 is deleted. Opening the assignment…". */
  message: string;
  /** Cached entries to drop besides the work in the course: the deleted course, or the course's people. */
  forget?: QueryKey;
  /** The parent page's own entry, when it is one of COURSE_WORK_KEYS. */
  keep?: QueryKey;
};

/**
 * Goes to the parent page after a delete. The page shows `leaving.message` in
 * place of the deleted item, so nothing on it can be used or reloaded, and the
 * item leaves the cache as the page closes: earlier, the sidebar would load it
 * again. The address is replaced, so Back does not return to the deleted item.
 */
export function useLeaveDeleted() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [leaving, leave] = useState<Leaving | null>(null);

  useEffect(() => {
    if (!leaving) return;
    const { href, forget, keep } = leaving;
    router.replace(href);
    return () => {
      const kept = keep && hashKey(keep);
      for (const area of COURSE_WORK_KEYS) {
        queryClient.removeQueries({ queryKey: [area], predicate: (query) => query.queryHash !== kept });
      }
      if (forget) queryClient.removeQueries({ queryKey: forget });
    };
  }, [leaving, router, queryClient]);

  return { leaving, leave };
}
