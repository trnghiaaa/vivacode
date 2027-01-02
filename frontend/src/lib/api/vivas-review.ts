"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { assignmentQueryKey } from "@/lib/api/assignments";
import { apiDownload, apiRequest, type ApiError } from "@/lib/api/client";
import { coursesQueryKey } from "@/lib/api/courses";
import type { Criterion, ResetRequest, ResetResult, ReviewAppeal, VivaDecision, VivaList, VivaReview, VivaRowStatus } from "@/lib/api/types";
import { saveFile } from "@/lib/save-file";

/*
 * Viva review hooks for staff (L10, L11; design section 12: Review). The list
 * is under the assignment, so a change refreshes the assignment too.
 */
export const vivaListQueryKey = (assignmentId: string) => [...assignmentQueryKey(assignmentId), "vivas"] as const;

/** While a viva can still start or change, the list and its live counts are checked every 10 seconds. */
const LIVE_MS = 10_000;

const FINISHED = new Set<VivaRowStatus>(["submitted", "reviewed", "expired", "cancelled"]);

/** A list opened before anyone starts is live too: someone can start at any moment. */
export const isLive = (list: VivaList) => list.items.some((row) => !FINISHED.has(row.status));

/** GET /assignments/{id}/vivas: every student's viva, and how many are running, waiting or paused. */
export function useVivaList(assignmentId: string) {
  return useQuery<VivaList, ApiError>({
    queryKey: vivaListQueryKey(assignmentId),
    queryFn: ({ signal }) =>
      apiRequest<VivaList>(`/assignments/${encodeURIComponent(assignmentId)}/vivas`, { signal }),
    refetchInterval: (query) => {
      const list = query.state.data;
      return list && isLive(list) ? LIVE_MS : false;
    },
  });
}

/**
 * GET /assignments/{id}/export.csv: save the whole class's vivas as a CSV file (S7).
 * Returns only the file's name, so the names and scores in it are not kept in memory.
 */
export function useExportVivas(assignmentId: string) {
  return useMutation<string, ApiError, void>({
    mutationFn: async () => {
      const file = await apiDownload(`/assignments/${encodeURIComponent(assignmentId)}/export.csv`, "text/csv");
      saveFile(file);
      return file.name;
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

/**
 * POST /vivas/{id}/reset: close this attempt and open a new one (M20). When a
 * colleague changed the viva first (conflict), the list and the review reload too.
 */
export function useResetViva(assignmentId: string) {
  const queryClient = useQueryClient();
  const refreshAssignment = useRefresh(assignmentId);
  const refresh = (vivaId: string) =>
    Promise.all([refreshAssignment(), queryClient.invalidateQueries({ queryKey: reviewQueryKey(vivaId) })]);
  return useMutation<ResetResult, ApiError, { vivaId: string; body: ResetRequest }>({
    mutationFn: ({ vivaId, body }) =>
      apiRequest<ResetResult>(`/vivas/${encodeURIComponent(vivaId)}/reset`, { method: "POST", body }),
    onSuccess: (_result, { vivaId }) => refresh(vivaId),
    onError: async (error, { vivaId }) => {
      if (error.code === "conflict") await refresh(vivaId);
    },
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

export const reviewQueryKey = (vivaId: string) => ["vivas", vivaId, "review"] as const;

/** GET /vivas/{id}/review: transcript, audio links, code, scores, flags and the decision (L11). */
export function useVivaReview(vivaId: string) {
  return useQuery<VivaReview, ApiError>({
    queryKey: reviewQueryKey(vivaId),
    queryFn: ({ signal }) => apiRequest<VivaReview>(`/vivas/${encodeURIComponent(vivaId)}/review`, { signal }),
  });
}

/** After a change on the review page: the review, and the list and assignment it belongs to. */
function useRefreshReview(vivaId: string, assignmentId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: reviewQueryKey(vivaId) }),
      queryClient.invalidateQueries({ queryKey: assignmentQueryKey(assignmentId) }),
    ]);
}

/**
 * POST /vivas/{id}/scores: override one score with a required note, sending the
 * score it was based on; the AI's score stays in the audit log. When someone
 * else changed it first (conflict), the review reloads to show their score.
 */
export function useOverrideScore(vivaId: string, assignmentId: string) {
  const refresh = useRefreshReview(vivaId, assignmentId);
  return useMutation<
    void,
    ApiError,
    { question: number; criterion: Criterion; score: number; note: string; based_on_id: string }
  >({
    mutationFn: (body) => apiRequest<void>(`/vivas/${encodeURIComponent(vivaId)}/scores`, { method: "POST", body }),
    onSuccess: refresh,
    onError: async (error) => {
      if (error.code === "conflict") await refresh();
    },
  });
}

/**
 * POST /appeals/{id}/reply: the one reply to the student's appeal (S19). When a
 * colleague replied first (conflict), the review reloads to show their reply.
 */
export function useReplyToAppeal(vivaId: string, assignmentId: string) {
  const refresh = useRefreshReview(vivaId, assignmentId);
  return useMutation<ReviewAppeal, ApiError, { appealId: string; reply: string }>({
    mutationFn: ({ appealId, reply }) =>
      apiRequest<ReviewAppeal>(`/appeals/${encodeURIComponent(appealId)}/reply`, { method: "POST", body: { reply } }),
    onSuccess: refresh,
    onError: async (error) => {
      if (error.code === "conflict") await refresh();
    },
  });
}

/** PATCH /turns/{id}: mark a transcript "not accurate", or clear the mark. */
export function useMarkTranscript(vivaId: string, assignmentId: string) {
  const refresh = useRefreshReview(vivaId, assignmentId);
  return useMutation<void, ApiError, { turnId: string; notAccurate: boolean }>({
    mutationFn: ({ turnId, notAccurate }) =>
      apiRequest<void>(`/turns/${encodeURIComponent(turnId)}`, { method: "PATCH", body: { not_accurate: notAccurate } }),
    onSuccess: refresh,
  });
}

/** PATCH /flags/{id}: mark a viva flag "not useful", or clear the mark. A marked flag no longer counts. */
export function useMarkFlag(vivaId: string, assignmentId: string) {
  const refresh = useRefreshReview(vivaId, assignmentId);
  return useMutation<void, ApiError, { flagId: string; notUseful: boolean }>({
    mutationFn: ({ flagId, notUseful }) =>
      apiRequest<void>(`/flags/${encodeURIComponent(flagId)}`, { method: "PATCH", body: { not_useful: notUseful } }),
    onSuccess: refresh,
  });
}

/** POST /vivas/{id}/decision: record or change the decision, sending the version it was based on. */
export function useSaveDecision(vivaId: string, assignmentId: string) {
  const refresh = useRefreshReview(vivaId, assignmentId);
  return useMutation<void, ApiError, { decision: VivaDecision; note: string; version: number }>({
    mutationFn: (body) => apiRequest<void>(`/vivas/${encodeURIComponent(vivaId)}/decision`, { method: "POST", body }),
    onSuccess: refresh,
  });
}
