export function renderTasks(list, tasks, onToggle) {
  list.replaceChildren();
  for (const task of tasks) {
    const item = document.createElement("li");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = task.done;
    box.addEventListener("change", () => onToggle(task.id));
    const label = document.createElement("label");
    label.append(box, ` ${task.title} (${task.course}, ${dueLabel(task.due, new Date())})`);
    item.className = task.done ? "task done" : "task";
    item.append(label);
    list.append(item);
  }
}

export function dueLabel(due, now) {
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  const days = Math.round((Date.parse(due) - today) / 86_400_000);
  if (days < 0) {
    return `${-days} days late`;
  }
  if (days === 0) {
    return "due today";
  }
  return `due in ${days} days`;
}
