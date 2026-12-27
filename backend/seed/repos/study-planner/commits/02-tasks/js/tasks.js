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
