"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { assignmentQueryKey } from "@/lib/api/assignments";
import { apiRequest, type ApiError } from "@/lib/api/client";
import { coursesQueryKey } from "@/lib/api/courses";
import type { ResetRequest, ResetResult, VivaList } from "@/lib/api/types";

/*
 * Viva review hooks for staff (L10, L11; design section 12: Review). The list
 * is under the assignment, so a change refreshes the assignment too.
 */
export const vivaListQueryKey = (assignmentId: string) => [...assignmentQueryKey(assignmentId), "vivas"] as const;

/** While vivas run, the list and its live counts are checked every 10 seconds. */
const LIVE_MS = 10_000;

/** GET /assignments/{id}/vivas: every student's viva, and how many are running, waiting or paused. */
export function useVivaList(assignmentId: string) {
  return useQuery<VivaList, ApiError>({
    queryKey: vivaListQueryKey(assignmentId),
    queryFn: ({ signal }) =>
      apiRequest<VivaList>(`/assignments/${encodeURIComponent(assignmentId)}/vivas`, { signal }),
    refetchInterval: (query) => {
      const live = query.state.data?.live;
      return live && live.in_progress + live.waiting > 0 ? LIVE_MS : false;
    },
  });
}

function useRefresh(assignmentId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: assignmentQueryKey(assignmentId) }),
      queryClient.invalidateQueries({ queryKey: coursesQueryKey }),
    ]);
}

/** POST /vivas/{id}/reset: close this attempt and open a new one (M20). */
export function useResetViva(assignmentId: string) {
  const refresh = useRefresh(assignmentId);
  return useMutation<ResetResult, ApiError, { vivaId: string; body: ResetRequest }>({
    mutationFn: ({ vivaId, body }) =>
      apiRequest<ResetResult>(`/vivas/${encodeURIComponent(vivaId)}/reset`, { method: "POST", body }),
    onSuccess: refresh,
  });
}

/** POST /vivas/{id}/continue: let a paused viva go on with its remaining time. */
export function useContinueViva(assignmentId: string) {
  const refresh = useRefresh(assignmentId);
  return useMutation<void, ApiError, string>({
    mutationFn: (vivaId) => apiRequest<void>(`/vivas/${encodeURIComponent(vivaId)}/continue`, { method: "POST" }),
    onSuccess: refresh,
  });
}
