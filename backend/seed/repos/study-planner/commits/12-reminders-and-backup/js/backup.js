const COLUMNS = ["title", "course", "due", "minutes", "done"];

export function toCsv(tasks) {
  const lines = [COLUMNS.join(",")];
  for (const task of tasks) {
    lines.push(COLUMNS.map((column) => quote(String(task[column]))).join(","));
  }
  return lines.join("\r\n");
}

function quote(value) {
  // A cell that starts like a formula would run in a spreadsheet.
  const safe = /^[=+@-]/.test(value) ? `'${value}` : value;
  if (/[",\r\n]/.test(safe)) {
    return `"${safe.replaceAll('"', '""')}"`;
  }
  return safe;
}

export function mergeBackup(current, backup) {
  const byId = new Map(current.map((task) => [task.id, task]));
  let added = 0;
  for (const task of backup) {
    const known = byId.get(task.id);
    if (known === undefined) {
      byId.set(task.id, task);
      added += 1;
    } else if (task.done && !known.done) {
      byId.set(task.id, { ...known, done: true });
    }
  }
  return { tasks: [...byId.values()], added };
}
