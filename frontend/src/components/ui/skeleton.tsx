import { cn } from "@/lib/utils";

/* A 12px bar in the skeleton colour. Set its width with w-[70%] etc. */
function Skeleton({ className, ...props }: React.ComponentProps<"span">) {
  return (
    <span
      aria-hidden="true"
      data-slot="skeleton"
      className={cn("block h-3 rounded-control bg-skeleton", className)}
      {...props}
    />
  );
}

export { Skeleton };
