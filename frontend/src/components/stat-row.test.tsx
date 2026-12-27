import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { StatRow } from "@/components/stat-row";
import { renderWithProviders } from "@/test/render";

describe("StatRow", () => {
  it("keeps the note and the extra content inside the description list's rules", () => {
    renderWithProviders(
      <StatRow
        label="Viva"
        stats={[
          { label: "Expected length", value: 17, unit: "minutes", note: "Up to 27 minutes", extra: <span>Extra</span> },
          { label: "Students", value: 24 },
        ]}
      />,
    );
    const list = screen.getByLabelText("Viva");
    expect(list).toHaveTextContent("Expected length17minutesUp to 27 minutesExtra");
    // A description list's groups may hold only dt and dd (axe: definition-list).
    expect(list.querySelectorAll(":scope > div > :not(dt):not(dd)")).toHaveLength(0);
    expect(list.querySelectorAll("dd")).toHaveLength(4);
  });
});
