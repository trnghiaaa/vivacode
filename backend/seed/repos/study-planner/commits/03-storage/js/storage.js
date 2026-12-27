const KEY = "study-planner";

export function saveTasks(store, tasks) {
  store.setItem(KEY, JSON.stringify(tasks));
}

export function loadTasks(store) {
  const text = store.getItem(KEY);
  if (text === null) {
    return [];
  }
  return JSON.parse(text);
}
