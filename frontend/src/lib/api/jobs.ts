"use client";

import { useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import type { Job } from "@/lib/api/types";

/** How often a running job is checked (design section 13: every 2 s). */
export const POLL_MS = 2000;

/**
 * GET /jobs/{id} (engineering guide 6.3), every 2 seconds while the job is
 * queued or running. When it ends, `refreshKey` is refreshed so the page
 * shows the result: the assignment's pipeline (L5) or the team (L7).
 */
export function useJob(jobId: string | undefined, refreshKey: QueryKey) {
  const queryClient = useQueryClient();
  return useQuery<Job, ApiError>({
    queryKey: ["jobs", jobId ?? ""],
    queryFn: async ({ signal }) => {
      const job = await apiRequest<Job>(`/jobs/${encodeURIComponent(jobId!)}`, { signal });
      if (job.status === "done" || job.status === "failed") {
        void queryClient.invalidateQueries({ queryKey: refreshKey });
      }
      return job;
    },
    enabled: jobId !== undefined,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "done" || status === "failed" ? false : POLL_MS;
    },
  });
}
