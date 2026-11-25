import * as React from "react";

import { cn } from "@/lib/utils";
import { fieldClasses } from "@/components/ui/input";

/*
 * The design uses the browser's own select, styled like a field. Keeping it
 * native keeps keyboard and screen-reader behaviour for free.
 */
type NativeSelectProps = Omit<React.ComponentProps<"select">, "size"> & {
  /** default 44px; xs 30px with tighter padding ("4 of 24 students"). */
  size?: "default" | "xs";
};

function NativeSelect({ className, size = "default", ...props }: NativeSelectProps) {
  return (
    <select
      data-slot="native-select"
      className={cn(
        fieldClasses,
        // Browsers count every select as :read-only, which would give an
        // enabled one the sunken read-only look. Only a disabled select is
        // sunken, so the white fill is limited to enabled ones.
        "enabled:read-only:border-line-strong enabled:read-only:bg-surface",
        size === "xs" ? "h-control-xs px-2" : "h-control",
        className,
      )}
      {...props}
    />
  );
}

function NativeSelectOption(props: React.ComponentProps<"option">) {
  return <option data-slot="native-select-option" {...props} />;
}

function NativeSelectOptGroup(props: React.ComponentProps<"optgroup">) {
  return <optgroup data-slot="native-select-optgroup" {...props} />;
}

export { NativeSelect, NativeSelectOptGroup, NativeSelectOption };
