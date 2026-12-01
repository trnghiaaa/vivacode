/* Runs before every unit and component test (vitest.config.ts). */
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach } from "vitest";

beforeEach(() => {
  // The CSRF cookie a browser holds after its first API call, so a request that
  // changes data goes straight out (lib/api/client.ts). Tests of the first
  // call clear it themselves. Tests in the node environment have no document.
  if (typeof document !== "undefined") document.cookie = "csrf_token=test-csrf-token; path=/";
});

afterEach(() => {
  cleanup();
});
