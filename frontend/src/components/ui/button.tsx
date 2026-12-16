import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { Slot } from "radix-ui";

import { cn } from "@/lib/utils";

/*
 * Buttons as drawn: flat, 2px corners, no shadow.
 * - primary:   ink fill, white text, 600. One per area, for the main action.
 * - secondary: white fill, strong line border, 500 ("Add team", "Export CSV").
 * - link:      underlined text ("Cancel", "Override", "Retry", "Reset").
 * A disabled primary turns into the pale disabled fill (consent Continue,
 * "Approve 8 questions"); a disabled secondary fades to half opacity.
 */
const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-control [&_svg]:pointer-events-none [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        primary:
          "border border-ink bg-ink font-semibold text-surface hover:border-ink-soft hover:bg-ink-soft disabled:cursor-not-allowed disabled:border-disabled-line disabled:bg-disabled disabled:text-ink-muted",
        secondary:
          "border border-line-strong bg-surface font-medium text-ink hover:bg-sunken disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:bg-surface",
        link: "link-button h-auto px-0 disabled:cursor-not-allowed disabled:text-ink-muted disabled:no-underline",
      },
      size: {
        /* 44px: every form and page action */
        default: "h-control px-4.5",
        /* 40px: a confirm button inside a row ("Looks right", "Approve 8 questions") */
        md: "h-control-md px-4.5",
        /* 36px: viva top bar, review decision bar, previous / next */
        sm: "h-control-sm px-3",
        /* 30px: staff top bar menus, timeline previous / next */
        xs: "h-control-xs px-2.5",
        /* 56px: Start viva */
        lg: "h-control-lg px-8 text-18",
        /* 60px: Done, Start answering now */
        xl: "h-control-xl px-4.5 text-20",
      },
    },
    compoundVariants: [
      /* Small secondary buttons in bars use regular weight, as drawn. */
      { variant: "secondary", size: ["sm", "xs"], className: "font-normal" },
      /* A link button never takes a control height or padding. */
      { variant: "link", size: ["default", "md", "sm", "xs", "lg", "xl"], className: "h-auto px-0" },
    ],
    defaultVariants: {
      variant: "primary",
      size: "default",
    },
  },
);

type ButtonProps = React.ComponentProps<"button"> &
  VariantProps<typeof buttonVariants> & {
    asChild?: boolean;
  };

function Button({ className, variant, size, asChild = false, type = "button", ...props }: ButtonProps) {
  const Comp = asChild ? Slot.Root : "button";

  return (
    <Comp
      data-slot="button"
      data-variant={variant ?? "primary"}
      className={cn(buttonVariants({ variant, size }), className)}
      {...(asChild ? {} : { type })}
      {...props}
    />
  );
}

export { Button, buttonVariants, type ButtonProps };
