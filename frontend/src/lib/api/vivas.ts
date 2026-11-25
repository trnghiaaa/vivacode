"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiRequest, fileForm, type ApiError } from "@/lib/api/client";
import type { MicCheckResult, MyViva, StudentViva, VivaSurvey } from "@/lib/api/types";

/* The student's viva hooks (ST1 to ST5, design section 12, Viva student). */
export const myVivasQueryKey = ["me", "vivas"] as const;
export const vivaQueryKey = (vivaId: string) => ["vivas", vivaId] as const;

const vivaPath = (vivaId: string) => `/vivas/${encodeURIComponent(vivaId)}`;

/** GET /me/vivas: each assignment's viva, its window, status and timings (ST1). */
export function useMyVivas() {
  return useQuery<MyViva[], ApiError>({
    queryKey: myVivasQueryKey,
    queryFn: ({ signal }) => apiRequest<MyViva[]>("/me/vivas", { signal }),
  });
}

/** GET /vivas/{id}: the student's own viva and its state. */
export function useStudentViva(vivaId: string) {
  return useQuery<StudentViva, ApiError>({
    queryKey: vivaQueryKey(vivaId),
    queryFn: ({ signal }) => apiRequest<StudentViva>(vivaPath(vivaId), { signal }),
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

/** POST /vivas/{id}/consent: record consent to the version of the text shown (M9). */
export function useGiveConsent(vivaId: string) {
  const refresh = useRefreshViva(vivaId);
  return useMutation<StudentViva, ApiError, { consent_version: string }>({
    mutationFn: (body) => apiRequest<StudentViva>(`${vivaPath(vivaId)}/consent`, { method: "POST", body }),
    onSuccess: refresh,
  });
}

/** POST /vivas/{id}/decline-consent: the student does not consent; the lecturer is told. */
export function useDeclineConsent(vivaId: string) {
  const refresh = useRefreshViva(vivaId);
  return useMutation<StudentViva, ApiError, void>({
    mutationFn: () => apiRequest<StudentViva>(`${vivaPath(vivaId)}/decline-consent`, { method: "POST" }),
    onSuccess: refresh,
  });
}

/** POST /vivas/{id}/mic-check: upload a test clip; answers with its transcript (M9). */
export function useMicCheck(vivaId: string) {
  const queryClient = useQueryClient();
  return useMutation<MicCheckResult, ApiError, Blob>({
    mutationFn: (clip) => {
      const type = clip.type || "audio/webm";
      const file = new File([clip], `mic-check.${type.includes("mp4") ? "m4a" : "webm"}`, { type });
      return apiRequest<MicCheckResult>(`${vivaPath(vivaId)}/mic-check`, { method: "POST", body: fileForm(file) });
    },
    // Each try counts, so the viva's tries left change.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: vivaQueryKey(vivaId) }),
  });
}

/** POST /vivas/{id}/mic-check/confirm: the student says the transcript looks right; the viva can start. */
export function useConfirmMicCheck(vivaId: string) {
  const refresh = useRefreshViva(vivaId);
  return useMutation<StudentViva, ApiError, string>({
    mutationFn: (clipId) =>
      apiRequest<StudentViva>(`${vivaPath(vivaId)}/mic-check/confirm`, { method: "POST", body: { clip_id: clipId } }),
    onSuccess: refresh,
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
