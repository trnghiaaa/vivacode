"use client";

import * as React from "react";
import { Tabs as TabsPrimitive } from "radix-ui";

import { cn } from "@/lib/utils";

/*
 * In-page tabs (the attempt tabs on the review page): text tabs on a hairline,
 * the active one semibold with a 2px ink underline. Page sections that change
 * the URL use SectionTabs (components/section-tabs.tsx) instead.
 */
const Tabs = TabsPrimitive.Root;
const TabsContent = TabsPrimitive.Content;

function TabsList({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.List>) {
  return (
    <TabsPrimitive.List
      data-slot="tabs-list"
      className={cn("flex flex-wrap items-end gap-x-7 gap-y-1 border-b border-line", className)}
      {...props}
    />
  );
}

function TabsTrigger({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.Trigger>) {
  return (
    <TabsPrimitive.Trigger
      data-slot="tabs-trigger"
      className={cn(
        "border-0 border-b-2 border-transparent bg-transparent px-0 pt-0 pb-2.5 text-ink data-[state=active]:border-ink data-[state=active]:font-semibold",
        className,
      )}
      {...props}
    />
  );
}

export { Tabs, TabsList, TabsTrigger, TabsContent };
