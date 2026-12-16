import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/*
 * tailwind-merge needs to know our custom tokens, otherwise it cannot tell
 * which classes replace which:
 * - the type scale (text-13, text-32 …): without it, `text-13` and `text-ink`
 *   count as the same group and one is dropped;
 * - the named spacing (h-control, w-sidebar …): without it, `h-control` and
 *   `h-auto` both stay, and the link Button keeps the 44px control height.
 */
const SPACING = [
  "control",
  "control-xl",
  "control-lg",
  "control-md",
  "control-sm",
  "control-xs",
  "topbar",
  "topbar-student",
  "sidebar",
  "logo",
];

const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      spacing: SPACING,
    },
    classGroups: {
      "font-size": [
        { text: ["10", "11", "12", "13", "14", "15", "16", "17", "18", "20", "22", "24", "26", "28", "30", "32", "40", "48"] },
      ],
    },
  },
});

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
