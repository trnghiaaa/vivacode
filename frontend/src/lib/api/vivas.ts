"use client";

import { useQuery } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import type { MyViva } from "@/lib/api/types";

/* The student's viva hooks (ST1 to ST5, design section 12, Viva student). */
export const myVivasQueryKey = ["me", "vivas"] as const;

/** GET /me/vivas: each assignment's viva, its window, status and timings (ST1). */
export function useMyVivas() {
  return useQuery<MyViva[], ApiError>({
    queryKey: myVivasQueryKey,
    queryFn: ({ signal }) => apiRequest<MyViva[]>("/me/vivas", { signal }),
  });
}
