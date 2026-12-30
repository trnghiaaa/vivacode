"use client";

import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import { courseQueryKey, coursesQueryKey } from "@/lib/api/courses";
import { COURSE_WORK_KEYS, deleteMutationKey } from "@/lib/api/deleted";
import type {
  AuditLogPage,
  AuditType,
  CourseDetail,
  CourseList,
  TransferOwnershipRequest,
  UpdateCourseRequest,
} from "@/lib/api/types";

/*
 * Course settings hooks (L4, design section 12). Lecturers only (M1); the
 * owner alone can transfer ownership, delete all course data and delete the
 * course.
 */

const coursePath = (courseId: string) => `/courses/${encodeURIComponent(courseId)}`;

/** Refreshes this course (header, people, audit log) and the course list. */
function useRefreshCourse(courseId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: courseQueryKey(courseId) }),
      queryClient.invalidateQueries({ queryKey: coursesQueryKey, exact: true }),
    ]);
}

/**
 * After a delete, drops every page read before it from the cache (assignments,
 * teams, vivas and their jobs), then refreshes the course. Dropped, not only
 * marked old: a page opened next must not show deleted answers while it
 * reloads. The keys hold no course id, so other courses' pages load again too.
 */
function useForgetDeletedData(courseId: string) {
  const queryClient = useQueryClient();
  const refresh = useRefreshCourse(courseId);
  return () => {
    for (const area of COURSE_WORK_KEYS) queryClient.removeQueries({ queryKey: [area] });
    return refresh();
  };
}

/**
 * Refusals that mean the course changed while this page was open: the person,
 * the co-owner or the student chosen is no longer in it, or no longer has that
 * role, or the retention date was moved later. Reloading the course shows how it
 * stands now.
 */
const STALE_CODES = new Set<ApiError["code"]>(["not_found", "conflict"]);

function useRefreshWhenStale(courseId: string) {
  const refresh = useRefreshCourse(courseId);
  return (error: ApiError) =>
    STALE_CODES.has(error.code) || error.fields.user_id || error.fields.retention_until ? refresh() : undefined;
}

/** PATCH /courses/{id}: name, code, term, data mode and retention date. */
export function useUpdateCourse(courseId: string) {
  const refresh = useRefreshCourse(courseId);
  const refreshWhenStale = useRefreshWhenStale(courseId);
  return useMutation<CourseDetail, ApiError, UpdateCourseRequest>({
    mutationFn: (body) => apiRequest<CourseDetail>(coursePath(courseId), { method: "PATCH", body }),
    onSuccess: refresh,
    onError: refreshWhenStale,
  });
}

/** POST /courses/{id}/transfer-ownership: make a co-owner the owner. */
export function useTransferOwnership(courseId: string) {
  const refresh = useRefreshCourse(courseId);
  const refreshWhenStale = useRefreshWhenStale(courseId);
  return useMutation<void, ApiError, TransferOwnershipRequest>({
    mutationFn: (body) => apiRequest<void>(`${coursePath(courseId)}/transfer-ownership`, { method: "POST", body }),
    onSuccess: refresh,
    onError: refreshWhenStale,
  });
}

/** DELETE /courses/{id}/students/{studentId}/data: one student's recordings, transcripts and scores. */
export function useDeleteStudentData(courseId: string) {
  const forget = useForgetDeletedData(courseId);
  const refreshWhenStale = useRefreshWhenStale(courseId);
  return useMutation<void, ApiError, string>({
    mutationFn: (studentId) =>
      apiRequest<void>(`${coursePath(courseId)}/students/${encodeURIComponent(studentId)}/data`, { method: "DELETE" }),
    onSuccess: forget,
    onError: refreshWhenStale,
  });
}

/** DELETE /courses/{id}/data: every recording, transcript and repository copy, now. Owner only. */
export function useDeleteCourseData(courseId: string) {
  const forget = useForgetDeletedData(courseId);
  const refreshWhenStale = useRefreshWhenStale(courseId);
  return useMutation<void, ApiError, void>({
    mutationFn: () => apiRequest<void>(`${coursePath(courseId)}/data`, { method: "DELETE" }),
    onSuccess: forget,
    onError: refreshWhenStale,
  });
}

/**
 * DELETE /courses/{id}: the course and everything in it (M2). Owner only;
 * refused once a student has started a viva in it. The course list drops it at
 * once, then reloads. The page then leaves with useLeaveDeleted.
 */
export function useDeleteCourse(courseId: string) {
  const queryClient = useQueryClient();
  const refreshWhenStale = useRefreshWhenStale(courseId);
  return useMutation<void, ApiError, void>({
    mutationKey: deleteMutationKey(courseId),
    mutationFn: () => apiRequest<void>(coursePath(courseId), { method: "DELETE" }),
    onSuccess: () => {
      queryClient.setQueryData<CourseList>(coursesQueryKey, (list) => {
        const items = list?.items.filter((course) => course.id !== courseId);
        return list && items && { ...list, items, total: list.total - (list.items.length - items.length) };
      });
      void queryClient.invalidateQueries({ queryKey: coursesQueryKey, exact: true });
    },
    onError: refreshWhenStale,
  });
}

export type AuditFilters = { actor: string | null; type: AuditType | null };

export const AUDIT_PAGE_SIZE = 25;

/**
 * GET /courses/{id}/audit-log, newest first (M18). Filtered by the API; each
 * "Show more" loads the next page. It sits under the course's key, so any
 * change made on this page refreshes it.
 */
export function useAuditLog(courseId: string, filters: AuditFilters) {
  return useInfiniteQuery<AuditLogPage, ApiError>({
    queryKey: [...courseQueryKey(courseId), "audit-log", filters],
    initialPageParam: 1,
    queryFn: ({ pageParam, signal }) => {
      const params = new URLSearchParams({ page: String(pageParam), page_size: String(AUDIT_PAGE_SIZE) });
      if (filters.actor) params.set("actor", filters.actor);
      if (filters.type) params.set("type", filters.type);
      return apiRequest<AuditLogPage>(`${coursePath(courseId)}/audit-log?${params}`, { signal });
    },
    getNextPageParam: (last) => (last.page * last.page_size < last.total ? last.page + 1 : undefined),
  });
}
