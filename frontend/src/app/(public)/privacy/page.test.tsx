import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import PrivacyPage from "@/app/(public)/privacy/page";
import { renderWithProviders } from "@/test/render";

describe("PrivacyPage", () => {
  it("shows the title and the date the text last changed", () => {
    renderWithProviders(<PrivacyPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Privacy notice" })).toBeInTheDocument();
    expect(screen.getByText("Last updated 1 Jan 2027")).toBeInTheDocument();
  });

  it("links each 'On this page' entry to its section", () => {
    renderWithProviders(<PrivacyPage />);
    const links = within(screen.getByRole("navigation", { name: "On this page" })).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual([
      "What VivaCode collects",
      "Why",
      "Who processes it",
      "Who sees it",
      "How long it is kept",
      "Your choices",
    ]);

    for (const link of links) {
      const id = link.getAttribute("href")!.slice(1);
      const section = document.getElementById(id);
      expect(within(section!).getByRole("heading", { level: 2 })).toHaveTextContent(link.textContent!);
    }
  });

  it("says appeal notes are collected and when they are deleted", () => {
    renderWithProviders(<PrivacyPage />);
    expect(screen.getByRole("region", { name: "What VivaCode collects" })).toHaveTextContent(
      "If you appeal a decision, your note and the reply.",
    );
    expect(screen.getByRole("region", { name: "How long it is kept" })).toHaveTextContent(
      "Audio, transcripts, appeal notes and repository copies are deleted on the course's retention date",
    );
  });

  it("says names and emails never go to an AI service", () => {
    renderWithProviders(<PrivacyPage />);
    expect(screen.getByRole("region", { name: "Who processes it" })).toHaveTextContent(
      "Your name and email are never sent to an AI service.",
    );
  });
});
