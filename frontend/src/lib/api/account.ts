"use client";

import { useMutation } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import type { Me, UpdateMeRequest } from "@/lib/api/types";

/*
 * Account hooks (L13, design section 12). The person is loaded on the server
 * for every page's top bar, so after a change the page calls router.refresh()
 * to draw the new name there; nothing in the browser cache holds it.
 */

/** PATCH /me: display name, password, or email preferences. */
export function useUpdateMe() {
  return useMutation<Me, ApiError, UpdateMeRequest>({
    mutationFn: (body) => apiRequest<Me>("/me", { method: "PATCH", body }),
  });
}
