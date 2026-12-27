import assert from "node:assert/strict";
import { test } from "node:test";

import { planWeek } from "../js/plan.js";
import { createTask, sortTasks, toggleDone } from "../js/tasks.js";

const essay = { title: "Essay", course: "eng1", due: "2026-11-05", minutes: 120 };

test("a task needs a title", () => {
  assert.throws(() => createTask({ ...essay, title: "  " }), /title/);
});

test("done tasks go last", () => {
  const first = createTask(essay);
  const second = createTask({ ...essay, title: "Lab", due: "2026-11-09" });
  const tasks = toggleDone([first, second], first.id);
  assert.deepEqual(
    sortTasks(tasks).map((task) => task.title),
    ["Lab", "Essay"],
  );
});

test("work is spread over the days before it is due", () => {
  const plan = planWeek([createTask(essay)], "2026-11-02");
  assert.deepEqual(
    plan.days.map((day) => day.minutes),
    [60, 60, 0, 0, 0, 0, 0],
  );
});

test("work that does not fit is reported", () => {
  const plan = planWeek([createTask({ ...essay, minutes: 600 })], "2026-11-02");
  assert.deepEqual(plan.unplanned, [{ title: "Essay", minutes: 60 }]);
});
