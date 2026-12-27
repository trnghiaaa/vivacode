const KEY = "study-planner";
const VERSION = 2;

export function saveTasks(store, tasks) {
  const text = JSON.stringify({ version: VERSION, tasks });
  try {
    store.setItem(KEY, text);
    return true;
  } catch {
    // The browser's storage is full or turned off.
    return false;
  }
}

export function loadTasks(store) {
  const text = store.getItem(KEY);
  if (text === null) {
    return [];
  }
  try {
    return upgrade(JSON.parse(text));
  } catch {
    // Keep the broken text so nothing is lost for good.
    store.setItem(`${KEY}-broken`, text);
    return [];
  }
}

function upgrade(saved) {
  // Version 1 saved the list on its own, without estimates.
  if (Array.isArray(saved)) {
    return saved.map((task) => ({ minutes: 60, ...task }));
  }
  if (saved.version > VERSION) {
    throw new Error("Saved by a newer version of the planner.");
  }
  return saved.tasks;
}
