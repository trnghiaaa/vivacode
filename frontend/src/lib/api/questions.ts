"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { assignmentQueryKey } from "@/lib/api/assignments";
import { apiRequest, type ApiError } from "@/lib/api/client";
import { coursesQueryKey } from "@/lib/api/courses";
import { POLL_MS } from "@/lib/api/jobs";
import type { Job, NewQuestion, PoolQuestion, QuestionPool } from "@/lib/api/types";

/*
 * Question review hooks (L9, design section 12: Questions). Every change
 * refreshes the pool, and the assignment and courses too: the student list
 * (L9), the pipeline (L5) and course progress (L2) follow approvals.
 */
export const poolQueryKey = (assignmentId: string, studentId: string) =>
  [...assignmentQueryKey(assignmentId), "questions", studentId] as const;

const studentPath = (studentId: string) => `/students/${encodeURIComponent(studentId)}`;
const forAssignment = (assignmentId: string) => `?assignment=${encodeURIComponent(assignmentId)}`;

/** GET /students/{id}/questions?assignment=: checked every 2 seconds while the pool is being generated. */
export function useQuestionPool(assignmentId: string, studentId: string | undefined) {
  const queryClient = useQueryClient();
  const key = poolQueryKey(assignmentId, studentId ?? "");
  return useQuery<QuestionPool, ApiError>({
    queryKey: key,
    queryFn: async ({ signal }) => {
      const before = queryClient.getQueryData<QuestionPool>(key)?.status;
      const pool = await apiRequest<QuestionPool>(`${studentPath(studentId!)}/questions${forAssignment(assignmentId)}`, {
        signal,
      });
      // Generation has finished: the student list and pipeline show the new status too.
      if (before === "generating" && pool.status !== "generating") {
        void queryClient.invalidateQueries({ queryKey: assignmentQueryKey(assignmentId), exact: true });
      }
      return pool;
    },
    enabled: studentId !== undefined,
    refetchInterval: (query) => (query.state.data?.status === "generating" ? POLL_MS : false),
  });
}

/** The assignment (and the pool under it) and courses. */
function useRefresh(assignmentId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: assignmentQueryKey(assignmentId) }),
      queryClient.invalidateQueries({ queryKey: coursesQueryKey }),
    ]);
}

export type QuestionChange = { selected: boolean } | { text: string } | { dropped: true };

/** PATCH /questions/{id}: select, unselect, edit the text (validated again) or drop. */
export function useChangeQuestion(assignmentId: string) {
  const refresh = useRefresh(assignmentId);
  return useMutation<PoolQuestion, ApiError, { id: string; change: QuestionChange }>({
    mutationFn: ({ id, change }) =>
      apiRequest<PoolQuestion>(`/questions/${encodeURIComponent(id)}`, { method: "PATCH", body: change }),
    onSuccess: refresh,
  });
}

/** POST /students/{id}/questions?assignment=: add a question written by hand (S8), once it passes the validator. */
export function useAddQuestion(assignmentId: string, studentId: string) {
  const refresh = useRefresh(assignmentId);
  return useMutation<PoolQuestion, ApiError, NewQuestion>({
    mutationFn: (body) =>
      apiRequest<PoolQuestion>(`${studentPath(studentId)}/questions${forAssignment(assignmentId)}`, { method: "POST", body }),
    onSuccess: refresh,
  });
}

/** POST /questions/{id}/regenerate: replace one question with a new one of the same type. */
export function useRegenerateQuestion(assignmentId: string) {
  const refresh = useRefresh(assignmentId);
  return useMutation<PoolQuestion, ApiError, string>({
    mutationFn: (id) => apiRequest<PoolQuestion>(`/questions/${encodeURIComponent(id)}/regenerate`, { method: "POST" }),
    onSuccess: refresh,
  });
}

/** POST /students/{id}/questions/selection: auto-select 8 that fit the mix, or approve the selection. */
export function useSelection(assignmentId: string, studentId: string) {
  const refresh = useRefresh(assignmentId);
  return useMutation<QuestionPool, ApiError, "auto" | "approve">({
    mutationFn: (action) =>
      apiRequest<QuestionPool>(`${studentPath(studentId)}/questions/selection${forAssignment(assignmentId)}`, {
        method: "POST",
        body: { action },
      }),
    onSuccess: refresh,
  });
}

/** PUT /students/{id}/accommodation?assignment=: approve a shorter viva of the selected questions (M5). */
export function useApproveShorterViva(assignmentId: string, studentId: string) {
  const refresh = useRefresh(assignmentId);
  return useMutation<void, ApiError, number>({
    mutationFn: (questions) =>
      apiRequest<void>(`${studentPath(studentId)}/accommodation${forAssignment(assignmentId)}`, {
        method: "PUT",
        body: { short_viva_questions: questions },
      }),
    onSuccess: refresh,
  });
}

/** POST /students/{id}/questions/regenerate?assignment=: generate the whole pool again; starts a job. */
export function useRegeneratePool(assignmentId: string, studentId: string) {
  const refresh = useRefresh(assignmentId);
  return useMutation<Job, ApiError, void>({
    mutationFn: () =>
      apiRequest<Job>(`${studentPath(studentId)}/questions/regenerate${forAssignment(assignmentId)}`, { method: "POST" }),
    onSuccess: refresh,
  });
}
