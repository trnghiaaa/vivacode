import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/*
 * axe accessibility check for the page as it is now (design section 14:
 * WCAG 2.1 AA contrast and labels; engineering guide 7.2). Call it in each
 * page's own test once the page has loaded, and again for each state worth
 * checking (an error, a second step). The full axe report is attached to the
 * test, so a failure can be read in the Playwright report.
 */
const WCAG_21_AA = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

/*
 * Problems already logged in docs/bug.md and waiting for a fix: they are left
 * out so the tests stay green, while any new problem still fails. Remove an
 * entry in the pull request that fixes it.
 */
const KNOWN_ISSUES: { rule: string; target: string; bug: string }[] = [
  { rule: "aria-required-children", target: 'div[role="list"]', bug: "The question pool's list has headings inside it" },
  {
    rule: "label-content-name-mismatch",
    target: ".h-control-md.px-4\\.5.hover\\:bg-sunken:nth-child(3)",
    bug: "Next to approve has a different spoken name",
  },
  { rule: "scrollable-region-focusable", target: ".overflow-auto", bug: "Long code can't be scrolled with the keyboard" },
];

function isKnown(rule: string, target: string): boolean {
  return KNOWN_ISSUES.some((issue) => issue.rule === rule && issue.target === target);
}

export async function expectNoAxeViolations(page: Page, state: string): Promise<void> {
  const results = await new AxeBuilder({ page })
    .withTags(WCAG_21_AA)
    // Next.js's dev-only overlay and route announcer are not our pages.
    .exclude("nextjs-portal")
    .analyze();

  await test.info().attach(`axe: ${state}`, {
    body: JSON.stringify(results.violations, null, 2),
    contentType: "application/json",
  });

  const problems = results.violations.flatMap((violation) => {
    const targets = violation.nodes
      .map((node) => node.target.join(" "))
      .filter((target) => !isKnown(violation.id, target));
    return targets.length > 0 ? [`${violation.id} (${violation.impact}): ${violation.help}; ${targets.join(", ")}`] : [];
  });
  expect(problems, `axe found problems on ${state}`).toEqual([]);
}
