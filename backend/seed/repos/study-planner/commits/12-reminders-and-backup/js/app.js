import { planWeek } from "./plan.js";
import { startReminders } from "./reminders.js";
import { renderTasks, renderWeek } from "./render.js";
import { loadTasks, saveTasks } from "./storage.js";
import { createTask, sortTasks, toggleDone } from "./tasks.js";

const form = document.querySelector("#task-form");
const list = document.querySelector("#tasks");
const week = document.querySelector("#week");
const error = document.querySelector("#form-error");
const reminders = document.querySelector("#reminders");
let tasks = loadTasks(localStorage);

function update(next) {
  tasks = sortTasks(next);
  const saved = saveTasks(localStorage, tasks);
  error.textContent = saved ? "" : "Your browser did not save this change.";
  renderTasks(list, tasks, (id) => update(toggleDone(tasks, id)));
  renderWeek(week, planWeek(tasks, new Date().toISOString().slice(0, 10)));
}

function handleSubmit(event) {
  event.preventDefault();
  const data = new FormData(form);
  try {
    const task = createTask({
      title: data.get("title"),
      course: data.get("course"),
      due: data.get("due"),
      minutes: Number(data.get("minutes")),
    });
    update([...tasks, task]);
    form.reset();
  } catch (problem) {
    error.textContent = problem.message;
    form.querySelector("input").focus();
  }
}

form.addEventListener("submit", handleSubmit);
update(tasks);
startReminders(
  () => tasks,
  (text) => {
    const line = document.createElement("li");
    line.textContent = text;
    reminders.append(line);
  },
);
