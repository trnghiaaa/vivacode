"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import type { MyViva, StudentViva } from "@/lib/api/types";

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
