"use client";

import { useQuery } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import type { AiUsage } from "@/lib/api/types";

/* AI usage (L12, S9; design section 12: Admin). Lecturers only: anyone else gets not_found. */
export const aiUsageQueryKey = ["ai-usage"] as const;

/** Asked again when a page opens, at most once a minute. */
const FRESH_MS = 60_000;

/**
 * GET /admin/llm-usage: the AI usage page and the warning strip on every
 * lecturer page share one answer. It is never polled: each API call renews
 * the sign-in, so a page left open would never sign out.
 */
export function useAiUsage() {
  return useQuery<AiUsage, ApiError>({
    queryKey: aiUsageQueryKey,
    queryFn: ({ signal }) => apiRequest<AiUsage>("/admin/llm-usage", { signal }),
    staleTime: FRESH_MS,
  });
}
