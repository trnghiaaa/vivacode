import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Table, TableBody, TableCell, TableRow } from "@/components/ui/table";

/** jsdom has no layout and no ResizeObserver: the tests set the widths and say when they change. */
let observers: { callback: () => void; targets: Element[] }[] = [];
class FakeResizeObserver {
  private entry: (typeof observers)[number];
  constructor(callback: () => void) {
    this.entry = { callback, targets: [] };
    observers.push(this.entry);
  }
  observe(target: Element) {
    this.entry.targets.push(target);
  }
  disconnect() {
    observers = observers.filter((o) => o !== this.entry);
  }
}

beforeEach(() => {
  observers = [];
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const show = () =>
  render(
    <Table aria-label="Students">
      <TableBody>
        <TableRow>
          <TableCell>Student A</TableCell>
        </TableRow>
      </TableBody>
    </Table>,
  );
const table = () => screen.getByRole("table", { name: "Students" });
const box = () => table().parentElement!;

function resize(content: number, width: number) {
  Object.defineProperty(box(), "scrollWidth", { configurable: true, value: content });
  Object.defineProperty(box(), "clientWidth", { configurable: true, value: width });
  act(() => observers.forEach((o) => o.callback()));
}

describe("Table", () => {
  it("takes the keyboard focus only while it is wider than its box", () => {
    vi.stubGlobal("ResizeObserver", FakeResizeObserver);
    const { unmount } = show();
    // The box changes with the window, the table with its rows.
    expect(observers[0]!.targets).toEqual([box(), table()]);

    resize(358, 358);
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
    expect(box()).not.toHaveAttribute("tabindex");

    resize(700, 358);
    expect(screen.getByRole("region", { name: "Students" })).toBe(box());
    expect(box()).toHaveAttribute("tabindex", "0");

    resize(900, 900);
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
    expect(box()).not.toHaveAttribute("tabindex");

    unmount();
    expect(observers).toHaveLength(0);
  });

  it("still shows without a ResizeObserver", () => {
    vi.stubGlobal("ResizeObserver", undefined);
    show();
    expect(table()).toBeInTheDocument();
    expect(box()).not.toHaveAttribute("tabindex");
  });
});
