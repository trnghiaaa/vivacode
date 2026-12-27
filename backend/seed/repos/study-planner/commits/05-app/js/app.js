import { renderTasks } from "./render.js";
import { loadTasks, saveTasks } from "./storage.js";
import { createTask, toggleDone } from "./tasks.js";

const form = document.querySelector("#task-form");
const list = document.querySelector("#tasks");
let tasks = loadTasks(localStorage);

function update(next) {
  tasks = next;
  saveTasks(localStorage, tasks);
  renderTasks(list, tasks, (id) => update(toggleDone(tasks, id)));
}

function handleSubmit(event) {
  event.preventDefault();
  const data = new FormData(form);
  const task = createTask({
    title: data.get("title"),
    course: data.get("course"),
    due: data.get("due"),
    minutes: Number(data.get("minutes")),
  });
  update([...tasks, task]);
  form.reset();
}

form.addEventListener("submit", handleSubmit);
update(tasks);
