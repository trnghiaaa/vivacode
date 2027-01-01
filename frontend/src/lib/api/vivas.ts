"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiRequest, fileForm, type ApiError } from "@/lib/api/client";
import type {
  ConsentRequest,
  MicCheckConfirmOut,
  MicCheckOut,
  MyViva,
  StudentViva,
  VivaConsentOut,
  VivaResult,
  VivaSurvey,
} from "@/lib/api/types";

/* The student's viva hooks (ST1 to ST5, design section 12, Viva student). */
export const myVivasQueryKey = ["me", "vivas"] as const;
export const vivaQueryKey = (vivaId: string) => ["vivas", vivaId] as const;

const vivaPath = (vivaId: string) => `/vivas/${encodeURIComponent(vivaId)}`;

/**
 * GET /me/vivas: each assignment's viva, its window, status and timings (ST1).
 * Loaded again when the student comes back to the tab: a lecturer may have
 * opened, reset or deleted a viva since.
 */
export function useMyVivas() {
  return useQuery<MyViva[], ApiError>({
    queryKey: myVivasQueryKey,
    queryFn: ({ signal }) => apiRequest<MyViva[]>("/me/vivas", { signal }),
    refetchOnWindowFocus: "always",
  });
}

export const vivaResultQueryKey = (vivaId: string) => [...myVivasQueryKey, vivaId, "result"] as const;

/**
 * GET /vivas/{id}/result: the decision, and the appeal with its reply (ST1, S19).
 * Loaded again when the student comes back to the tab: a reply sends no email.
 */
export function useVivaResult(vivaId: string) {
  return useQuery<VivaResult, ApiError>({
    queryKey: vivaResultQueryKey(vivaId),
    queryFn: ({ signal }) => apiRequest<VivaResult>(`${vivaPath(vivaId)}/result`, { signal }),
    refetchOnWindowFocus: "always",
  });
}

/**
 * POST /vivas/{id}/appeal: the one note about the decision; answers with the
 * result. When it is refused (conflict), the result reloads: another tab may
 * have sent one first.
 */
export function useSendAppeal(vivaId: string) {
  const queryClient = useQueryClient();
  const queryKey = vivaResultQueryKey(vivaId);
  return useMutation<VivaResult, ApiError, string>({
    mutationFn: (text) => apiRequest<VivaResult>(`${vivaPath(vivaId)}/appeal`, { method: "POST", body: { text } }),
    onSuccess: async (result) => {
      // A load already under way could bring the result back without the appeal.
      await queryClient.cancelQueries({ queryKey });
      queryClient.setQueryData(queryKey, result);
    },
    onError: async (error) => {
      if (error.code === "conflict") await queryClient.invalidateQueries({ queryKey });
    },
  });
}

/** While a viva is paused, how often the page checks whether the lecturer has continued it. */
export const PAUSED_POLL_MS = 5_000;

/**
 * GET /vivas/{id}: the student's own viva and its state (ST2 to ST5). A paused
 * viva is checked again by itself: once it is continued its clock runs, so the
 * student should not have to reload to find out. It stops once the viva is
 * gone (its data was deleted, L4).
 */
export function useStudentViva(vivaId: string) {
  return useQuery<StudentViva, ApiError>({
    queryKey: vivaQueryKey(vivaId),
    queryFn: ({ signal }) => apiRequest<StudentViva>(vivaPath(vivaId), { signal }),
    refetchInterval: (query) =>
      query.state.data?.state === "paused" && query.state.error?.code !== "not_found" ? PAUSED_POLL_MS : false,
  });
}

/** Saving a step changes the viva and Student home. */
function useRefreshViva(vivaId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: vivaQueryKey(vivaId) }),
      queryClient.invalidateQueries({ queryKey: myVivasQueryKey }),
    ]);
}

/*
 * Refusals that mean the viva moved on without this page: another tab
 * consented or confirmed, the window closed, the consent text changed, the
 * lecturer reset it. Reloading the viva lets the step frame show where it
 * really stands; the page still shows the server's reason.
 */
const STALE_CODES = new Set<ApiError["code"]>(["conflict", "viva_window_closed", "not_found"]);

function useRefreshWhenStale(vivaId: string) {
  const refresh = useRefreshViva(vivaId);
  return (error: ApiError) => {
    if (STALE_CODES.has(error.code)) void refresh();
  };
}

/** POST /vivas/{id}/consent: record consent to the version of the text shown (M9). */
export function useGiveConsent(vivaId: string) {
  const refresh = useRefreshViva(vivaId);
  const refreshWhenStale = useRefreshWhenStale(vivaId);
  return useMutation<VivaConsentOut, ApiError, ConsentRequest>({
    mutationFn: (body) => apiRequest<VivaConsentOut>(`${vivaPath(vivaId)}/consent`, { method: "POST", body }),
    onSuccess: refresh,
    onError: refreshWhenStale,
  });
}

/** POST /vivas/{id}/decline-consent: the student does not consent; the lecturer is told. */
export function useDeclineConsent(vivaId: string) {
  const refresh = useRefreshViva(vivaId);
  const refreshWhenStale = useRefreshWhenStale(vivaId);
  return useMutation<VivaConsentOut, ApiError, void>({
    mutationFn: () => apiRequest<VivaConsentOut>(`${vivaPath(vivaId)}/decline-consent`, { method: "POST" }),
    onSuccess: refresh,
    onError: refreshWhenStale,
  });
}

/**
 * POST /vivas/{id}/mic-check: upload a test clip; answers with its transcript
 * and the tries left (M9). The clip itself is never stored. A try that fails
 * (ai_unavailable, a clip too large or unreadable) is not counted.
 */
export function useMicCheck(vivaId: string) {
  const queryClient = useQueryClient();
  const refreshWhenStale = useRefreshWhenStale(vivaId);
  return useMutation<MicCheckOut, ApiError, Blob>({
    mutationFn: (clip) => {
      const type = clip.type || "audio/webm";
      const file = new File([clip], `mic-check.${type.includes("mp4") ? "m4a" : "webm"}`, { type });
      return apiRequest<MicCheckOut>(`${vivaPath(vivaId)}/mic-check`, { method: "POST", body: fileForm(file) });
    },
    // Each try counts, so the viva's tries left and last transcript change.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: vivaQueryKey(vivaId) }),
    onError: refreshWhenStale,
  });
}

/**
 * POST /vivas/{id}/mic-check/confirm, with no body: the student says the
 * latest transcript looks right; the viva can start.
 */
export function useConfirmMicCheck(vivaId: string) {
  const refresh = useRefreshViva(vivaId);
  const refreshWhenStale = useRefreshWhenStale(vivaId);
  return useMutation<MicCheckConfirmOut, ApiError, void>({
    mutationFn: () => apiRequest<MicCheckConfirmOut>(`${vivaPath(vivaId)}/mic-check/confirm`, { method: "POST" }),
    onSuccess: refresh,
    onError: refreshWhenStale,
  });
}

/** POST /vivas/{id}/survey: the optional fairness survey after the viva, sent once. */
export function useSendSurvey(vivaId: string) {
  const queryClient = useQueryClient();
  return useMutation<void, ApiError, VivaSurvey>({
    mutationFn: (body) => apiRequest<void>(`${vivaPath(vivaId)}/survey`, { method: "POST", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: vivaQueryKey(vivaId) }),
  });
}
