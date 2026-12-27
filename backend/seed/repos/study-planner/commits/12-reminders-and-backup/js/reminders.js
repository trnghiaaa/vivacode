const HOUR = 3_600_000;

// Hours before the due date when a reminder is shown.
const STEPS = [72, 24, 3];

export function dueReminders(tasks, shown, now) {
  const reminders = [];
  for (const task of tasks) {
    if (task.done) {
      continue;
    }
    const hoursLeft = (Date.parse(`${task.due}T23:59:00`) - now) / HOUR;
    if (hoursLeft < 0) {
      continue;
    }
    // Only the closest step counts, so a late start does not show three at once.
    const step = STEPS.findLast((hours) => hoursLeft <= hours);
    if (step === undefined) {
      continue;
    }
    const key = `${task.id}:${step}`;
    if (!shown.has(key)) {
      reminders.push({ key, text: reminderText(task, step) });
    }
  }
  return reminders;
}

function reminderText(task, step) {
  if (step === 3) {
    return `${task.title} is due tonight.`;
  }
  const days = step / 24;
  const when = days === 1 ? "tomorrow" : `in ${days} days`;
  return `${task.title} is due ${when}, about ${task.minutes} minutes left.`;
}

export function startReminders(getTasks, show, everyMs = 60_000) {
  const shown = new Set();
  const check = () => {
    for (const reminder of dueReminders(getTasks(), shown, Date.now())) {
      shown.add(reminder.key);
      show(reminder.text);
    }
  };
  check();
  const timer = setInterval(check, everyMs);
  return () => clearInterval(timer);
}
