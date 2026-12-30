"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiRequest, fileForm, type ApiError } from "@/lib/api/client";
import { courseQueryKey, coursesQueryKey } from "@/lib/api/courses";
import { deleteMutationKey } from "@/lib/api/deleted";
import { POLL_MS } from "@/lib/api/jobs";
import type {
  AddTeamRequest,
  AssignmentDetail,
  CourseDetail,
  Job,
  OpenVivasRequest,
  OpenVivasResponse,
  TeamCreated,
  TeamImportPreview,
  TeamImportResult,
  TimingEstimate,
  UpdateAssignmentRequest,
} from "@/lib/api/types";

/*
 * Assignment hooks (L5, design section 12). Changes refresh the assignment
 * and everything under "courses", since the course overview (L2) shows each
 * assignment's progress and the sidebar lists the assignments.
 */
export const assignmentQueryKey = (assignmentId: string) => ["assignments", assignmentId] as const;

const assignmentPath = (assignmentId: string) => `/assignments/${encodeURIComponent(assignmentId)}`;

/**
 * A background job is working on a team: its repo import (Analysed) or its
 * question generation. Other steps in progress (authors being mapped, vivas
 * being taken or reviewed) wait on people, often for days, so they are not
 * polled.
 */
const jobRunning = (a: AssignmentDetail) =>
  a.teams.some((team) => team.steps.analysed === "running" || team.steps.questions_generated === "running");

/**
 * GET /assignments/{id}: details, the team pipeline and the students. While
 * a job is working on a team it is checked again every 2 seconds, so the
 * pipeline moves on by itself.
 */
export function useAssignment(assignmentId: string) {
  return useQuery<AssignmentDetail, ApiError>({
    queryKey: assignmentQueryKey(assignmentId),
    queryFn: ({ signal }) => apiRequest<AssignmentDetail>(assignmentPath(assignmentId), { signal }),
    refetchInterval: (query) => (query.state.data && jobRunning(query.state.data) ? POLL_MS : false),
  });
}

function useRefreshAssignment(assignmentId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: assignmentQueryKey(assignmentId) }),
      queryClient.invalidateQueries({ queryKey: coursesQueryKey }),
    ]);
}

/** POST /assignments/{id}/teams: add one team. */
export function useAddTeam(assignmentId: string) {
  const refresh = useRefreshAssignment(assignmentId);
  return useMutation<TeamCreated, ApiError, AddTeamRequest>({
    mutationFn: (body) => apiRequest<TeamCreated>(`${assignmentPath(assignmentId)}/teams`, { method: "POST", body }),
    onSuccess: refresh,
  });
}

/** POST /assignments/{id}/teams/import with dry_run: read the CSV and say what it would do. Saves nothing. */
export function usePreviewTeamImport(assignmentId: string) {
  return useMutation<TeamImportPreview, ApiError, File>({
    mutationFn: (file) =>
      apiRequest<TeamImportPreview>(`${assignmentPath(assignmentId)}/teams/import`, {
        method: "POST",
        body: fileForm(file, { dry_run: "true" }),
      }),
  });
}

/** POST /assignments/{id}/teams/import: create the teams and place the students. */
export function useImportTeams(assignmentId: string) {
  const refresh = useRefreshAssignment(assignmentId);
  return useMutation<TeamImportResult, ApiError, { file: File; skipInvalid: boolean }>({
    mutationFn: ({ file, skipInvalid }) =>
      apiRequest<TeamImportResult>(`${assignmentPath(assignmentId)}/teams/import`, {
        method: "POST",
        body: fileForm(file, { skip_invalid: String(skipInvalid) }),
      }),
    onSuccess: refresh,
  });
}

/** POST /assignments/{id}/questions/generate: generate the question pools of every team that is ready. */
export function useGenerateQuestions(assignmentId: string) {
  const refresh = useRefreshAssignment(assignmentId);
  return useMutation<Job, ApiError, void>({
    mutationFn: () => apiRequest<Job>(`${assignmentPath(assignmentId)}/questions/generate`, { method: "POST" }),
    onSuccess: refresh,
  });
}

/** POST /assignments/{id}/vivas/open: open the chosen students' vivas and email them. */
export function useOpenVivas(assignmentId: string) {
  const refresh = useRefreshAssignment(assignmentId);
  return useMutation<OpenVivasResponse, ApiError, OpenVivasRequest>({
    mutationFn: (body) =>
      apiRequest<OpenVivasResponse>(`${assignmentPath(assignmentId)}/vivas/open`, { method: "POST", body }),
    onSuccess: refresh,
  });
}

/** POST /jobs/{id}/retry: run a failed import or generation again (up to 3 times). */
export function useRetryJob(assignmentId: string) {
  const refresh = useRefreshAssignment(assignmentId);
  return useMutation<Job, ApiError, string>({
    mutationFn: (jobId) => apiRequest<Job>(`/jobs/${encodeURIComponent(jobId)}/retry`, { method: "POST" }),
    onSuccess: refresh,
  });
}

/** PATCH /assignments/{id}: title, dates and settings (L6). */
export function useUpdateAssignment(assignmentId: string) {
  const refresh = useRefreshAssignment(assignmentId);
  return useMutation<AssignmentDetail, ApiError, UpdateAssignmentRequest>({
    mutationFn: (body) => apiRequest<AssignmentDetail>(assignmentPath(assignmentId), { method: "PATCH", body }),
    onSuccess: refresh,
  });
}

/**
 * DELETE /assignments/{id}: the assignment with its teams, repositories,
 * questions and unstarted vivas (M2). Owner and co-owners; refused once a
 * student has started a viva in it. The course drops it at once, then reloads.
 * The page then leaves with useLeaveDeleted.
 */
export function useDeleteAssignment(assignment: { id: string; courseId: string }) {
  const queryClient = useQueryClient();
  const refresh = useRefreshAssignment(assignment.id);
  return useMutation<void, ApiError, void>({
    mutationKey: deleteMutationKey(assignment.id),
    mutationFn: () => apiRequest<void>(assignmentPath(assignment.id), { method: "DELETE" }),
    onSuccess: () => {
      queryClient.setQueryData<CourseDetail>(
        courseQueryKey(assignment.courseId),
        (course) => course && { ...course, assignments: course.assignments.filter((a) => a.id !== assignment.id) },
      );
      void queryClient.invalidateQueries({ queryKey: coursesQueryKey });
    },
    // It changed while this page was open: a viva has started, or it is gone or no longer theirs.
    onError: (error) => (error.code === "conflict" || error.code === "not_found" ? refresh() : undefined),
  });
}

export type EstimateInput = {
  thinking_seconds: number;
  answer_seconds: number;
  follow_ups_per_question: number;
  follow_ups_per_viva: number;
};

/**
 * GET /assignments/{id}/timing-estimate for the timings being typed (L6
 * live estimate). With no timings (one is out of range) it waits; while a
 * new estimate loads, the last one stays on screen.
 */
export function useTimingEstimate(assignmentId: string, input: EstimateInput | null) {
  return useQuery<TimingEstimate, ApiError>({
    queryKey: [...assignmentQueryKey(assignmentId), "timing-estimate", input],
    queryFn: ({ signal }) => {
      const params = new URLSearchParams(Object.entries(input!).map(([key, value]) => [key, String(value)]));
      return apiRequest<TimingEstimate>(`${assignmentPath(assignmentId)}/timing-estimate?${params}`, { signal });
    },
    enabled: input !== null,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  });
}
