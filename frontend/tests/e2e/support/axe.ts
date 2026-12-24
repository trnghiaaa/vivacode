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
  { rule: "definition-list", target: "dl", bug: "The viva summary's list has score bars inside it" },
  ...[
    'section[aria-label="Transcript"] > .pb-1\\.5.border-b.items-baseline > .gap-3.ml-auto.text-13 > .disabled\\:no-underline.h-auto.px-0:nth-child(2)',
    'button[aria-label="Put Code back on the shelf"]',
    'section[aria-label="AI scores"] > .pb-1\\.5.border-b.items-baseline > .gap-3.ml-auto.text-13 > .disabled\\:no-underline.h-auto.px-0:nth-child(2)',
  ].map((target) => ({ rule: "label-content-name-mismatch", target, bug: "Remove on the review desk has a different spoken name" })),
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
