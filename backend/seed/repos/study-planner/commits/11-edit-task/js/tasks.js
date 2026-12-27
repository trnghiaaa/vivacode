export function createTask({ title, course, due, minutes }) {
  const cleanTitle = title.trim();
  if (cleanTitle === "") {
    throw new Error("A task needs a title.");
  }
  if (!Number.isInteger(minutes) || minutes <= 0) {
    throw new Error("Minutes must be a whole number above 0.");
  }
  return {
    id: crypto.randomUUID(),
    title: cleanTitle,
    course: course.trim().toUpperCase(),
    due,
    minutes,
    done: false,
  };
}

export function toggleDone(tasks, id) {
  return tasks.map((task) => {
    if (task.id !== id) {
      return task;
    }
    return { ...task, done: !task.done };
  });
}

export function logWork(tasks, id, minutes) {
  return tasks.map((task) => {
    if (task.id !== id) {
      return task;
    }
    const left = Math.max(0, task.minutes - minutes);
    return { ...task, minutes: left, done: left === 0 };
  });
}

export function sortTasks(tasks) {
  return [...tasks].sort((a, b) => {
    if (a.done !== b.done) {
      return a.done ? 1 : -1;
    }
    if (a.due !== b.due) {
      return a.due < b.due ? -1 : 1;
    }
    return b.minutes - a.minutes;
  });
}

export function minutesByCourse(tasks) {
  const totals = new Map();
  for (const task of tasks) {
    if (task.done) {
      continue;
    }
    totals.set(task.course, (totals.get(task.course) ?? 0) + task.minutes);
  }
  return totals;
}
