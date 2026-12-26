import { useMutation, onlineManager } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { Providers } from "@/app/providers";
import { ApiError } from "@/lib/api/client";

function Save() {
  const save = useMutation<void, ApiError, void>({
    mutationFn: () => Promise.reject(new ApiError({ code: "network_error", status: 0 })),
  });
  return (
    <button type="button" onClick={() => save.mutate()}>
      {save.isPending ? "Saving" : (save.error?.code ?? "Save")}
    </button>
  );
}

describe("Providers", () => {
  afterEach(() => onlineManager.setOnline(true));

  it("fails a change at once without a connection, instead of sending it later", async () => {
    render(
      <Providers>
        <Save />
      </Providers>,
    );
    onlineManager.setOnline(false);
    await userEvent.setup().click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("button", { name: "network_error" })).toBeInTheDocument();
  });
});
