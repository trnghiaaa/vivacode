"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import type { CourseSummary, CreateCourseRequest, Page } from "@/lib/api/types";

/*
 * Course hooks (design section 12). The course list feeds both Courses (L1)
 * and the course switcher on every staff page, so they share one cache entry.
 */
export const coursesQueryKey = ["courses"] as const;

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
