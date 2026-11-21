"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import type {
  AssignmentSummary,
  CourseDetail,
  CourseSummary,
  CreateAssignmentRequest,
  CreateCourseRequest,
  Page,
} from "@/lib/api/types";

/*
 * Course hooks (design section 12). The course list feeds both Courses (L1)
 * and the course switcher on every staff page, so they share one cache entry.
 * A course's details feed both its overview (L2) and the sidebar's list of
 * its assignments, in the same way.
 */
export const coursesQueryKey = ["courses"] as const;

export const courseQueryKey = (courseId: string) => ["courses", courseId] as const;

/** Courses are few per person; one page of the maximum size holds them all. */
const COURSES_PATH = "/courses?page_size=100";

/** GET /courses: the signed-in person's courses with their counts (L1). */
export function useCourses() {
  return useQuery<Page<CourseSummary>, ApiError>({
    queryKey: coursesQueryKey,
    queryFn: ({ signal }) => apiRequest<Page<CourseSummary>>(COURSES_PATH, { signal }),
  });
}

/** POST /courses: create a course; the creator becomes its owner. Refreshes the course list. */
export function useCreateCourse() {
  const queryClient = useQueryClient();
  return useMutation<CourseSummary, ApiError, CreateCourseRequest>({
    mutationFn: (body) => apiRequest<CourseSummary>("/courses", { method: "POST", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: coursesQueryKey }),
  });
}

/**
 * GET /courses/{id}: the course, its staff and its assignments with progress
 * (L2). With no id yet (an assignment page that is still loading its
 * assignment), it waits.
 */
export function useCourse(courseId: string | undefined) {
  return useQuery<CourseDetail, ApiError>({
    queryKey: courseQueryKey(courseId ?? ""),
    queryFn: ({ signal }) => apiRequest<CourseDetail>(`/courses/${encodeURIComponent(courseId!)}`, { signal }),
    enabled: courseId !== undefined,
  });
}

/**
 * POST /courses/{id}/assignments. Refreshes everything under "courses": this
 * course (its table and the sidebar) and the list (its assignment count).
 */
export function useCreateAssignment(courseId: string) {
  const queryClient = useQueryClient();
  return useMutation<AssignmentSummary, ApiError, CreateAssignmentRequest>({
    mutationFn: (body) =>
      apiRequest<AssignmentSummary>(`/courses/${encodeURIComponent(courseId)}/assignments`, { method: "POST", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: coursesQueryKey }),
  });
}
